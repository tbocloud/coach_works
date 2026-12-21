import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.job_work.doctype.coach_job.coach_job import make_job_from_lead
from coach_works.tests.factory import (
	COMPANY,
	make_coach_job,
	make_company,
	make_estimate,
	make_ordered_job,
	make_user,
	make_warranty_job,
	setup_coach_settings,
)

COMPANY_B = "_Test Coach Company B"


class TestCoachJobCompany(ERPNextTestSuite):
	def test_defaults_to_user_company(self):
		make_company(COMPANY_B, "_TCB")
		frappe.defaults.set_user_default("company", COMPANY_B)
		self.addCleanup(frappe.defaults.clear_user_default, "company")
		job = make_coach_job(company=None)
		self.assertEqual(job.company, COMPANY_B)

	def test_from_lead_takes_lead_company(self):
		make_company(COMPANY_B, "_TCB")
		lead = frappe.get_doc(
			{"doctype": "Lead", "first_name": "_Test Coach Company Lead", "company": COMPANY_B}
		).insert()
		job = frappe.get_doc("Coach Job", make_job_from_lead(lead.name))
		self.assertEqual(job.company, COMPANY_B)

	def test_warranty_job_takes_original_company(self):
		make_company(COMPANY_B, "_TCB")
		original = make_coach_job(company=COMPANY_B)
		warranty = make_warranty_job(original, with_estimate=False)
		self.assertEqual(warranty.company, COMPANY_B)

	def test_company_locked_after_order(self):
		make_company(COMPANY_B, "_TCB")
		setup_coach_settings()
		job, _estimate, _sales_order = make_ordered_job()
		job.company = COMPANY_B
		self.assertRaises(frappe.ValidationError, job.save)

	def test_user_permission_limits_list(self):
		make_company(COMPANY_B, "_TCB")
		user = make_user("company.a.user@example.com", ["Coach Office"])
		frappe.get_doc(
			{"doctype": "User Permission", "user": user, "allow": "Company", "for_value": COMPANY}
		).insert(ignore_permissions=True)
		job_a = make_coach_job(company=COMPANY)
		job_b = make_coach_job(company=COMPANY_B)
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(user)
		names = frappe.get_list("Coach Job", pluck="name")
		self.assertIn(job_a.name, names)
		self.assertNotIn(job_b.name, names)

	def test_estimate_fetches_company(self):
		make_company(COMPANY_B, "_TCB")
		job = make_coach_job(company=COMPANY_B)
		estimate = make_estimate(job.name)
		self.assertEqual(estimate.company, COMPANY_B)

	def test_warranty_job_refuses_another_company(self):
		make_company(COMPANY_B, "_TCB")
		original = make_coach_job(company=COMPANY)
		warranty = make_warranty_job(original, with_estimate=False)
		warranty.company = COMPANY_B
		with self.assertRaises(frappe.ValidationError) as ctx:
			warranty.save()
		self.assertIn("A warranty job must be in the same company as", str(ctx.exception))
