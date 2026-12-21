import frappe
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from erpnext.tests.utils import ERPNextTestSuite
from frappe.utils import nowdate

from coach_works.services.production import get_start_plan, get_stores, get_wip, start_work
from coach_works.tests.factory import (
	COMPANY,
	make_coach_job,
	make_company,
	make_estimate,
	make_expense_account,
	make_operation,
	make_stock_item,
	make_warehouse,
	make_workstation,
	setup_coach_settings,
)

OTHER = "_Test Coach Company B"
WORKSTATION = "_Test Coach WS-Shared"


class TestProductionCompany(ERPNextTestSuite):
	def setUp(self):
		self.settings = setup_coach_settings()
		self.other = make_company(OTHER, "_TCB")
		self.store_b = make_warehouse("Coach B Store", self.other)
		self.fg_b = make_warehouse("Coach B FG", self.other)
		self.wip_b = make_warehouse("Coach B WIP", self.other)
		# the workstation's own warehouse belongs to _Test Company
		# a new company has perpetual inventory on: each operation books its cost to this account
		frappe.db.set_value(
			"Company",
			self.other,
			"default_operating_cost_account",
			make_expense_account("Coach B Operating Costs", self.other),
		)
		make_workstation(WORKSTATION, "Work In Progress - _TC")
		make_operation("Fabrication", WORKSTATION)
		self.settings.append(
			"company_stores",
			{"company": self.other, "default_store": self.store_b, "fg_warehouse": self.fg_b},
		)
		self.settings.save(ignore_permissions=True)

	def add_work_store(self):
		self.settings.append(
			"work_stores", {"company": self.other, "workstation": WORKSTATION, "wip_warehouse": self.wip_b}
		)
		self.settings.save(ignore_permissions=True)

	def accepted_job_b(self):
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
					"execution": "In-house",
				}
			],
			materials=[{"operation": "Fabrication", "item_code": item, "qty": 2, "rate": 100}],
		)
		frappe.db.set_value("Build Estimate", estimate.name, "status", "Accepted")
		return job

	def test_start_work_in_second_company(self):
		self.add_work_store()
		job = self.accepted_job_b()
		plan = get_start_plan(job.name)
		self.assertEqual(plan[0]["wip_warehouse"], self.wip_b)
		work_order = frappe.get_doc("Work Order", start_work(job.name, plan, self.store_b))
		self.assertEqual(work_order.company, self.other)
		self.assertEqual(work_order.wip_warehouse, self.wip_b)
		self.assertEqual(work_order.fg_warehouse, self.fg_b)
		self.assertEqual(frappe.db.get_value("BOM", work_order.bom_no, "company"), self.other)
		project = frappe.db.get_value("Coach Job", job.name, "project")
		self.assertEqual(frappe.db.get_value("Project", project, "company"), self.other)
		cards = frappe.get_all("Job Card", filters={"work_order": work_order.name}, pluck="wip_warehouse")
		self.assertEqual(set(cards), {self.wip_b})

	def test_start_work_refuses_foreign_wip(self):
		job = self.accepted_job_b()
		plan = [{"idx": 1, "operation": "Fabrication", "workstation": WORKSTATION}]
		with self.assertRaises(frappe.ValidationError) as ctx:
			start_work(job.name, plan, self.store_b)
		self.assertIn(
			f"Set the work store of {WORKSTATION} for {self.other} in Coach Works Settings.",
			str(ctx.exception),
		)
		self.assertFalse(frappe.db.exists("Work Order", {"coach_job": job.name}))
		self.assertFalse(frappe.db.get_value("Coach Job", job.name, "project"))

	def test_get_start_plan_without_work_store_does_not_throw(self):
		job = self.accepted_job_b()
		plan = get_start_plan(job.name)
		self.assertIsNone(plan[0]["wip_warehouse"])
		self.assertIn("Choose the work store", plan[0]["note"])
		self.assertIsNone(get_wip(self.other, WORKSTATION))
		self.add_work_store()
		self.assertEqual(get_wip(self.other, WORKSTATION), self.wip_b)

	def test_start_work_refuses_a_picked_foreign_wip(self):
		job = self.accepted_job_b()
		plan = [
			{
				"idx": 1,
				"operation": "Fabrication",
				"workstation": WORKSTATION,
				"wip_warehouse": "Work In Progress - _TC",
			}
		]
		with self.assertRaises(frappe.ValidationError) as ctx:
			start_work(job.name, plan, self.store_b)
		self.assertIn("cannot be used as the work store of Fabrication", str(ctx.exception))
		self.assertFalse(frappe.db.exists("Work Order", {"coach_job": job.name}))

	def test_get_stores_per_job(self):
		job_a = make_coach_job()
		job_b = make_coach_job(company=self.other)
		self.assertEqual(get_stores(job_b.name), {"default": self.store_b, "stores": [self.store_b]})
		got = get_stores(job_a.name)
		self.assertEqual(got["default"], "Stores - _TC")
		self.assertIn("Stores - _TC", got["stores"])
		self.assertNotIn(self.store_b, got["stores"])
		self.assertEqual(get_stores()["default"], "Stores - _TC")
