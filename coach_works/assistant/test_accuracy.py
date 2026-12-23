"""The assistant's figures against the same figures worked out in SQL.

Each case builds data as Administrator, counts it with `frappe.db.sql` (allowed in tests only), then runs
the skill as a Coach Manager and compares.
"""

import json

import frappe
from erpnext.tests.utils import ERPNextTestSuite
from frappe.utils import add_days, getdate, nowdate

from coach_works.assistant import test_skills, tools
from coach_works.tests.factory import (
	make_coach_job,
	make_company,
	make_user,
	setup_coach_settings,
)

OTHER = "_Test Coach Company B"
UNPAID = """
	from `tabSales Invoice`
	where docstatus = 1 and outstanding_amount > 0 and ifnull(coach_job, '') != ''
"""


class TestAccuracy(ERPNextTestSuite):
	# the invoice and payment builders of the skill tests; they use nothing of the test case
	_invoice = test_skills.TestSkills._invoice
	_payment = test_skills.TestSkills._payment
	_rejected_inspection = test_skills.TestSkills._rejected_inspection

	def setUp(self):
		setup_coach_settings()
		self.manager = make_user("ai.accuracy.manager@example.com", ["Coach Manager"])

	def as_user(self, user):
		original = frappe.session.user
		frappe.set_user(user)
		self.addCleanup(frappe.set_user, original)

	def call(self, tool, **kwargs):
		return json.loads(tools.run(tool, kwargs))

	def scalar(self, query, *values):
		return frappe.db.sql(query, values)[0][0]

	def test_late_jobs_count(self):
		make_coach_job(promised_date=add_days(nowdate(), -3))
		make_coach_job(promised_date=add_days(nowdate(), 3))
		expected = self.scalar(
			"select count(*) from `tabCoach Job` where status = 'Open' and promised_date < %s", nowdate()
		)
		self.as_user(self.manager)
		self.assertEqual(self.call("late_jobs")["count"], expected)

	def test_deliveries_count_for_a_date_range(self):
		for days in (-2, -1, 5):
			job = make_coach_job()
			frappe.db.set_value("Coach Job", job.name, "delivered_on", add_days(nowdate(), days))
		start, end = add_days(nowdate(), -2), add_days(nowdate(), -1)
		expected = self.scalar(
			"select count(*) from `tabCoach Job` where delivered_on between %s and %s", start, end
		)
		self.assertGreaterEqual(expected, 2)
		self.as_user(self.manager)
		self.assertEqual(self.call("deliveries", from_date=start, to_date=end)["count"], expected)

	def test_balance_to_collect_total(self):
		si = self._invoice(make_coach_job(), rate=1000)
		self._payment(si, 250)
		self._invoice(make_coach_job(), rate=700)
		count, total = frappe.db.sql(f"select count(*), ifnull(sum(outstanding_amount), 0) {UNPAID}")[0]
		self.as_user(self.manager)
		data = self.call("balance_to_collect")
		self.assertEqual(data["count"], count)
		self.assertAlmostEqual(data["total"], float(total), places=2)

	def test_why_outstanding_totals(self):
		job = make_coach_job()
		si = self._invoice(job, rate=1000)
		self._payment(si, 300)
		self._payment(si, 200)
		paid = self.scalar(
			"""select ifnull(sum(ref.allocated_amount), 0)
			from `tabPayment Entry Reference` ref join `tabPayment Entry` pe on pe.name = ref.parent
			where pe.docstatus = 1 and ref.reference_doctype = 'Sales Invoice' and ref.reference_name = %s""",
			si.name,
		)
		outstanding = self.scalar(
			"select outstanding_amount from `tabSales Invoice` where name = %s", si.name
		)
		self.assertEqual(paid, 500)
		self.as_user(self.manager)
		(row,) = self.call("why_outstanding", invoice=si.name)["invoices"]
		self.assertAlmostEqual(row["paid"]["total"], float(paid), places=2)
		self.assertEqual(len(row["paid"]["rows"]), 2)
		self.assertAlmostEqual(row["outstanding"], float(outstanding), places=2)

	def test_my_day_due_in_7_days(self):
		make_coach_job(promised_date=add_days(nowdate(), 2))
		make_coach_job(promised_date=add_days(nowdate(), 7))
		make_coach_job(promised_date=add_days(nowdate(), 8))
		today = getdate(nowdate())
		expected = self.scalar(
			"""select count(*) from `tabCoach Job`
			where status = 'Open' and promised_date between %s and %s""",
			today,
			add_days(today, 7),
		)
		self.as_user(self.manager)
		self.assertEqual(self.call("my_day")["due_7_days"]["count"], expected)

	def test_count_by_status(self):
		job = make_coach_job()
		frappe.db.set_value("Coach Job", job.name, "status", "Delivered")
		make_coach_job()
		expected = {
			status: count
			for status, count in frappe.db.sql("select status, count(*) from `tabCoach Job` group by status")
		}
		self.as_user(self.manager)
		got = {row["status"]: row["count"] for row in tools._count_by("Coach Job", "status")}
		self.assertEqual(got, expected)

	def test_balance_to_collect_per_company(self):
		make_company(OTHER, "_TCB")
		self._invoice(make_coach_job(), rate=900)
		per_company = {
			company: (count, float(total))
			for company, count, total in frappe.db.sql(
				f"select company, count(*), sum(outstanding_amount) {UNPAID} group by company"
			)
		}
		self.assertTrue(per_company)
		self.as_user(self.manager)
		for company in [*per_company, OTHER]:
			count, total = per_company.get(company, (0, 0.0))
			data = self.call("balance_to_collect", company=company)
			self.assertEqual(data["count"], count, company)
			self.assertAlmostEqual(data["total"], total, places=2, msg=company)

	def test_company_filter_excludes_the_other_company(self):
		other = make_company(OTHER, "_TCB")
		mine = make_coach_job(promised_date=add_days(nowdate(), -2))
		theirs = make_coach_job(company=other, promised_date=add_days(nowdate(), -2))
		expected = self.scalar(
			"select count(*) from `tabCoach Job` where status = 'Open' and promised_date < %s and company = %s",
			nowdate(),
			other,
		)
		self.as_user(self.manager)
		data = self.call("late_jobs", company=other)
		self.assertEqual(data["count"], expected)
		names = [j["name"] for j in data["jobs"]]
		self.assertIn(theirs.name, names)
		self.assertNotIn(mine.name, names)
		self.assertNotIn(mine.name, [j["name"] for j in self.call("my_day", company=other)["late"]["jobs"]])

	def test_supervisor_gets_no_money(self):
		self._invoice(make_coach_job(), rate=500)
		self.as_user(make_user("ai.accuracy.sup@example.com", ["Coach Supervisor"]))
		self.assertEqual(self.call("balance_to_collect"), {"error": "Not available for your role"})
		self.assertNotIn("to_collect", self.call("my_day"))

	def test_basis_total_matches_the_sql_count(self):
		for _ in range(3):
			make_coach_job()
		expected = self.scalar("select count(*) from `tabCoach Job` where status = 'Open'")
		self.assertGreater(expected, 2)
		self.as_user(self.manager)
		tools.start_basis()
		rows = tools._find_records("Coach Job", {"status": "Open"}, ["name"], limit=2)
		(entry,) = tools.collect_basis()
		self.assertEqual(len(rows), 2)
		self.assertEqual(entry["shown"], 2)
		self.assertEqual(entry["total"], expected)
