import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.api import get_dashboard_data
from coach_works.job_work.report.job_profitability.job_profitability import get_jobs
from coach_works.tests.factory import make_coach_job, make_company, setup_coach_settings

OTHER = "_Test Coach Company B"


def open_jobs(data) -> int:
	return sum(row["count"] for row in data["stages"])


class TestDashboardCompany(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		self.other = make_company(OTHER, "_TCB")

	def test_dashboard_filters_by_company(self):
		before_b = get_dashboard_data(company=self.other)
		job_a = make_coach_job()
		job_b = make_coach_job(company=self.other, promised_date="2000-01-01")

		data_a = get_dashboard_data(company=job_a.company)
		data_b = get_dashboard_data(company=self.other)

		# each company's numbers count only its own jobs
		for company, data in ((job_a.company, data_a), (self.other, data_b)):
			names = frappe.get_all("Coach Job", filters={"company": company, "status": "Open"}, pluck="name")
			stage_total = open_jobs(data)
			self.assertEqual(stage_total, len(names), (company, names, data["stages"]))
		self.assertIn(job_b.name, [row["name"] for row in data_b["late"]])
		self.assertNotIn(job_b.name, [row["name"] for row in data_a["late"]])
		self.assertNotIn(job_a.name, [row["name"] for row in data_b["late"]])
		self.assertEqual(data_b["this_month"]["new_jobs"], before_b["this_month"]["new_jobs"] + 1)

	def test_no_company_counts_all_companies(self):
		job_a = make_coach_job()
		job_b = make_coach_job(company=self.other)
		everything = get_dashboard_data()
		self.assertEqual(open_jobs(everything), frappe.db.count("Coach Job", {"status": "Open"}))
		self.assertEqual(
			open_jobs(everything),
			open_jobs(get_dashboard_data(company=job_a.company))
			+ open_jobs(get_dashboard_data(company=job_b.company)),
		)

	def test_vehicle_types_and_delivered_filter_by_company(self):
		make_coach_job()
		job_b = make_coach_job(company=self.other)
		frappe.db.set_value("Coach Job", job_b.name, "delivered_on", frappe.utils.nowdate())
		data_a = get_dashboard_data(company="_Test Company")
		data_b = get_dashboard_data(company=self.other)
		self.assertEqual(sum(row["open"] + row["delivered"] for row in data_b["by_vehicle_type"]), 1)
		self.assertEqual(
			sum(row["open"] + row["delivered"] for row in data_a["by_vehicle_type"]),
			frappe.db.count(
				"Coach Job",
				{
					"company": "_Test Company",
					"status": ("in", ("Open", "Closed")),
					"customer_vehicle": ("is", "set"),
				},
			),
		)
		self.assertEqual(data_b["this_month"]["delivered"], 1)
		self.assertEqual(
			data_a["this_month"]["delivered"],
			frappe.db.count("Coach Job", {"company": "_Test Company", "delivered_on": ("is", "set")}),
		)

	def test_profitability_report_filters_by_company(self):
		job_a = make_coach_job()
		job_b = make_coach_job(company=self.other)
		for job in (job_a, job_b):
			frappe.db.set_value("Coach Job", job.name, "project", f"P-{job.name}")
		names = [row.name for row in get_jobs(frappe._dict(company=self.other))]
		self.assertIn(job_b.name, names)
		self.assertNotIn(job_a.name, names)
