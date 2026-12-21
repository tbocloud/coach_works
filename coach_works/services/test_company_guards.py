import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.events import sales_order_on_submit
from coach_works.job_work.report.job_profitability import job_profitability
from coach_works.services.company import find_wip, has_company_settings
from coach_works.services.production import get_wip
from coach_works.services.projects import ensure_project
from coach_works.services.selling import accept_quotation, make_quotation, reject_quotation
from coach_works.tests.factory import (
	COMPANY,
	make_coach_job,
	make_company,
	make_customer,
	make_customer_vehicle,
	make_estimate,
	make_user,
	setup_coach_settings,
)

OTHER = "_Test Coach Company B"


class TestCompanyGuards(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		self.other = make_company(OTHER, "_TCB")

	def job_with_project(self, **kwargs):
		job = make_coach_job(**kwargs)
		job.db_set("project", ensure_project(job.name), update_modified=False)
		return job

	def test_project_stays_in_the_jobs_company(self):
		customer = make_customer()
		vehicle = make_customer_vehicle(customer)
		job_a = self.job_with_project(customer=customer, customer_vehicle=vehicle)
		job_b = make_coach_job(customer=customer, customer_vehicle=vehicle, company=self.other)
		project_b = ensure_project(job_b.name)
		self.assertNotEqual(project_b, job_a.project)
		self.assertEqual(frappe.db.get_value("Project", project_b, "company"), self.other)

	def test_project_is_shared_inside_one_company(self):
		customer = make_customer()
		vehicle = make_customer_vehicle(customer)
		job_a = self.job_with_project(customer=customer, customer_vehicle=vehicle)
		second = make_coach_job(customer=customer, customer_vehicle=vehicle)
		self.assertEqual(ensure_project(second.name), job_a.project)

	def test_quotation_of_another_company_is_refused(self):
		job = make_coach_job()
		estimate = make_estimate(job.name)
		quotation = frappe.get_doc("Quotation", make_quotation(estimate.name))
		quotation.submit()
		job.reload()
		job.company = self.other
		job.save()
		with self.assertRaises(frappe.ValidationError) as ctx:
			accept_quotation(quotation.name)
		self.assertIn(f"This quotation is for {COMPANY}, but the job is in {self.other}.", str(ctx.exception))
		self.assertFalse(frappe.db.get_value("Coach Job", job.name, "sales_order"))

	def test_sales_order_of_another_company_is_refused(self):
		job = make_coach_job(company=self.other)
		order = frappe._dict(name="SAL-ORD-X", company=COMPANY, coach_job=job.name)
		with self.assertRaises(frappe.ValidationError) as ctx:
			sales_order_on_submit(order)
		self.assertIn(f"This order is for {COMPANY}, but the job is in {self.other}.", str(ctx.exception))

	def test_company_locked_once_the_job_has_a_project(self):
		job = self.job_with_project()
		job.reload()
		job.company = self.other
		with self.assertRaises(frappe.ValidationError) as ctx:
			job.save()
		self.assertIn("The company cannot change after the order is made.", str(ctx.exception))

	def test_estimates_follow_a_company_change(self):
		job = make_coach_job()
		estimate = make_estimate(job.name)
		self.assertEqual(estimate.company, COMPANY)
		job.reload()
		job.company = self.other
		job.save()
		self.assertEqual(frappe.db.get_value("Build Estimate", estimate.name, "company"), self.other)

	def test_settings_company_outranks_global_default(self):
		settings = frappe.get_single("Coach Works Settings")
		settings.company = self.other
		settings.save(ignore_permissions=True)
		previous = frappe.db.get_single_value("Global Defaults", "default_company")
		frappe.db.set_single_value("Global Defaults", "default_company", COMPANY)
		self.addCleanup(frappe.db.set_single_value, "Global Defaults", "default_company", previous)
		job = make_coach_job(company=None)
		self.assertEqual(job.company, self.other)

	def test_has_company_settings(self):
		self.assertTrue(has_company_settings(COMPANY))
		self.assertFalse(has_company_settings(self.other))
		self.assertFalse(has_company_settings(None))

	def test_find_wip_returns_none_without_a_store(self):
		self.assertIsNone(find_wip(self.other, "Does Not Matter"))
		self.assertIsNone(find_wip(self.other, None))

	def test_profitability_report_follows_user_permission(self):
		job_a = self.job_with_project()
		job_b = self.job_with_project(company=self.other)
		user = make_user("report.company.a@example.com", ["Coach Manager"])
		frappe.get_doc(
			{"doctype": "User Permission", "user": user, "allow": "Company", "for_value": COMPANY}
		).insert(ignore_permissions=True)
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(user)
		for filters in ({}, {"company": self.other}):
			names = {row.name for row in job_profitability.get_jobs(frappe._dict(filters))}
			self.assertNotIn(job_b.name, names)
		self.assertIn(job_a.name, {row.name for row in job_profitability.get_jobs(frappe._dict())})

	def test_a_mismatched_quotation_can_still_be_rejected(self):
		job = make_coach_job()
		estimate = make_estimate(job.name)
		quotation = frappe.get_doc("Quotation", make_quotation(estimate.name))
		quotation.submit()
		job.reload()
		job.company = self.other
		job.save()
		reject_quotation(quotation.name, "Wrong company")
		self.assertEqual(frappe.db.get_value("Build Estimate", estimate.name, "status"), "Rejected")

	def test_profitability_to_date_excludes_the_next_day(self):
		on_to_date = self.job_with_project()
		next_day = self.job_with_project()
		frappe.db.set_value("Coach Job", on_to_date.name, "creation", "2020-01-02 12:00:00")
		frappe.db.set_value("Coach Job", next_day.name, "creation", "2020-01-03 00:30:00")
		filters = frappe._dict(from_date="2020-01-01", to_date="2020-01-02")
		names = {row.name for row in job_profitability.get_jobs(filters)}
		self.assertIn(on_to_date.name, names)
		self.assertNotIn(next_day.name, names)

	def test_worker_can_ask_for_a_work_store(self):
		user = make_user("worker.wip@example.com", ["Coach Worker"])
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(user)
		self.assertIsNone(get_wip(self.other, "Does Not Matter"))
