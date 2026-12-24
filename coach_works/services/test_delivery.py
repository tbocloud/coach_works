import frappe
from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note, make_sales_invoice
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from erpnext.stock.utils import get_stock_balance
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.services.delivery import deliver, has_qc_pass, make_invoice
from coach_works.services.quality import start_qc
from coach_works.services.stage import set_stage
from coach_works.setup import qc_templates
from coach_works.tests.factory import (
	finish_job,
	make_advance,
	make_ordered_job,
	mark_all_ok,
	setup_coach_settings,
)

FG_WAREHOUSE = "Finished Goods - _TC"


class TestDelivery(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		self.job, _estimate, self.sales_order = make_ordered_job()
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
		finish_job(self.job.name)
		self.submit_qc("PASS")
		self.assertEqual(self.stage(), "Ready")

	def test_dn_without_qc_pass_is_refused(self):
		# Review Focus 5: built and in Quality Check, and a Delivery Note made from the order list
		finish_job(self.job.name)
		self.assertEqual(self.stage(), "Quality Check")
		self.assertEqual(get_stock_balance(self.fg, FG_WAREHOUSE), 1)

		dn = make_delivery_note(self.sales_order)
		self.assertFalse(dn.get("coach_job"))  # not copied from the order by the mapper
		for row in dn.items:
			if row.item_code == self.fg:
				row.warehouse = FG_WAREHOUSE
		with self.assertRaises(frappe.ValidationError) as caught:
			dn.insert()
		self.assertIn("Quality check has not passed for", str(caught.exception))
		self.assertEqual(dn.coach_job, self.job.name)  # before_validate took the order's job

		# a FAIL does not open delivery either
		self.submit_qc("FAIL")
		self.assertFalse(has_qc_pass(self.job.name))
		with self.assertRaises(frappe.ValidationError):
			deliver(self.job.name)
		self.assertEqual(get_stock_balance(self.fg, FG_WAREHOUSE), 1)

	def test_old_pass_does_not_count(self):
		self.to_ready()
		self.assertTrue(has_qc_pass(self.job.name))

		# additional work sends the job back to In Work: the PASS no longer counts
		set_stage(self.job.name, "In Work")
		self.assertFalse(has_qc_pass(self.job.name))
		self.assertFalse(frappe.db.get_value("Coach Job", self.job.name, "qc_passed_by"))
		set_stage(self.job.name, "Quality Check")
		self.assertFalse(has_qc_pass(self.job.name))
		# even moved to Ready by hand, the job needs a new PASS
		set_stage(self.job.name, "Ready")
		self.assertFalse(has_qc_pass(self.job.name))

		set_stage(self.job.name, "Quality Check")
		qi = self.submit_qc("PASS")
		self.assertEqual(self.stage(), "Ready")
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "qc_passed_by"), qi.name)
		self.assertTrue(has_qc_pass(self.job.name))

	def test_deliver_after_pass(self):
		self.to_ready()
		self.assertEqual(get_stock_balance(self.fg, FG_WAREHOUSE), 1)

		dn = frappe.get_doc("Delivery Note", deliver(self.job.name))
		self.assertEqual(dn.docstatus, 1)
		self.assertEqual(dn.coach_job, self.job.name)
		row = next(row for row in dn.items if row.item_code == self.fg)
		self.assertEqual(row.warehouse, FG_WAREHOUSE)
		self.assertEqual(row.against_sales_order, self.sales_order)

		self.assertEqual(get_stock_balance(self.fg, FG_WAREHOUSE), 0)
		job = frappe.get_doc("Coach Job", self.job.name)
		self.assertEqual(job.stage, "Delivered")
		self.assertEqual(str(job.delivered_on), str(dn.posting_date))

		# a second click is refused, and nothing more is delivered
		with self.assertRaises(frappe.ValidationError):
			deliver(self.job.name)
		self.assertEqual(frappe.db.count("Delivery Note", {"coach_job": self.job.name, "docstatus": 1}), 1)

		# a cancelled delivery puts the job back to Ready
		dn.cancel()
		job.reload()
		self.assertEqual(job.stage, "Ready")
		self.assertFalse(job.delivered_on)
		self.assertEqual(get_stock_balance(self.fg, FG_WAREHOUSE), 1)

	def test_invoice_allocates_advance(self):
		so = frappe.get_doc("Sales Order", self.sales_order)
		total = so.rounded_total or so.grand_total
		pe = make_advance(so, 0.6 * total)
		self.to_ready()
		deliver(self.job.name)

		name = make_invoice(self.job.name)
		self.assertEqual(make_invoice(self.job.name), name)  # a second click opens the same draft
		si = frappe.get_doc("Sales Invoice", name)
		self.assertEqual(si.docstatus, 0)
		self.assertEqual(si.coach_job, self.job.name)
		self.assertTrue(si.allocate_advances_automatically)
		self.assertEqual(len(si.taxes), len(so.taxes))
		self.assertAlmostEqual(si.grand_total, so.grand_total, 2)
		advances = [row for row in si.advances if row.reference_name == pe.name]
		self.assertEqual(len(advances), 1)
		self.assertAlmostEqual(advances[0].allocated_amount, 0.6 * total, 2)

		si.submit()
		job = frappe.get_doc("Coach Job", self.job.name)
		self.assertAlmostEqual(job.advance_received, 0.6 * total, 2)
		self.assertAlmostEqual(job.balance_due, 0.4 * total, 2)

		# everything is billed now
		with self.assertRaises(frappe.ValidationError):
			make_invoice(self.job.name)

		# a cancelled invoice leaves the payment unallocated: it is still the job's money
		si.reload()
		si.cancel()
		job.reload()
		self.assertAlmostEqual(job.advance_received, 0.6 * total, 2)
		self.assertAlmostEqual(job.balance_due, 0.4 * total, 2)

	def test_update_stock_invoice_without_qc_pass_is_refused(self):
		finish_job(self.job.name)
		si = make_sales_invoice(self.sales_order)
		si.update_stock = 1
		for row in si.items:
			if row.item_code == self.fg:
				row.warehouse = FG_WAREHOUSE
		with self.assertRaises(frappe.ValidationError) as caught:
			si.insert()
		self.assertIn("Quality check has not passed for", str(caught.exception))
		self.assertEqual(get_stock_balance(self.fg, FG_WAREHOUSE), 1)

	def test_deliver_refuses_unbuilt_build(self):
		self.to_ready()
		# the build is not in the finished goods store
		make_stock_entry(item_code=self.fg, qty=1, from_warehouse=FG_WAREHOUSE, to_warehouse="Stores - _TC")
		with self.assertRaises(frappe.ValidationError) as caught:
			deliver(self.job.name)
		self.assertIn("is not finished yet", str(caught.exception))
		self.assertEqual(self.stage(), "Ready")

	def test_delivery_of_cancelled_job_cannot_be_cancelled(self):
		self.to_ready()
		dn = frappe.get_doc("Delivery Note", deliver(self.job.name))
		set_stage(self.job.name, "Cancelled")
		with self.assertRaises(frappe.ValidationError) as caught:
			dn.cancel()
		self.assertIn("so its delivery cannot be cancelled", str(caught.exception))
		self.assertEqual(frappe.db.get_value("Delivery Note", dn.name, "docstatus"), 1)

	def test_cancelled_order_clears_balance(self):
		so = frappe.get_doc("Sales Order", self.sales_order)
		total = so.rounded_total or so.grand_total
		self.assertAlmostEqual(frappe.db.get_value("Coach Job", self.job.name, "balance_due"), total, 2)
		so.cancel()
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "balance_due"), 0)
