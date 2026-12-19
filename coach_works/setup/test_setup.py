import frappe

from coach_works.install import STAGES
from coach_works.setup.custom_fields import CUSTOM_FIELDS
from coach_works.setup.roles import ROLES
from coach_works.tests.factory import setup_coach_settings
from erpnext.tests.utils import ERPNextTestSuite

STAGE_NAMES = [
	"Enquiry",
	"Estimating",
	"Quoted",
	"Ordered",
	"In Work",
	"Quality Check",
	"Ready",
	"Delivered",
	"Cancelled",
]


class TestSetup(ERPNextTestSuite):
	def test_custom_fields_exist(self):
		for doctype, fields in CUSTOM_FIELDS.items():
			meta = frappe.get_meta(doctype)
			for field in fields:
				self.assertTrue(meta.has_field(field["fieldname"]), f"{doctype}.{field['fieldname']}")

	def test_roles_exist(self):
		for role in ROLES:
			self.assertTrue(frappe.db.exists("Role", role), role)

	def test_payment_terms_template(self):
		template = frappe.get_doc("Payment Terms Template", "Coach Works 60-20-20")
		self.assertEqual([row.invoice_portion for row in template.terms], [60, 20, 20])

	def test_stages_in_order(self):
		names = frappe.get_all("Work Stage", fields=["name", "sequence"], order_by="sequence asc")
		self.assertEqual([row.name for row in names], STAGE_NAMES)
		self.assertEqual([stage[0] for stage in STAGES], STAGE_NAMES)

	def test_stage_job_status(self):
		status = dict(frappe.get_all("Work Stage", fields=["name", "job_status"], as_list=True))
		self.assertEqual(status["Delivered"], "Closed")
		self.assertEqual(status["Cancelled"], "Cancelled")
		self.assertEqual(status["In Work"], "Open")

	def test_settings_defaults_and_factory(self):
		setup_coach_settings()
		settings = frappe.get_single("Coach Works Settings")
		self.assertEqual(settings.company, "_Test Company")
		self.assertEqual(settings.default_store, "Stores - _TC")
		self.assertEqual(settings.fg_warehouse, "Finished Goods - _TC")
		self.assertEqual(settings.warranty_months, 12)
		self.assertEqual(settings.overhead_percent, 10)
		self.assertEqual(settings.body_work_item_group, "Coach Works Build")
		self.assertTrue(frappe.db.exists("Item Group", "Coach Works Build"))
		self.assertTrue(settings.warranty_expense_account.endswith(" - _TC"))
		self.assertEqual(
			frappe.db.get_value("Account", settings.warranty_expense_account, "root_type"), "Expense"
		)
