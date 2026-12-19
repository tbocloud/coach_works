import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.services.production import (
	change_wip,
	finish_operation,
	get_issue_plan,
	get_start_plan,
	issue_materials,
	return_materials,
	start_work,
)
from coach_works.tests.factory import (
	enable_perpetual_inventory,
	make_employee,
	make_ordered_job,
	make_stock_item,
	make_warehouse,
	setup_coach_settings,
)

STORE = "Stores - _TC"


class TestStartWork(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		self.supervisor = make_employee("Coach Test Supervisor")
		self.job, self.estimate, self.sales_order = make_ordered_job(supervisor=self.supervisor)

	def test_get_start_plan_rows(self):
		plan = get_start_plan(self.job.name)
		self.assertEqual([r["operation"] for r in plan], ["Fabrication", "Electrical", "Paint"])
		self.assertEqual([r["idx"] for r in plan], [1, 2, 3])
		self.assertEqual(
			[r["wip_warehouse"] for r in plan],
			["Work In Progress - _TC", "_Test Coach WIP B - _TC", "Work In Progress - _TC"],
		)
		self.assertEqual({r["execution"] for r in plan}, {"In-house"})
		self.assertFalse(plan[0]["warning"])

	def test_start_work_creates_chain(self):
		plan = get_start_plan(self.job.name)
		# the dialog may send an operation to another WIP
		plan[2]["wip_warehouse"] = make_warehouse("_Test Coach Paint WIP")
		fabrication_material = "_Test Coach Fabrication Material"
		store_qty_before = stock_qty(fabrication_material, STORE)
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
			fields=["name", "operation", "wip_warehouse", "coach_job", "project", "coach_supervisor"],
			order_by="sequence_id asc",
		)
		self.assertEqual([jc.operation for jc in job_cards], ["Fabrication", "Electrical", "Paint"])
		self.assertEqual([jc.wip_warehouse for jc in job_cards], [r["wip_warehouse"] for r in plan])
		self.assertEqual({jc.coach_job for jc in job_cards}, {self.job.name})
		self.assertEqual({jc.project for jc in job_cards}, {self.job.project})
		self.assertEqual({jc.coach_supervisor for jc in job_cards}, {self.supervisor})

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
		transfer = frappe.get_doc("Stock Entry", transfers[0].name)
		self.assertEqual(
			[(row.item_code, row.s_warehouse, row.t_warehouse, row.qty) for row in transfer.items],
			[(fabrication_material, STORE, plan[0]["wip_warehouse"], 2)],
		)
		self.assertEqual(stock_qty(fabrication_material, STORE), store_qty_before - 2)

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


class TestStartWorkWithoutMaterials(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()

	def test_middle_operation_without_materials_skips_transfer(self):
		job, _estimate, _so = make_ordered_job(without_materials=("Electrical",))
		wo_name = start_work(job.name, get_start_plan(job.name), STORE)
		cards = {
			jc.operation: jc
			for jc in frappe.get_all(
				"Job Card",
				filters={"work_order": wo_name},
				fields=["operation", "skip_material_transfer", "backflush_from_wip_warehouse"],
			)
		}
		# Electrical only works on Fabrication's output, which is made straight into its WIP
		self.assertEqual(cards["Electrical"].skip_material_transfer, 1)
		self.assertEqual(cards["Electrical"].backflush_from_wip_warehouse, 1)
		# Fabrication and Paint take materials from the store
		for operation in ("Fabrication", "Paint"):
			self.assertEqual(cards[operation].skip_material_transfer, 0)

	def test_first_operation_without_materials_is_warned_and_refused(self):
		job, _estimate, _so = make_ordered_job(without_materials=("Fabrication",))
		plan = get_start_plan(job.name)
		self.assertIn("Fabrication", plan[0]["warning"])
		self.assertIn("has no materials", plan[0]["warning"])
		with self.assertRaises(frappe.ValidationError):
			start_work(job.name, plan, STORE)
		self.assertFalse(frappe.db.exists("Work Order", {"coach_job": job.name}))


class TestMaterialsAndFinish(ERPNextTestSuite):
	"""Issue, return, change of place and finish, per operation (Task 10)."""

	def setUp(self):
		setup_coach_settings()
		self.job, _estimate, _so = make_ordered_job()

	def start(self, plan=None):
		self.work_order = start_work(self.job.name, plan or get_start_plan(self.job.name), STORE)
		self.cards = cards_of(self.work_order)
		return self.work_order

	def finish_all(self):
		"""Issue (when needed), log time and finish the three operations in order."""
		entries = []
		for hour, operation in enumerate(("Fabrication", "Electrical", "Paint"), start=8):
			card = self.cards[operation]
			if operation != "Fabrication":  # Start Work issued Fabrication's materials
				issue_materials(card, STORE)
			log_time(card, hour)
			entries.append(finish_operation(card))
		return entries

	def test_issue_materials_moves_store_to_wip(self):
		self.start()
		card = frappe.get_doc("Job Card", self.cards["Paint"])
		material = "_Test Coach Paint Material"
		store_before = stock_qty(material, STORE)
		wip_before = stock_qty(material, card.wip_warehouse)

		entry = frappe.get_doc("Stock Entry", issue_materials(card.name, STORE))

		self.assertEqual(entry.docstatus, 1)
		self.assertEqual(entry.purpose, "Material Transfer for Manufacture")
		self.assertEqual(entry.coach_job, self.job.name)
		# only the paint material: the previous step's output is made straight into this WIP
		self.assertEqual([row.item_code for row in entry.items], [material])
		self.assertEqual(stock_qty(material, STORE), store_before - 2)
		self.assertEqual(stock_qty(material, card.wip_warehouse), wip_before + 2)

	def test_issue_materials_takes_a_reduced_quantity(self):
		self.start()
		card = self.cards["Paint"]
		material = "_Test Coach Paint Material"
		store_before = stock_qty(material, STORE)
		issue_materials(card, STORE, frappe.as_json([{"item_code": material, "qty": 1}]))
		self.assertEqual(stock_qty(material, STORE), store_before - 1)
		with self.assertRaises(frappe.ValidationError) as caught:
			issue_materials(card, STORE, [{"item_code": material, "qty": 5}])
		self.assertIn("only 1", str(caught.exception))

	def test_issue_materials_reports_shortage(self):
		self.start()
		card = self.cards["Paint"]
		short_store = make_warehouse("_Test Coach Short Store")
		make_stock_item("_Test Coach Paint Material", qty=1, warehouse=short_store)

		with self.assertRaises(frappe.ValidationError) as caught:
			issue_materials(card, short_store)

		message = str(caught.exception)
		self.assertIn("_Test Coach Paint Material", message)
		self.assertIn("need 2", message)
		self.assertIn("have 1", message)
		self.assertFalse(frappe.db.exists("Stock Entry", {"job_card": card}))
		self.assertEqual(stock_qty("_Test Coach Paint Material", short_store), 1)

	def test_issue_plan_lists_operations_not_yet_issued(self):
		self.start()
		plan = get_issue_plan(self.job.name)
		# Start Work issued Fabrication already
		self.assertEqual([row["operation"] for row in plan], ["Electrical", "Paint"])
		self.assertEqual(plan[0]["wip_warehouse"], "_Test Coach WIP B - _TC")
		self.assertEqual(
			[(r["item_code"], r["qty"]) for r in plan[0]["rows"]], [("_Test Coach Electrical Material", 2)]
		)

	def test_return_materials(self):
		self.start()
		card = self.cards["Paint"]
		material = "_Test Coach Paint Material"
		wip = frappe.db.get_value("Job Card", card, "wip_warehouse")
		issue_materials(card, STORE)
		store_before = stock_qty(material, STORE)
		wip_before = stock_qty(material, wip)

		entry = frappe.get_doc("Stock Entry", return_materials(card, [{"item_code": material, "qty": 1}]))

		self.assertEqual(entry.docstatus, 1)
		self.assertEqual(entry.purpose, "Material Transfer")
		self.assertEqual(
			(entry.job_card, entry.work_order, entry.coach_job), (card, self.work_order, self.job.name)
		)
		self.assertEqual([(r.s_warehouse, r.t_warehouse, r.qty) for r in entry.items], [(wip, STORE, 1)])
		self.assertEqual(stock_qty(material, STORE), store_before + 1)
		self.assertEqual(stock_qty(material, wip), wip_before - 1)
		self.assertEqual(card_item_transferred(card, material), 1)

		with self.assertRaises(frappe.ValidationError):
			return_materials(card, [{"item_code": material, "qty": 5}])

		# all of it back: the card has nothing in its WIP, and it can be issued again
		return_materials(card, [{"item_code": material, "qty": 1}])
		self.assertEqual(card_item_transferred(card, material), 0)
		self.assertEqual(frappe.db.get_value("Job Card", card, "transferred_qty"), 0)
		issue_materials(card, STORE)
		self.assertEqual(card_item_transferred(card, material), 2)

	def test_partial_return_then_issue_again(self):
		"""Default settings: issue 2, return 1, issue that 1 again."""
		self.start()
		card = self.cards["Paint"]
		material = "_Test Coach Paint Material"
		issue_materials(card, STORE)
		return_materials(card, [{"item_code": material, "qty": 1}])
		self.assertEqual(card_item_transferred(card, material), 1)
		self.assertEqual(work_order_item_transferred(self.work_order, material), 1)

		issue_materials(card, STORE, [{"item_code": material, "qty": 1}])
		self.assertEqual(card_item_transferred(card, material), 2)
		self.assertEqual(work_order_item_transferred(self.work_order, material), 2)

	def test_return_issue_return_and_cancel(self):
		self.start()
		card = self.cards["Paint"]
		material = "_Test Coach Paint Material"
		wip = frappe.db.get_value("Job Card", card, "wip_warehouse")
		issue_materials(card, STORE)
		return_materials(card, [{"item_code": material, "qty": 2}])
		issue_materials(card, STORE)
		self.assertEqual(card_item_transferred(card, material), 2)
		last_return = return_materials(card, [{"item_code": material, "qty": 1}])
		self.assertEqual(card_item_transferred(card, material), 1)

		frappe.get_doc("Stock Entry", last_return).cancel()

		self.assertEqual(card_item_transferred(card, material), 2)
		self.assertEqual(work_order_item_transferred(self.work_order, material), 2)
		self.assertEqual(stock_qty(material, wip), 2)
		# nothing more can be issued: all of it is in the WIP again
		with self.assertRaises(frappe.ValidationError):
			issue_materials(card, STORE)

	def test_issue_materials_checks_store_and_rows(self):
		self.start()
		card = self.cards["Paint"]
		with self.assertRaises(frappe.ValidationError):
			issue_materials(card, "All Warehouses - _TC")  # a group
		with self.assertRaises(frappe.ValidationError) as caught:
			issue_materials(card, STORE, [{"item_code": "_Test Coach Paint Material", "qty": 0}])
		self.assertIn("Enter how much to issue", str(caught.exception))
		with self.assertRaises(frappe.ValidationError) as caught:
			issue_materials(card, STORE, [{"item_code": "_Test Coach Fabrication Material", "qty": 1}])
		self.assertIn("is not a material of", str(caught.exception))
		self.assertFalse(frappe.db.exists("Stock Entry", {"job_card": card}))

	def test_change_wip_of_first_operation_moves_the_work_order_wip(self):
		self.start()
		fabrication = self.cards["Fabrication"]
		return_materials(fabrication, [{"item_code": "_Test Coach Fabrication Material", "qty": 2}])
		new_wip = make_warehouse("_Test Coach Frame Bay")
		change_wip(fabrication, None, new_wip)
		self.assertEqual(frappe.db.get_value("Work Order", self.work_order, "wip_warehouse"), new_wip)
		self.assertEqual(frappe.db.get_value("Job Card", fabrication, "wip_warehouse"), new_wip)

	def test_change_wip_only_before_issue(self):
		self.start()
		electrical, fabrication = self.cards["Electrical"], self.cards["Fabrication"]
		new_wip = make_warehouse("_Test Coach Wiring Bay")

		change_wip(electrical, "_Test Coach WS-A", new_wip)

		card = frappe.get_doc("Job Card", electrical)
		self.assertEqual((card.workstation, card.wip_warehouse), ("_Test Coach WS-A", new_wip))
		operation = frappe.db.get_value(
			"Work Order Operation", card.operation_id, ["workstation", "wip_warehouse"], as_dict=True
		)
		self.assertEqual((operation.workstation, operation.wip_warehouse), ("_Test Coach WS-A", new_wip))
		# Fabrication's output now lands in the new place
		self.assertEqual(frappe.db.get_value("Job Card", fabrication, "target_warehouse"), new_wip)

		issue_materials(electrical, STORE)
		self.assertEqual(stock_qty("_Test Coach Electrical Material", new_wip), 2)
		with self.assertRaises(frappe.ValidationError) as caught:
			change_wip(electrical, None, "_Test Coach WIP B - _TC")
		self.assertIn("Materials are already in", str(caught.exception))
		self.assertIn("Return them first", str(caught.exception))
		self.assertEqual(frappe.db.get_value("Job Card", electrical, "wip_warehouse"), new_wip)

		# once they are returned, the place can change again
		return_materials(electrical, [{"item_code": "_Test Coach Electrical Material", "qty": 2}])
		change_wip(electrical, None, "_Test Coach WIP B - _TC")
		self.assertEqual(
			frappe.db.get_value("Job Card", electrical, "wip_warehouse"), "_Test Coach WIP B - _TC"
		)

	def test_change_wip_after_previous_output_is_refused(self):
		self.start()
		log_time(self.cards["Fabrication"], 8)
		finish_operation(self.cards["Fabrication"])
		with self.assertRaises(frappe.ValidationError) as caught:
			change_wip(self.cards["Electrical"], None, make_warehouse("_Test Coach Wiring Bay"))
		self.assertIn("previous job's output is already in", str(caught.exception))

	def test_last_output_made_with_erpnext_button_moves_to_qc(self):
		self.start()
		for hour, operation in enumerate(("Fabrication", "Electrical"), start=8):
			if operation != "Fabrication":
				issue_materials(self.cards[operation], STORE)
			log_time(self.cards[operation], hour)
			finish_operation(self.cards[operation])
		paint = self.cards["Paint"]
		issue_materials(paint, STORE)
		log_time(paint, 10)
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "stage"), "In Work")

		# the last output recorded with ERPNext's own Job Card flow, not Finish
		jc = frappe.get_doc("Job Card", paint)
		jc.time_logs[-1].completed_qty = jc.for_quantity
		jc.submit()
		jc.make_stock_entry_for_semi_fg_item(auto_submit=True)

		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "stage"), "Quality Check")

	def test_finish_needs_time_and_order(self):
		self.start()
		with self.assertRaises(frappe.ValidationError) as caught:
			finish_operation(self.cards["Electrical"])
		self.assertIn("Fabrication", str(caught.exception))
		with self.assertRaises(frappe.ValidationError):
			finish_operation(self.cards["Fabrication"])  # no time logged yet
		self.assertEqual(frappe.db.get_value("Job Card", self.cards["Fabrication"], "docstatus"), 0)

	def test_finish_last_operation_moves_to_qc(self):
		self.start()
		fg = f"BW-{self.job.name}"
		entries = self.finish_all()

		self.assertEqual(stock_qty(fg, "Finished Goods - _TC"), 1)
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "stage"), "Quality Check")
		for name in entries:
			entry = frappe.get_doc("Stock Entry", name)
			self.assertEqual((entry.purpose, entry.docstatus), ("Manufacture", 1))
			self.assertEqual(entry.coach_job, self.job.name)
		for card in self.cards.values():
			self.assertEqual(frappe.db.get_value("Job Card", card, "docstatus"), 1)
		# every step's output was used by the next one
		self.assertEqual(stock_qty(f"{fg}-OP1", "_Test Coach WIP B - _TC"), 0)
		self.assertEqual(stock_qty(f"{fg}-OP2", "Work In Progress - _TC"), 0)

	def test_finish_when_backflush_uses_transferred_materials(self):
		"""The earlier output is never transferred, yet it is still used up."""
		with self.change_settings(
			"Manufacturing Settings",
			{"backflush_raw_materials_based_on": "Material Transferred for Manufacture"},
		):
			self.start()
			fg = f"BW-{self.job.name}"
			entries = self.finish_all()
			paint = frappe.get_doc("Stock Entry", entries[2])
			consumed = {row.item_code: row.qty for row in paint.items if row.s_warehouse}
			self.assertEqual(consumed, {"_Test Coach Paint Material": 2, f"{fg}-OP2": 1})
			self.assertEqual(stock_qty(f"{fg}-OP1", "_Test Coach WIP B - _TC"), 0)
			self.assertEqual(stock_qty(f"{fg}-OP2", "Work In Progress - _TC"), 0)
			self.assertEqual(stock_qty(fg, "Finished Goods - _TC"), 1)

	def test_issue_and_finish_when_quantities_are_checked_per_bom(self):
		with self.change_settings("Manufacturing Settings", {"validate_components_quantities_per_bom": 1}):
			self.start()
			self.finish_all()
			self.assertEqual(stock_qty(f"BW-{self.job.name}", "Finished Goods - _TC"), 1)


class TestIssueWithPerpetualInventory(ERPNextTestSuite):
	"""With perpetual inventory every outgoing row needs a valuation rate where it leaves from."""

	def setUp(self):
		enable_perpetual_inventory(self)
		setup_coach_settings()
		self.job, _estimate, _so = make_ordered_job()

	def test_issue_after_an_earlier_step_leaves_its_output_out(self):
		work_order = start_work(self.job.name, get_start_plan(self.job.name), STORE)
		cards = cards_of(work_order)
		log_time(cards["Fabrication"], 8)
		finish_operation(cards["Fabrication"])

		# Fabrication's output is in Electrical's WIP, never in the store: it is not issued
		entry = frappe.get_doc("Stock Entry", issue_materials(cards["Electrical"], STORE))
		self.assertEqual(entry.docstatus, 1)
		self.assertEqual([row.item_code for row in entry.items], ["_Test Coach Electrical Material"])
		self.assertEqual(entry.items[0].s_warehouse, STORE)


def cards_of(work_order):
	return {
		row.operation: row.name
		for row in frappe.get_all(
			"Job Card", filters={"work_order": work_order}, fields=["name", "operation"]
		)
	}


def log_time(card, hour):
	"""One hour of work on the card, on its own hour so no two cards overlap."""
	doc = frappe.get_doc("Job Card", card)
	doc.append(
		"time_logs",
		{"from_time": f"2026-12-01 {hour:02d}:00:00", "to_time": f"2026-12-01 {hour:02d}:59:00"},
	)
	doc.save()


def card_item_transferred(card, item_code):
	return frappe.db.get_value("Job Card Item", {"parent": card, "item_code": item_code}, "transferred_qty")


def work_order_item_transferred(work_order, item_code):
	return frappe.db.get_value(
		"Work Order Item", {"parent": work_order, "item_code": item_code}, "transferred_qty"
	)


def stock_qty(item_code, warehouse):
	return frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty") or 0
