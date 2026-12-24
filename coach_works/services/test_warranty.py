import frappe
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from erpnext.stock.utils import get_stock_balance
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.services.delivery import deliver, make_invoice
from coach_works.services.items import ensure_job_item
from coach_works.services.quality import start_qc
from coach_works.services.warranty import close_warranty_job, is_write_off
from coach_works.setup import qc_templates
from coach_works.tests.factory import (
	enable_perpetual_inventory,
	finish_job,
	make_company,
	make_expense_account,
	make_ordered_job,
	make_warranty_job,
	mark_all_ok,
	setup_coach_settings,
)

FG_WAREHOUSE = "Finished Goods - _TC"


class TestWarranty(ERPNextTestSuite):
	def setUp(self):
		# before any stock is received: the write-off is an accounting entry only with perpetual inventory
		enable_perpetual_inventory(self)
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
		qi = mark_all_ok(frappe.get_doc("Quality Inspection", start_qc(self.job.name)))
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

	def test_is_write_off_false_for_company_without_settings(self):
		# a cancel hook must never be blocked by a company that has no Coach Works settings
		other = make_company("_Test Coach Company C", "_TCC")
		entry = frappe._dict(purpose="Material Issue", coach_job=self.job.name, company=other, items=[])
		frappe.local.message_log = []
		self.assertFalse(is_write_off(entry))
		self.assertEqual(frappe.local.message_log, [])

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

	def test_close_needs_perpetual_inventory(self):
		self.to_ready()
		frappe.db.set_value("Company", "_Test Company", "enable_perpetual_inventory", 0)
		frappe.clear_document_cache("Company", "_Test Company")
		frappe.local.enable_perpetual_inventory = {}
		with self.assertRaises(frappe.ValidationError) as caught:
			close_warranty_job(self.job.name)
		self.assertIn("Turn on perpetual inventory for", str(caught.exception))
		self.assertEqual(self.stage(), "Ready")
		self.assertEqual(get_stock_balance(self.fg, FG_WAREHOUSE), 1)

	def test_work_needs_the_operating_cost_account(self):
		# with perpetual inventory each finished operation books its operating cost to this account
		frappe.db.set_value("Company", "_Test Company", "default_operating_cost_account", None)
		frappe.clear_document_cache("Company", "_Test Company")
		with self.assertRaises(frappe.ValidationError) as caught:
			finish_job(self.job.name)
		self.assertIn("Default Operating Cost Account", str(caught.exception))

	def test_leftover_build_stock_is_written_off(self):
		self.to_ready()
		# what a Closed additional Work Order left in the finished goods store
		leftover = ensure_job_item(self.job.name, "-A1", self.job.title)
		make_stock_entry(
			item_code=leftover, qty=1, rate=500, to_warehouse=FG_WAREHOUSE, company="_Test Company"
		)

		entry = frappe.get_doc("Stock Entry", close_warranty_job(self.job.name))
		self.assertEqual({row.item_code for row in entry.items}, {self.fg, leftover})
		self.assertEqual(get_stock_balance(self.fg, FG_WAREHOUSE), 0)
		self.assertEqual(get_stock_balance(leftover, FG_WAREHOUSE), 0)
		self.assertEqual(frappe.db.get_value("Item", leftover, "disabled"), 1)

	def test_cancelled_write_off_reopens_the_job(self):
		self.to_ready()
		entry = frappe.get_doc("Stock Entry", close_warranty_job(self.job.name))
		self.assertEqual(self.stage(), "Delivered")
		self.assertEqual(frappe.db.get_value("Item", self.fg, "disabled"), 1)

		entry.cancel()
		job = frappe.get_doc("Coach Job", self.job.name)
		self.assertEqual(job.stage, "Ready")
		self.assertFalse(job.delivered_on)
		self.assertEqual(frappe.db.get_value("Item", self.fg, "disabled"), 0)
		self.assertEqual(get_stock_balance(self.fg, FG_WAREHOUSE), 1)
		# the PASS still stands, so the job can be closed again
		self.assertTrue(close_warranty_job(self.job.name))
		self.assertEqual(self.stage(), "Delivered")
