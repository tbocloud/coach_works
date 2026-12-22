import json
from unittest.mock import patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite
from frappe.utils import add_days, get_first_day, nowdate

from coach_works import api
from coach_works.assistant import tools
from coach_works.services.production import get_start_plan, start_work
from coach_works.tests.factory import (
	make_coach_job,
	make_company,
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
			{"job_status", "late_jobs", "deliveries", "balance_to_collect", "template_price"} <= names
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
