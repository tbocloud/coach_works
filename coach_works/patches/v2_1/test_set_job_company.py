import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.patches.v2_1.set_job_company import execute
from coach_works.tests.factory import (
	COMPANY,
	make_coach_job,
	make_company,
	make_estimate,
	make_ordered_job,
	setup_coach_settings,
)


class TestSetJobCompany(ERPNextTestSuite):
	def setUp(self):
		self.settings = setup_coach_settings()

	def test_patch_sets_company_from_order(self):
		other = make_company("_Test Coach Company B", "_TCB")
		job, estimate, _order = make_ordered_job(company=other)
		plain = make_coach_job()
		for name in (job.name, plain.name):
			frappe.db.set_value("Coach Job", name, "company", None, update_modified=False)
		frappe.db.set_value("Build Estimate", estimate.name, "company", None, update_modified=False)

		execute()

		# the ordered job takes its Sales Order's company, the plain one the Default Company
		self.assertEqual(frappe.db.get_value("Coach Job", job.name, "company"), other)
		self.assertEqual(frappe.db.get_value("Coach Job", plain.name, "company"), COMPANY)
		self.assertEqual(frappe.db.get_value("Build Estimate", estimate.name, "company"), other)

	def test_patch_creates_settings_row(self):
		frappe.db.delete("Coach Works Company")
		frappe.clear_cache(doctype="Coach Works Settings")

		execute()

		rows = frappe.get_single("Coach Works Settings").company_stores
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0].company, COMPANY)
		self.assertEqual(rows[0].default_store, self.settings.default_store)
		self.assertEqual(rows[0].fg_warehouse, self.settings.fg_warehouse)
		self.assertEqual(rows[0].warranty_expense_account, self.settings.warranty_expense_account)

		execute()  # run again: no second row
		self.assertEqual(len(frappe.get_single("Coach Works Settings").company_stores), 1)
