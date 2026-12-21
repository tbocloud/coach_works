from erpnext.tests.utils import ERPNextTestSuite

from coach_works.api import get_dashboard_data
from coach_works.tests.factory import make_coach_job, make_company, setup_coach_settings

OTHER = "_Test Coach Company B"


def open_jobs(data) -> int:
	return sum(row["count"] for row in data["stages"])


class TestDashboardCompany(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		self.other = make_company(OTHER, "_TCB")

	def test_dashboard_filters_by_company(self):
		before_a = get_dashboard_data(company="_Test Company")
		before_b = get_dashboard_data(company=self.other)
		job_a = make_coach_job()
		job_b = make_coach_job(company=self.other, promised_date="2000-01-01")

		data_a = get_dashboard_data(company=job_a.company)
		data_b = get_dashboard_data(company=self.other)

		# company B gained one job, and it is late; company A's late list does not show it
		self.assertEqual(open_jobs(data_b), open_jobs(before_b) + 1)
		self.assertEqual(open_jobs(data_a), open_jobs(before_a) + 1)
		self.assertEqual(data_b["this_month"]["new_jobs"], before_b["this_month"]["new_jobs"] + 1)
		self.assertIn(job_b.name, [row["name"] for row in data_b["late"]])
		self.assertNotIn(job_b.name, [row["name"] for row in data_a["late"]])
		self.assertNotIn(
			job_a.name,
			[row["name"] for row in data_b["late"]] + [row["name"] for row in data_b["advance_pending"]],
		)
