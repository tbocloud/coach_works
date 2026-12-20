import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.install import STAGES
from coach_works.patches.v2_0.remove_v1 import migrate_stages, move_roles
from coach_works.setup.custom_fields import CUSTOM_FIELDS
from coach_works.setup.hidden_fields import HIDDEN_FIELDS
from coach_works.setup.roles import ROLES, sync_permissions
from coach_works.tests.factory import setup_coach_settings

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

	def test_unused_fields_hidden(self):
		for doctype, fieldnames in HIDDEN_FIELDS.items():
			meta = frappe.get_meta(doctype)
			for fieldname in fieldnames:
				field = meta.get_field(fieldname)
				self.assertIsNotNone(field, f"{doctype}.{fieldname}")
				self.assertTrue(field.hidden, f"{doctype}.{fieldname} should be hidden")
				self.assertFalse(field.reqd, f"{doctype}.{fieldname} is mandatory")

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

	def test_old_stages_are_migrated_in_order(self):
		for stage in ("Ordered", "In Work"):
			frappe.delete_doc("Work Stage", stage, force=True)
		for name, sequence in (("Approved", 30), ("Build", 40), ("Paint / Finishing", 50)):
			frappe.get_doc(
				{"doctype": "Work Stage", "stage_name": name, "sequence": sequence, "job_status": "Open"}
			).insert()
		for name, sequence in (("Ready", 60), ("Delivered", 70), ("Cancelled", 80)):
			frappe.db.set_value("Work Stage", name, "sequence", sequence)

		migrate_stages()

		names = frappe.get_all("Work Stage", fields=["name", "sequence"], order_by="sequence asc")
		self.assertEqual([row.name for row in names], STAGE_NAMES)
		self.assertFalse(frappe.db.exists("Work Stage", "Paint / Finishing"))

	def test_employee_cost_permissions(self):
		sync_permissions()
		for role in ("Coach Manager", "Coach Office"):
			for level in (0, 1):
				self.assertTrue(
					frappe.db.exists(
						"Custom DocPerm",
						{"parent": "Employee", "role": role, "permlevel": level, "read": 1},
					),
					f"{role} level {level}",
				)

	def test_old_roles_on_the_dashboard_page_move_to_coach_roles(self):
		page = "coach-works-dashboard"
		frappe.db.delete("Has Role", {"parent": page, "parenttype": "Page", "role": "Coach Office"})
		for role in ("Job Work Manager", "Job Work User"):
			if not frappe.db.exists("Role", role):
				frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert()
			frappe.get_doc(
				{
					"doctype": "Has Role",
					"parent": page,
					"parenttype": "Page",
					"parentfield": "roles",
					"role": role,
				}
			).insert()

		move_roles()

		roles = frappe.get_all("Has Role", filters={"parent": page, "parenttype": "Page"}, pluck="role")
		self.assertNotIn("Job Work Manager", roles)
		self.assertNotIn("Job Work User", roles)
		self.assertIn("Coach Office", roles)
		self.assertEqual(roles.count("Coach Manager"), 1)
