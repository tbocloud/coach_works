import json
from unittest.mock import patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite
from frappe.utils import add_days, flt, get_first_day, nowdate

from coach_works import api
from coach_works.assistant import tools
from coach_works.services.production import get_start_plan, start_work
from coach_works.tests.factory import (
	COMPANY,
	make_coach_job,
	make_company,
	make_customer,
	make_ordered_job,
	make_user,
	setup_coach_settings,
)

OTHER = "_Test Coach Company B"
MONEY_KEYS = {"balance_due", "margin", "margin_percent", "amount", "outstanding", "total"}


class TestSkills(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()

	def as_user(self, user):
		original = frappe.session.user
		frappe.set_user(user)
		self.addCleanup(frappe.set_user, original)

	def call(self, tool, **kwargs):
		return json.loads(tools.run(tool, kwargs))

	def test_skills_registered(self):
		names = {s["function"]["name"] for s in tools.schemas()}
		self.assertTrue(
			{"job_status", "late_jobs", "deliveries", "balance_to_collect", "template_price", "my_day"}
			<= names
		)

	def test_job_status_steps(self):
		job, _estimate, _order = make_ordered_job()
		start_work(job.name, get_start_plan(job.name), "Stores - _TC")
		data = self.call("job_status", job=job.name)
		self.assertEqual(data["job"], job.name)
		self.assertEqual(data["stage"], frappe.db.get_value("Coach Job", job.name, "stage"))
		self.assertTrue(data["steps"])
		step = data["steps"][0]
		self.assertTrue(step["operation"])
		self.assertTrue(step["workstation"])
		self.assertIn(job.name, data["open_jobs_at_workstations"][step["workstation"]]["jobs"])
		self.assertIn("balance_due", data)

	def test_job_status_balance_needs_field_level(self):
		role = "Test Job Viewer"
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role}).insert()
		frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": "Coach Job",
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": role,
				"permlevel": 0,
				"read": 1,
			}
		).insert()
		frappe.clear_cache(doctype="Coach Job")
		job = make_coach_job()
		self.as_user(make_user("ai.viewer@example.com", [role]))
		data = self.call("job_status", job=job.name)
		self.assertNotIn("error", data)
		self.assertNotIn("balance_due", data)

	def test_office_sees_balance_due(self):
		job = make_coach_job()
		self.as_user(make_user("ai.office@example.com", ["Coach Office"]))
		self.assertIn("balance_due", self.call("job_status", job=job.name))

	def test_margin_percent_only_for_manager(self):
		job = make_coach_job()
		frappe.db.set_value("Coach Job", job.name, "delivered_on", nowdate())
		start = str(get_first_day(nowdate()))
		self.as_user(make_user("ai.manager@example.com", ["Coach Manager"]))
		rows = self.call("deliveries", from_date=start, to_date=nowdate())["jobs"]
		self.assertTrue(any("margin_percent" in r for r in rows))
		self.as_user(make_user("ai.office@example.com", ["Coach Office"]))
		rows = self.call("deliveries", from_date=start, to_date=nowdate())["jobs"]
		self.assertTrue(rows)
		self.assertTrue(all("margin_percent" not in r for r in rows))

	def test_job_status_unknown_job(self):
		self.assertEqual(self.call("job_status", job="NOPE-1"), {"error": "Not permitted"})

	def test_late_jobs_lists_past_promise(self):
		job = make_coach_job(promised_date=add_days(nowdate(), -1))
		data = self.call("late_jobs")
		self.assertIn(job.name, [j["name"] for j in data["jobs"]])
		self.assertEqual(data["count"], len(data["jobs"]))

	def test_supervisor_balance_refused(self):
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		self.assertIn("error", self.call("balance_to_collect"))
		self.assertIn("error", self.call("template_price", template="x"))

	def test_supervisor_gets_no_money(self):
		job = make_coach_job(promised_date=add_days(nowdate(), -1))
		frappe.db.set_value("Coach Job", job.name, "delivered_on", nowdate())
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		status = self.call("job_status", job=job.name)
		self.assertNotIn("error", status)
		self.assertFalse(MONEY_KEYS & set(status))
		late = self.call("late_jobs")
		self.assertTrue(late["jobs"])
		self.assertFalse(MONEY_KEYS & set(late["jobs"][0]))
		delivered = self.call("deliveries", from_date=str(get_first_day(nowdate())), to_date=nowdate())
		self.assertGreaterEqual(delivered["count"], 1)
		self.assertFalse(MONEY_KEYS & set(delivered["jobs"][0]))

	def test_deliveries_count(self):
		job = make_coach_job()
		frappe.db.set_value("Coach Job", job.name, "delivered_on", nowdate())
		start = str(get_first_day(nowdate()))
		expected = frappe.db.count("Coach Job", {"delivered_on": ("between", (start, nowdate()))})
		data = self.call("deliveries", from_date=start, to_date=nowdate())
		self.assertEqual(data["count"], expected)
		self.assertIn(job.name, [j["job"] for j in data["jobs"]])

	def test_balance_to_collect_office(self):
		self.as_user(make_user("ai.office@example.com", ["Coach Office"]))
		data = self.call("balance_to_collect")
		self.assertNotIn("error", data)
		self.assertEqual(len(data["invoices"]), min(data["count"], 50))

	def test_skills_filter_by_company(self):
		other = make_company(OTHER, "_TCB")
		job_a = make_coach_job(promised_date=add_days(nowdate(), -2))
		job_b = make_coach_job(company=other, promised_date=add_days(nowdate(), -2))
		for job in (job_a, job_b):
			frappe.db.set_value("Coach Job", job.name, "delivered_on", nowdate())

		late = self.call("late_jobs", company=other)
		names = [j["name"] for j in late["jobs"]]
		self.assertIn(job_b.name, names)
		self.assertNotIn(job_a.name, names)
		self.assertTrue(all(j["company"] == other for j in late["jobs"]))
		every = [j["name"] for j in self.call("late_jobs")["jobs"]]
		self.assertIn(job_a.name, every)
		self.assertIn(job_b.name, every)

		start = str(get_first_day(nowdate()))
		delivered = self.call("deliveries", from_date=start, to_date=nowdate(), company=other)
		names = [j["job"] for j in delivered["jobs"]]
		self.assertIn(job_b.name, names)
		self.assertNotIn(job_a.name, names)
		self.assertEqual(
			delivered["count"],
			frappe.db.count("Coach Job", {"company": other, "delivered_on": ("between", (start, nowdate()))}),
		)

		with patch(
			"coach_works.assistant.skills.coach_works.api.unpaid_invoices", wraps=api.unpaid_invoices
		) as unpaid:
			owed = self.call("balance_to_collect", company=other)
		self.assertNotIn("error", owed)
		self.assertEqual(unpaid.call_args.kwargs["company"], other)
		for row in owed["invoices"]:
			self.assertEqual(frappe.db.get_value("Sales Invoice", row["name"], "company"), other)

	def test_company_param_in_schemas(self):
		schemas = {s["function"]["name"]: s["function"]["parameters"] for s in tools.schemas()}
		for name in ("late_jobs", "deliveries", "balance_to_collect"):
			self.assertIn("company", schemas[name]["properties"], name)

	def _invoice(self, job=None, rate=1000, due_days=-5):
		from erpnext.accounts.doctype.sales_invoice.test_sales_invoice import create_sales_invoice

		si = create_sales_invoice(
			customer=make_customer(), rate=rate, qty=1, do_not_save=True, update_stock=0
		)
		si.coach_job = job.name if job else None
		si.set_posting_time = 1
		si.posting_date = add_days(nowdate(), due_days - 10)
		si.due_date = add_days(nowdate(), due_days)
		si.insert()
		si.submit()
		return si

	def _payment(self, invoice, amount):
		from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

		pe = get_payment_entry(
			"Sales Invoice", invoice.name, party_amount=amount, bank_account="_Test Bank - _TC"
		)
		pe.reference_no = "WHY-1"
		pe.reference_date = nowdate()
		pe.insert()
		pe.submit()
		return pe

	def _advance(self, customer, company, amount):
		pe = frappe.new_doc("Payment Entry")
		pe.update(
			{
				"payment_type": "Receive",
				"company": company,
				"party_type": "Customer",
				"party": customer,
				"paid_amount": amount,
				"received_amount": amount,
				"reference_no": "ADV-WHY",
				"reference_date": nowdate(),
			}
		)
		pe.paid_to = frappe.db.get_value(
			"Account", {"company": company, "account_type": "Bank", "is_group": 0}, "name"
		) or frappe.db.get_value(
			"Account", {"company": company, "account_type": "Cash", "is_group": 0}, "name"
		)
		pe.setup_party_account_field()
		pe.set_missing_values()
		pe.insert()
		pe.submit()
		return pe

	def test_why_outstanding_explains_partial_payment(self):
		job = make_coach_job()
		si = self._invoice(job)
		pe = self._payment(si, 400)
		for data in (
			self.call("why_outstanding", invoice=si.name),
			self.call("why_outstanding", job=job.name),
		):
			(row,) = data["invoices"]
			self.assertEqual(row["invoice"], si.name)
			self.assertEqual(row["grand_total"], flt(si.grand_total, 2))
			self.assertEqual(row["paid"]["total"], 400)
			self.assertEqual([r["payment_entry"] for r in row["paid"]["rows"]], [pe.name])
			self.assertEqual(row["outstanding"], flt(si.grand_total - 400, 2))
			self.assertIsInstance(row["days_overdue"], int)
			self.assertEqual(row["days_overdue"], 5)

	def test_why_outstanding_argument_rules(self):
		for kwargs in ({}, {"invoice": "A", "job": "B"}):
			self.assertEqual(self.call("why_outstanding", **kwargs), {"error": "Give an invoice or a job."})

	def test_unallocated_advance_listed(self):
		other = make_company(OTHER, "_TCB")
		job = make_coach_job()
		si = self._invoice(job)
		mine = self._advance(si.customer, COMPANY, 200)
		elsewhere = self._advance(si.customer, other, 300)
		listed = self.call("why_outstanding", invoice=si.name)["unallocated_advances"]
		names = [a["payment_entry"] for a in listed]
		self.assertIn(mine.name, names)
		self.assertNotIn(elsewhere.name, names)
		self.assertEqual(
			next(a for a in listed if a["payment_entry"] == mine.name)["unallocated_amount"], 200
		)

	def _rejected_inspection(self, job, docstatus=0):
		"""A Quality Inspection with status Rejected, written straight to the table.

		The filter has no docstatus condition, and a draft avoids the readings and reference checks
		that submitting would need.
		"""
		doc = frappe.new_doc("Quality Inspection")
		doc.update(
			{
				"inspection_type": "In Process",
				"reference_type": "Job Card",
				"reference_name": "JC-TEST-QC",
				"item_code": "_Test Item",
				"sample_size": 1,
				"inspected_by": "Administrator",
				"status": "Rejected",
				"coach_job": job.name,
				"docstatus": docstatus,
			}
		)
		doc.set_new_name()
		doc.db_insert()
		return doc.name

	def test_my_day_sections(self):
		before = self.call("my_day")
		make_coach_job(promised_date=add_days(nowdate(), -1))
		due = make_coach_job(promised_date=add_days(nowdate(), 3))
		qi = self._rejected_inspection(due)
		data = self.call("my_day")
		self.assertEqual(data["late"]["count"], before["late"]["count"] + 1)
		self.assertEqual(data["due_7_days"]["count"], before["due_7_days"]["count"] + 1)
		self.assertEqual(data["qc_failed_7_days"]["count"], before["qc_failed_7_days"]["count"] + 1)
		self.assertIn(qi, [r["name"] for r in data["qc_failed_7_days"]["rows"]])
		self.assertEqual(
			sum(r["count"] for r in data["by_stage"]),
			frappe.db.count("Coach Job", {"status": "Open"}),
		)
		self.assertIn("to_collect", data)
		self.assertEqual(data["date"], nowdate())

	def test_my_day_ignores_cancelled_inspections(self):
		before = self.call("my_day")["qc_failed_7_days"]["count"]
		job = make_coach_job(promised_date=add_days(nowdate(), 3))
		cancelled = self._rejected_inspection(job, docstatus=2)
		data = self.call("my_day")["qc_failed_7_days"]
		self.assertEqual(data["count"], before)
		self.assertNotIn(cancelled, [r["name"] for r in data["rows"]])

	def test_my_day_by_stage_degrades_on_unreadable_field(self):
		from coach_works.assistant.skills import coach_works as skill

		with patch.object(skill, "_count_by", side_effect=ValueError("Cannot group by stage")):
			data = self.call("my_day")
		self.assertEqual(data["by_stage"], {"no_access": True})
		self.assertIn("count", data["late"])

	def test_my_day_degrades_per_section(self):
		role = "Test Job Only Viewer"
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role}).insert()
		frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": "Coach Job",
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": role,
				"permlevel": 0,
				"read": 1,
			}
		).insert()
		frappe.clear_cache(doctype="Coach Job")
		make_coach_job(promised_date=add_days(nowdate(), -1))
		self.as_user(make_user("ai.jobonly@example.com", [role]))
		data = self.call("my_day")
		self.assertEqual(data["qc_failed_7_days"], {"no_access": True})
		self.assertGreaterEqual(data["late"]["count"], 1)
		self.assertIn("count", data["due_7_days"])
		self.assertIsInstance(data["by_stage"], list)

	def test_my_day_no_money_for_supervisor(self):
		make_coach_job(promised_date=add_days(nowdate(), -1))
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		data = self.call("my_day")
		self.assertNotIn("to_collect", data)
		self.assertGreaterEqual(data["late"]["count"], 1)

	def test_section_without_access_degrades(self):
		role = "Test Invoice Viewer"
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role}).insert()
		frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": "Sales Invoice",
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": role,
				"permlevel": 0,
				"read": 1,
			}
		).insert()
		frappe.clear_cache(doctype="Sales Invoice")
		si = self._invoice(make_coach_job())
		self._payment(si, 400)
		self.as_user(make_user("ai.invoice.viewer@example.com", [role]))
		row = self.call("why_outstanding", invoice=si.name)["invoices"][0]
		self.assertEqual(row["paid"], {"no_access": True})
		self.assertEqual(row["journal_entries"], {"no_access": True})
		self.assertEqual(row["outstanding"], flt(si.grand_total - 400, 2))
		self.assertIn("rows", row["credit_notes"])

	def test_why_outstanding_hidden_for_supervisor(self):
		si = self._invoice(make_coach_job())
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		self.assertEqual(
			self.call("why_outstanding", invoice=si.name), {"error": "Not available for your role"}
		)

	def test_payment_listed_once_when_the_filter_returns_it_twice(self):
		si = self._invoice(make_coach_job())
		pe = self._payment(si, 400)
		real = frappe.get_list

		def doubled(doctype, *args, **kwargs):
			rows = real(doctype, *args, **kwargs)
			return rows + rows if doctype == "Payment Entry" and kwargs.get("filters") else rows

		with patch("frappe.get_list", side_effect=doubled):
			row = self.call("why_outstanding", invoice=si.name)["invoices"][0]
		self.assertEqual([r["payment_entry"] for r in row["paid"]["rows"]], [pe.name])
		self.assertEqual(row["paid"]["total"], 400)
