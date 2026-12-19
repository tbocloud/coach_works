import frappe
from erpnext.stock.utils import get_stock_balance
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.services.delivery import deliver, make_invoice
from coach_works.services.quality import start_qc
from coach_works.services.warranty import close_warranty_job
from coach_works.setup import qc_templates
from coach_works.tests.factory import (
	finish_job,
	make_expense_account,
	make_ordered_job,
	make_warranty_job,
	setup_coach_settings,
)

FG_WAREHOUSE = "Finished Goods - _TC"


class TestWarranty(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		self.expense_account = make_expense_account("_Test Coach Warranty Expense")
		frappe.db.set_single_value("Coach Works Settings", "warranty_expense_account", self.expense_account)
		self.original, _estimate, _so = make_ordered_job()
		self.assertTrue(self.original.project)
		self.job = make_warranty_job(self.original)
		# the operations exist now, so the checklist sections get them
		qc_templates.sync()
		self.fg = f"BW-{self.job.name}"

	def stage(self):
		return frappe.db.get_value("Coach Job", self.job.name, "stage")

	def submit_qc(self, result):
		qi = frappe.get_doc("Quality Inspection", start_qc(self.job.name))
		qi.overall_result = result
		qi.submit()
		return qi

	def to_ready(self):
		work_order = finish_job(self.job.name)
		self.submit_qc("PASS")
		self.assertEqual(self.stage(), "Ready")
		return work_order

	def test_warranty_cost_lands_on_original_project(self):
		project = self.original.project
		work_order = self.to_ready()

		# the warranty work runs on the original job's Project
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "project"), project)
		self.assertEqual(frappe.db.get_value("Work Order", work_order, "project"), project)
		cards = frappe.get_all("Job Card", filters={"work_order": work_order}, pluck="project")
		self.assertTrue(cards)
		self.assertEqual(set(cards), {project})
		entries = frappe.get_all(
			"Stock Entry", filters={"work_order": work_order, "docstatus": 1}, pluck="project"
		)
		self.assertTrue(entries)
		self.assertEqual(set(entries), {project})
		self.assertEqual(get_stock_balance(self.fg, FG_WAREHOUSE), 1)

		entry = frappe.get_doc("Stock Entry", close_warranty_job(self.job.name))
		self.assertEqual(entry.docstatus, 1)
		self.assertEqual(entry.purpose, "Material Issue")
		self.assertEqual(entry.project, project)
		self.assertEqual(entry.coach_job, self.job.name)
		row = next(row for row in entry.items if row.item_code == self.fg)
		self.assertEqual(row.s_warehouse, FG_WAREHOUSE)
		self.assertEqual(row.expense_account, self.expense_account)

		gl = frappe.get_all(
			"GL Entry",
			filters={
				"voucher_type": "Stock Entry",
				"voucher_no": entry.name,
				"account": self.expense_account,
				"is_cancelled": 0,
			},
			fields=["project", "debit"],
		)
		self.assertTrue(gl)
		self.assertEqual({row.project for row in gl}, {project})
		self.assertGreater(sum(row.debit for row in gl), 0)

		self.assertEqual(get_stock_balance(self.fg, FG_WAREHOUSE), 0)
		self.assertFalse(frappe.db.exists("Sales Invoice", {"coach_job": self.job.name}))
		self.assertFalse(frappe.db.exists("Delivery Note", {"coach_job": self.job.name}))

		job = frappe.get_doc("Coach Job", self.job.name)
		self.assertEqual(job.stage, "Delivered")
		self.assertTrue(job.delivered_on)
		# the job's items are disabled: the build and every operation's item
		items = frappe.get_all(
			"Item", filters={"name": ["like", f"BW-{self.job.name}%"]}, fields=["name", "disabled"]
		)
		self.assertIn(self.fg, {row.name for row in items})
		self.assertTrue(any(row.name != self.fg for row in items))
		self.assertEqual({row.disabled for row in items}, {1})
		# the original job's build is not touched
		self.assertEqual(frappe.db.get_value("Item", f"BW-{self.original.name}", "disabled"), 0)

		# a second click is refused, and nothing more is issued
		with self.assertRaises(frappe.ValidationError):
			close_warranty_job(self.job.name)
		self.assertEqual(
			frappe.db.count(
				"Stock Entry", {"coach_job": self.job.name, "purpose": "Material Issue", "docstatus": 1}
			),
			1,
		)

	def test_close_needs_qc_pass(self):
		finish_job(self.job.name)
		self.assertEqual(self.stage(), "Quality Check")
		with self.assertRaises(frappe.ValidationError):
			close_warranty_job(self.job.name)

		self.submit_qc("FAIL")
		with self.assertRaises(frappe.ValidationError):
			close_warranty_job(self.job.name)
		self.assertEqual(get_stock_balance(self.fg, FG_WAREHOUSE), 1)
		self.assertEqual(self.stage(), "Quality Check")

	def test_close_needs_warranty_expense_account(self):
		self.to_ready()
		frappe.db.set_single_value("Coach Works Settings", "warranty_expense_account", None)
		with self.assertRaises(frappe.ValidationError) as caught:
			close_warranty_job(self.job.name)
		self.assertIn("Warranty Expense Account", str(caught.exception))
		self.assertEqual(self.stage(), "Ready")
		self.assertEqual(get_stock_balance(self.fg, FG_WAREHOUSE), 1)

	def test_warranty_job_is_not_delivered_or_invoiced(self):
		self.to_ready()
		with self.assertRaises(frappe.ValidationError) as caught:
			deliver(self.job.name)
		self.assertIn("warranty", str(caught.exception).lower())
		with self.assertRaises(frappe.ValidationError) as caught:
			make_invoice(self.job.name)
		self.assertIn("warranty", str(caught.exception).lower())
		self.assertEqual(get_stock_balance(self.fg, FG_WAREHOUSE), 1)

	def test_only_warranty_jobs_are_closed_this_way(self):
		with self.assertRaises(frappe.ValidationError) as caught:
			close_warranty_job(self.original.name)
		self.assertIn("not a warranty job", str(caught.exception))
