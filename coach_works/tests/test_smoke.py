import frappe

from erpnext.tests.utils import ERPNextTestSuite


class TestSmoke(ERPNextTestSuite):
	def test_app_installed(self):
		self.assertIn("coach_works", frappe.get_installed_apps())
		self.assertTrue(frappe.db.exists("Company", "_Test Company"))
