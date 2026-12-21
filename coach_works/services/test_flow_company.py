from unittest.mock import ANY, patch

import frappe
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from erpnext.tests.utils import ERPNextTestSuite
from frappe.utils import nowdate

from coach_works.services.delivery import deliver
from coach_works.services.production import get_start_plan, start_work
from coach_works.services.selling import make_quotation
from coach_works.services.warranty import close_warranty_job
from coach_works.tests.factory import (
	enable_perpetual_inventory,
	make_coach_job,
	make_company,
	make_estimate,
	make_expense_account,
	make_operation,
	make_ordered_job,
	make_stock_item,
	make_supplier,
	make_warehouse,
	make_warranty_job,
	make_workstation,
	setup_coach_settings,
)

OTHER = "_Test Coach Company B"
WORKSTATION = "_Test Coach WS-Shared"


class TestFlowCompany(ERPNextTestSuite):
	"""Quotation, subcontracting, delivery and warranty of a job in the second company."""

	def setUp(self):
		self.settings = setup_coach_settings()
		self.other = make_company(OTHER, "_TCB")
		# before any stock is received in company B (the warranty write-off needs its accounting entries)
		enable_perpetual_inventory(self, self.other)
		self.store_b = make_warehouse("Coach B Store", self.other)
		self.fg_b = make_warehouse("Coach B FG", self.other)
		self.wip_b = make_warehouse("Coach B WIP", self.other)
		self.expense_b = make_expense_account("Coach B Warranty Expense", self.other)
		# the workstation's own warehouse belongs to _Test Company
		make_workstation(WORKSTATION, "Work In Progress - _TC")
		make_operation("Fabrication", WORKSTATION)
		self.settings.append(
			"company_stores",
			{
				"company": self.other,
				"default_store": self.store_b,
				"fg_warehouse": self.fg_b,
				"warranty_expense_account": self.expense_b,
			},
		)
		self.settings.append(
			"work_stores", {"company": self.other, "workstation": WORKSTATION, "wip_warehouse": self.wip_b}
		)
		self.settings.save(ignore_permissions=True)

	def receive_build(self, item_code):
		make_stock_entry(
			item_code=item_code,
			qty=1,
			rate=100,
			to_warehouse=self.fg_b,
			company=self.other,
			posting_date=nowdate(),
		)

	def test_quotation_in_job_company(self):
		job = make_coach_job(company=self.other)
		estimate = make_estimate(job.name)
		quotation = frappe.get_doc("Quotation", make_quotation(estimate.name))
		self.assertEqual(quotation.company, self.other)

	def test_delivery_uses_company_fg_store(self):
		job, _estimate, sales_order = make_ordered_job(company=self.other)
		fg = f"BW-{job.name}"
		self.receive_build(fg)
		frappe.db.set_value("Coach Job", job.name, "stage", "Ready")
		with patch("coach_works.services.delivery.refuse_without_qc_pass"):
			dn = frappe.get_doc("Delivery Note", deliver(job.name))
		self.assertEqual(dn.company, self.other)
		self.assertEqual(dn.docstatus, 1)
		rows = [row for row in dn.items if row.item_code == fg]
		self.assertTrue(rows)
		self.assertEqual({row.warehouse for row in rows}, {self.fg_b})

	def test_warranty_entry_uses_company_accounts(self):
		original = make_coach_job(company=self.other)
		job = make_warranty_job(original, with_estimate=False)
		self.assertEqual(job.company, self.other)
		fg = make_stock_item("_Test Coach B Warranty Build", rate=100)
		self.receive_build(fg)
		frappe.db.set_value("Coach Job", job.name, "stage", "Ready")
		# the Work Order chain is covered by the single-company warranty tests: here the build is given
		with (
			patch("coach_works.services.warranty.refuse_without_qc_pass"),
			patch("coach_works.services.warranty._finished_builds", return_value=[(fg, 1)]) as builds,
		):
			entry = frappe.get_doc("Stock Entry", close_warranty_job(job.name))
		builds.assert_called_once_with(ANY, self.fg_b)
		self.assertEqual(entry.company, self.other)
		self.assertEqual(entry.docstatus, 1)
		row = next(row for row in entry.items if row.item_code == fg)
		self.assertEqual(row.s_warehouse, self.fg_b)
		self.assertEqual(row.expense_account, self.expense_b)
		# and company A's account is not the one used
		self.assertNotEqual(row.expense_account, self.settings.warranty_expense_account)

	def test_subcontract_order_company(self):
		job = make_coach_job(company=self.other)
		item = make_stock_item("_Test Coach B Material", rate=100)
		make_stock_entry(
			item_code=item,
			qty=10,
			rate=100,
			to_warehouse=self.store_b,
			company=self.other,
			posting_date=nowdate(),
		)
		estimate = make_estimate(
			job.name,
			operations=[
				{
					"operation": "Fabrication",
					"workstation": WORKSTATION,
					"planned_hours": 2,
					"labour_rate": 100,
					"execution": "Subcontract",
				}
			],
			materials=[{"operation": "Fabrication", "item_code": item, "qty": 2, "rate": 100}],
		)
		frappe.db.set_value("Build Estimate", estimate.name, "status", "Accepted")
		plan = get_start_plan(job.name)
		for row in plan:
			row.update({"execution": "Subcontract", "supplier": make_supplier(), "subcontract_rate": 5000})
		start_work(job.name, plan, self.store_b)
		orders = frappe.get_all(
			"Subcontracting Order",
			filters={"coach_job": job.name},
			fields=["name", "company", "purchase_order"],
		)
		self.assertTrue(orders)
		for order in orders:
			self.assertEqual(order.company, self.other)
			self.assertEqual(
				frappe.db.get_value("Purchase Order", order.purchase_order, "company"), self.other
			)
