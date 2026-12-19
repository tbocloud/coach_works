import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.services.production import get_start_plan, start_work
from coach_works.tests.factory import make_ordered_job, make_warehouse, setup_coach_settings

STORE = "Stores - _TC"


class TestStartWork(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		self.job, self.estimate, self.sales_order = make_ordered_job()

	def test_get_start_plan_rows(self):
		plan = get_start_plan(self.job.name)
		self.assertEqual([r["operation"] for r in plan], ["Fabrication", "Electrical", "Paint"])
		self.assertEqual([r["idx"] for r in plan], [1, 2, 3])
		self.assertEqual(
			[r["wip_warehouse"] for r in plan],
			["Work In Progress - _TC", "_Test Coach WIP B - _TC", "Work In Progress - _TC"],
		)
		self.assertEqual({r["execution"] for r in plan}, {"In-house"})

	def test_start_work_creates_chain(self):
		plan = get_start_plan(self.job.name)
		# the dialog may send an operation to another WIP
		plan[2]["wip_warehouse"] = make_warehouse("_Test Coach Paint WIP")
		wo_name = start_work(self.job.name, frappe.as_json(plan), STORE)

		fg = f"BW-{self.job.name}"
		for idx in (1, 2):
			self.assertTrue(frappe.db.exists("Item", f"{fg}-OP{idx}"))
		self.assertFalse(frappe.db.exists("Item", f"{fg}-OP3"))
		self.assertEqual(
			frappe.db.get_value("Item", f"{fg}-OP1", "item_name"), f"Fabrication \u2013 {self.job.title}"
		)

		wo = frappe.get_doc("Work Order", wo_name)
		self.assertEqual(wo.docstatus, 1)
		self.assertEqual(wo.production_item, fg)
		self.assertEqual(wo.sales_order, self.sales_order)
		self.assertTrue(wo.sales_order_item)
		self.assertEqual(wo.project, self.job.project)
		self.assertEqual(wo.coach_job, self.job.name)

		bom = frappe.get_doc("BOM", wo.bom_no)
		self.assertEqual(bom.docstatus, 1)
		self.assertTrue(bom.track_semi_finished_goods)
		self.assertEqual([op.finished_good for op in bom.operations], [f"{fg}-OP1", f"{fg}-OP2", fg])
		self.assertTrue(bom.operations[-1].is_final_finished_good)

		job_cards = frappe.get_all(
			"Job Card",
			filters={"work_order": wo_name},
			fields=["name", "operation", "wip_warehouse", "coach_job", "project"],
			order_by="sequence_id asc",
		)
		self.assertEqual([jc.operation for jc in job_cards], ["Fabrication", "Electrical", "Paint"])
		self.assertEqual([jc.wip_warehouse for jc in job_cards], [r["wip_warehouse"] for r in plan])
		self.assertEqual({jc.coach_job for jc in job_cards}, {self.job.name})
		self.assertEqual({jc.project for jc in job_cards}, {self.job.project})

		transfers = frappe.get_all(
			"Stock Entry",
			filters={
				"work_order": wo_name,
				"purpose": "Material Transfer for Manufacture",
				"docstatus": 1,
			},
			fields=["name", "job_card", "coach_job"],
		)
		self.assertEqual(len(transfers), 1)
		self.assertEqual(transfers[0].job_card, job_cards[0].name)
		self.assertEqual(transfers[0].coach_job, self.job.name)

		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "stage"), "In Work")

	def test_start_work_twice_is_refused(self):
		plan = get_start_plan(self.job.name)
		wo_name = start_work(self.job.name, plan, STORE)
		with self.assertRaises(frappe.ValidationError) as caught:
			start_work(self.job.name, plan, STORE)
		self.assertIn(wo_name, str(caught.exception))
		self.assertEqual(frappe.db.count("Work Order", {"coach_job": self.job.name, "docstatus": 1}), 1)

	def test_subcontract_without_supplier_is_refused(self):
		plan = get_start_plan(self.job.name)
		plan[1].update({"execution": "Subcontract", "supplier": None})
		with self.assertRaises(frappe.ValidationError):
			start_work(self.job.name, plan, STORE)
		self.assertFalse(frappe.db.exists("Work Order", {"coach_job": self.job.name}))
