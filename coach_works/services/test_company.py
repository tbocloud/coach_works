import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.services.company import get_company_settings, job_company, wip_for
from coach_works.tests.factory import (
	COMPANY,
	make_coach_job,
	make_company,
	make_expense_account,
	make_warehouse,
	make_workstation,
	setup_coach_settings,
)

OTHER = "_Test Coach Company B"


class TestCompanySettings(ERPNextTestSuite):
	def setUp(self):
		self.settings = setup_coach_settings()
		self.other = make_company(OTHER, "_TCB")

	def add_other_row(self):
		self.store_b = make_warehouse("Coach B Store", self.other)
		self.fg_b = make_warehouse("Coach B FG", self.other)
		self.expense_b = make_expense_account("Coach B Warranty", self.other)
		self.settings.append(
			"company_stores",
			{
				"company": self.other,
				"default_store": self.store_b,
				"fg_warehouse": self.fg_b,
				"warranty_expense_account": self.expense_b,
			},
		)
		self.settings.save(ignore_permissions=True)

	def test_row_wins(self):
		self.add_other_row()
		got = get_company_settings(self.other)
		self.assertEqual(got.default_store, self.store_b)
		self.assertEqual(got.fg_warehouse, self.fg_b)
		self.assertEqual(got.warranty_expense_account, self.expense_b)
		self.assertEqual(got.stores, [self.store_b])

	def test_stores_keep_only_the_companys_warehouses(self):
		self.add_other_row()
		extra_b = make_warehouse("Coach B Extra Store", self.other)
		for warehouse in (extra_b, self.store_b, "Finished Goods - _TC"):
			self.settings.append("store_warehouses", {"warehouse": warehouse})
		self.settings.save(ignore_permissions=True)
		self.assertEqual(get_company_settings(self.other).stores, [self.store_b, extra_b])
		# the Default Company's list drops the other company's warehouses too
		stores = get_company_settings(COMPANY).stores
		self.assertEqual(stores[0], "Stores - _TC")
		self.assertIn("Finished Goods - _TC", stores)
		self.assertNotIn(extra_b, stores)

	def test_default_company_falls_back_to_old_fields(self):
		got = get_company_settings(COMPANY)
		self.assertEqual(got.default_store, "Stores - _TC")
		self.assertEqual(got.fg_warehouse, "Finished Goods - _TC")
		self.assertIn("Stores - _TC", got.stores)

	def test_other_company_without_row_throws(self):
		with self.assertRaises(frappe.ValidationError) as ctx:
			get_company_settings(self.other)
		self.assertIn(f"Set the stores for {self.other} in Coach Works Settings.", str(ctx.exception))

	def test_wip_own_warehouse(self):
		workstation = make_workstation("_Test Coach WS-Own", "Stores - _TC")
		self.assertEqual(wip_for(COMPANY, workstation), "Stores - _TC")
		self.assertIsNone(wip_for(COMPANY, None))

	def test_wip_override_row(self):
		workstation = make_workstation("_Test Coach WS-Row", "Stores - _TC")
		wip_b = make_warehouse("Coach B WIP", self.other)
		self.settings.append(
			"work_stores", {"company": self.other, "workstation": workstation, "wip_warehouse": wip_b}
		)
		self.settings.save(ignore_permissions=True)
		self.assertEqual(wip_for(self.other, workstation), wip_b)

	def test_wip_other_company_throws(self):
		workstation = make_workstation("_Test Coach WS-Foreign", "Stores - _TC")
		with self.assertRaises(frappe.ValidationError) as ctx:
			wip_for(self.other, workstation)
		self.assertIn(
			f"Set the work store of {workstation} for {self.other} in Coach Works Settings.",
			str(ctx.exception),
		)

	def test_settings_rejects_foreign_warehouse(self):
		self.settings.append("company_stores", {"company": self.other, "default_store": "Stores - _TC"})
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.settings.save(ignore_permissions=True)
		self.assertIn(f"Stores - _TC belongs to {COMPANY}, not {self.other}.", str(ctx.exception))

	def test_job_company_by_name_and_document(self):
		job = make_coach_job()
		self.assertEqual(job_company(job.name), COMPANY)
		self.assertEqual(job_company(job), COMPANY)
