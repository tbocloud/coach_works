import frappe
from erpnext.tests.utils import ERPNextTestSuite
from frappe.utils import flt

from coach_works.services.production import (
	change_wip,
	finish_operation,
	get_start_plan,
	issue_materials,
	start_work,
)
from coach_works.services.subcontract import (
	_mapped,
	ensure_service_item,
	get_subcontract_plan,
	receive,
	send_materials,
)
from coach_works.services.test_production import cards_of, log_time, stock_qty
from coach_works.tests.factory import (
	make_ordered_job,
	make_stock_item,
	make_supplier,
	make_warehouse,
	make_worker,
	setup_coach_settings,
)

STORE = "Stores - _TC"
WIP = "Work In Progress - _TC"
WIP_B = "_Test Coach WIP B - _TC"
FG_STORE = "Finished Goods - _TC"


def subcontract_plan(job: str, operations: tuple, rate: float = 5000) -> list[dict]:
	plan = get_start_plan(job)
	for row in plan:
		if row["operation"] in operations:
			row.update({"execution": "Subcontract", "supplier": make_supplier(), "subcontract_rate": rate})
	return plan


def order_of(card: str) -> str:
	return frappe.db.get_value("Subcontracting Order Item", {"job_card": card, "docstatus": 1}, "parent")


def sent_rows(order: str) -> list[tuple]:
	entries = frappe.get_all(
		"Stock Entry",
		filters={"subcontracting_order": order, "purpose": "Send to Subcontractor", "docstatus": 1},
		pluck="name",
	)
	return sorted(
		(row.item_code, row.s_warehouse, row.t_warehouse, row.qty)
		for name in entries
		for row in frappe.get_doc("Stock Entry", name).items
	)


class TestSubcontract(ERPNextTestSuite):
	"""Whole job, some operations, all, some or no materials (Task 12)."""

	def setUp(self):
		setup_coach_settings()

	def test_service_item(self):
		item = ensure_service_item("Electrical")
		self.assertEqual(item, "Subcontract - Electrical")
		values = frappe.db.get_value(
			"Item", item, ["is_stock_item", "is_purchase_item", "is_sales_item"], as_dict=True
		)
		self.assertEqual((values.is_stock_item, values.is_purchase_item, values.is_sales_item), (0, 1, 0))
		self.assertEqual(ensure_service_item("Electrical"), item)

	def test_whole_job_subcontract(self):
		job, _estimate, _so = make_ordered_job()
		fg = f"BW-{job.name}"
		plan = subcontract_plan(job.name, ("Fabrication", "Electrical", "Paint"))
		work_order = start_work(job.name, plan, STORE)
		cards = cards_of(work_order)

		# nothing is issued for an operation done by a subcontractor
		self.assertFalse(
			frappe.db.exists(
				"Stock Entry",
				{"work_order": work_order, "purpose": "Material Transfer for Manufacture", "docstatus": 1},
			)
		)
		orders = {operation: order_of(card) for operation, card in cards.items()}
		for operation, order in orders.items():
			self.assertTrue(order, operation)
			sco = frappe.get_doc("Subcontracting Order", order)
			self.assertEqual(sco.coach_job, job.name)
			self.assertEqual(sco.supplier, make_supplier())
			po = frappe.get_doc("Purchase Order", sco.purchase_order)
			self.assertEqual((po.docstatus, po.is_subcontracted, po.coach_job), (1, 1, job.name))
			self.assertEqual(po.project, job.project)
			self.assertEqual(po.items[0].item_code, f"Subcontract - {operation}")
			self.assertEqual(po.items[0].rate, 5000)
			# the subcontractor works in the operation's work store
			self.assertEqual(
				sco.supplier_warehouse, frappe.db.get_value("Job Card", cards[operation], "wip_warehouse")
			)

		# the output goes to the next operation's work store, the last one to finished goods
		self.assertEqual(
			frappe.get_doc("Subcontracting Order", orders["Fabrication"]).items[0].warehouse, WIP_B
		)
		self.assertEqual(frappe.get_doc("Subcontracting Order", orders["Electrical"]).items[0].warehouse, WIP)
		self.assertEqual(frappe.get_doc("Subcontracting Order", orders["Paint"]).items[0].item_code, fg)
		self.assertEqual(frappe.get_doc("Subcontracting Order", orders["Paint"]).items[0].warehouse, FG_STORE)

		for operation in ("Fabrication", "Electrical", "Paint"):
			material = f"_Test Coach {operation} Material"
			before = stock_qty(material, STORE)
			self.assertTrue(send_materials(orders[operation]))
			self.assertEqual(stock_qty(material, STORE), before - 2)
			receipt = receive(orders[operation])
			self.assertEqual(frappe.db.get_value("Subcontracting Receipt", receipt, "docstatus"), 1)
			card = frappe.get_doc("Job Card", cards[operation])
			self.assertEqual((card.docstatus, card.manufactured_qty), (1, 1))

		self.assertEqual(stock_qty(f"{fg}-OP1", WIP_B), 0)
		self.assertEqual(stock_qty(f"{fg}-OP2", WIP), 0)
		self.assertEqual(stock_qty(fg, FG_STORE), 1)
		self.assertEqual(frappe.db.get_value("Work Order", work_order, "status"), "Completed")
		self.assertEqual(frappe.db.get_value("Coach Job", job.name, "stage"), "Quality Check")

	def test_partial_material_subcontract(self):
		"""Review Focus 1: Electrical is subcontracted with 3 materials; the subcontractor buys one."""
		wire = make_stock_item("_Test Coach Electrical Wire", rate=50, qty=10)
		lamp = make_stock_item("_Test Coach Electrical Lamp", rate=80, qty=10)
		job, _estimate, _so = make_ordered_job(
			extra_materials=(
				{"operation": "Electrical", "item_code": wire, "qty": 3, "rate": 50},
				{
					"operation": "Electrical",
					"item_code": lamp,
					"qty": 4,
					"rate": 80,
					"send_to_subcontractor": 0,
				},
			)
		)
		fg = f"BW-{job.name}"
		electrical_material = "_Test Coach Electrical Material"
		lamp_in_store = stock_qty(lamp, STORE)
		work_order = start_work(job.name, subcontract_plan(job.name, ("Electrical",)), STORE)
		cards = cards_of(work_order)
		order = order_of(cards["Electrical"])

		# the lamp is bought by the subcontractor: it is not on the order and is never sent
		supplied = {row.rm_item_code for row in frappe.get_doc("Subcontracting Order", order).supplied_items}
		self.assertNotIn(lamp, supplied)
		self.assertTrue({electrical_material, wire} <= supplied)
		self.assertTrue(send_materials(order))
		self.assertEqual(
			sent_rows(order), sorted([(electrical_material, STORE, WIP_B, 2), (wire, STORE, WIP_B, 3)])
		)
		self.assertEqual(stock_qty(lamp, STORE), lamp_in_store)
		# nothing more to send
		self.assertIsNone(send_materials(order))

		# the in-house operations still transfer and finish normally
		log_time(cards["Fabrication"], 8)
		finish_operation(cards["Fabrication"])
		receive(order)
		self.assertEqual(stock_qty(f"{fg}-OP1", WIP_B), 0)
		self.assertEqual(stock_qty(electrical_material, WIP_B), 0)
		self.assertEqual(stock_qty(wire, WIP_B), 0)
		self.assertEqual(stock_qty(f"{fg}-OP2", WIP), 1)

		issue_materials(cards["Paint"], STORE)
		log_time(cards["Paint"], 10)
		finish_operation(cards["Paint"])
		self.assertEqual(stock_qty(lamp, STORE), lamp_in_store)
		self.assertEqual(stock_qty(fg, FG_STORE), 1)
		self.assertEqual(frappe.db.get_value("Work Order", work_order, "status"), "Completed")
		self.assertEqual(frappe.db.get_value("Coach Job", job.name, "stage"), "Quality Check")

	def test_send_materials_takes_reduced_rows(self):
		job, _estimate, _so = make_ordered_job()
		work_order = start_work(job.name, subcontract_plan(job.name, ("Electrical",)), STORE)
		order = order_of(cards_of(work_order)["Electrical"])
		material = "_Test Coach Electrical Material"

		self.assertIsNone(send_materials(order, [{"item_code": material, "qty": 0}]))
		with self.assertRaises(frappe.ValidationError):
			send_materials(order, [{"item_code": material, "qty": 5}])
		send_materials(order, frappe.as_json([{"item_code": material, "qty": 1}]))
		self.assertEqual(sent_rows(order), [(material, STORE, WIP_B, 1)])
		send_materials(order)
		self.assertEqual(stock_qty(material, WIP_B), 2)

	def test_no_material_subcontract(self):
		job, _estimate, _so = make_ordered_job(without_materials=("Electrical",))
		fg = f"BW-{job.name}"
		work_order = start_work(job.name, subcontract_plan(job.name, ("Electrical",)), STORE)
		cards = cards_of(work_order)
		order = order_of(cards["Electrical"])

		# Fabrication's output is made straight into Electrical's work store: nothing to send
		self.assertIsNone(send_materials(order))
		self.assertEqual(sent_rows(order), [])

		# the receipt waits for the earlier operation
		with self.assertRaises(frappe.ValidationError) as caught:
			receive(order)
		self.assertIn("Fabrication", str(caught.exception))

		log_time(cards["Fabrication"], 8)
		finish_operation(cards["Fabrication"])
		receipt = receive(order)
		self.assertEqual(frappe.db.get_value("Subcontracting Receipt", receipt, "docstatus"), 1)
		card = frappe.get_doc("Job Card", cards["Electrical"])
		self.assertEqual((card.docstatus, card.manufactured_qty), (1, 1))
		self.assertEqual(stock_qty(f"{fg}-OP1", WIP_B), 0)
		self.assertEqual(stock_qty(f"{fg}-OP2", WIP), 1)
		with self.assertRaises(frappe.ValidationError):
			receive(order)

	def test_change_wip_moves_the_subcontractor_delivery(self):
		job, _estimate, _so = make_ordered_job()
		fg = f"BW-{job.name}"
		work_order = start_work(job.name, subcontract_plan(job.name, ("Electrical",)), STORE)
		cards = cards_of(work_order)
		order = order_of(cards["Electrical"])

		# the subcontracted operation itself stays where its order says
		with self.assertRaises(frappe.ValidationError):
			change_wip(cards["Electrical"], None, make_warehouse("_Test Coach Other WIP"))

		# the next operation moves: the subcontractor delivers there instead
		paint_wip = make_warehouse("_Test Coach Paint WIP")
		change_wip(cards["Paint"], None, paint_wip)
		sco = frappe.get_doc("Subcontracting Order", order)
		self.assertEqual(sco.items[0].warehouse, paint_wip)
		self.assertEqual(
			frappe.db.get_value("Purchase Order Item", {"parent": sco.purchase_order}, "warehouse"), paint_wip
		)

		send_materials(order)
		log_time(cards["Fabrication"], 8)
		finish_operation(cards["Fabrication"])
		receive(order)
		self.assertEqual(stock_qty(f"{fg}-OP2", paint_wip), 1)
		self.assertEqual(stock_qty(f"{fg}-OP2", WIP), 0)

	def test_subcontract_plan_lists_what_is_left(self):
		job, _estimate, _so = make_ordered_job()
		work_order = start_work(job.name, subcontract_plan(job.name, ("Electrical",)), STORE)
		card = cards_of(work_order)["Electrical"]

		plan = get_subcontract_plan(job.name)
		self.assertEqual([row["operation"] for row in plan], ["Electrical"])
		self.assertEqual(plan[0]["job_card"], card)
		self.assertEqual(plan[0]["subcontracting_order"], order_of(card))
		self.assertEqual([r["item_code"] for r in plan[0]["send_rows"]], ["_Test Coach Electrical Material"])
		self.assertTrue(plan[0]["can_receive"])

		send_materials(plan[0]["subcontracting_order"])
		self.assertEqual(get_subcontract_plan(job.name)[0]["send_rows"], [])


class TestSubcontractRules(ERPNextTestSuite):
	"""Fix round 1: what was not sent is bought by the subcontractor; supervisors; the setting."""

	def setUp(self):
		setup_coach_settings()

	def test_untick_in_dialog_means_supplier_buys(self):
		wire = make_stock_item("_Test Coach Electrical Wire", rate=50, qty=10)
		job, _estimate, _so = make_ordered_job(
			extra_materials=({"operation": "Electrical", "item_code": wire, "qty": 3, "rate": 50},)
		)
		material = "_Test Coach Electrical Material"
		work_order = start_work(job.name, subcontract_plan(job.name, ("Electrical",)), STORE)
		cards = cards_of(work_order)
		order = order_of(cards["Electrical"])
		wire_in_store = stock_qty(wire, STORE)
		material_in_store = stock_qty(material, STORE)

		# the wire is unticked and only 1 of the 2 of the material is sent
		send_materials(
			order,
			[{"item_code": material, "qty": 1}, {"item_code": wire, "qty": 3, "send": 0}],
		)
		self.assertEqual(sent_rows(order), [(material, STORE, WIP_B, 1)])
		not_sent = {row["item_code"]: row["qty"] for row in get_subcontract_plan(job.name)[0]["not_sent"]}
		self.assertEqual(not_sent, {material: 1, wire: 3})

		log_time(cards["Fabrication"], 8)
		finish_operation(cards["Fabrication"])
		receipt = receive(order)
		self.assertEqual(frappe.db.get_value("Subcontracting Receipt", receipt, "docstatus"), 1)
		consumed = {
			row.rm_item_code: row.consumed_qty
			for row in frappe.get_doc("Subcontracting Receipt", receipt).supplied_items
		}
		self.assertEqual(consumed.get(material), 1)
		self.assertNotIn(wire, consumed)

		# the subcontractor bought the rest: nothing more left our store, nothing stays reserved
		self.assertEqual(stock_qty(wire, STORE), wire_in_store)
		self.assertEqual(stock_qty(material, STORE), material_in_store - 1)
		self.assertEqual(stock_qty(material, WIP_B), 0)
		self.assertEqual(
			flt(
				frappe.db.get_value(
					"Bin", {"item_code": wire, "warehouse": STORE}, "reserved_qty_for_sub_contract"
				)
			),
			0,
		)
		self.assertEqual(stock_qty(f"BW-{job.name}-OP2", WIP), 1)

	def test_supervisor_can_subcontract(self):
		supervisor_user, supervisor = make_worker("Coach Test Sub Boss", ["Coach Supervisor"])
		job, estimate, _so = make_ordered_job(supervisor=supervisor)
		frappe.db.set_value(
			"Build Estimate Operation",
			{"parent": estimate.name, "operation": "Electrical"},
			"subcontract_rate",
			4000,
		)
		self.addCleanup(frappe.set_user, "Administrator")
		# masters first: a supervisor may not create a Supplier
		plan = subcontract_plan(job.name, ("Electrical",))

		frappe.set_user(supervisor_user)
		# a supervisor sees no rates: the estimate's rate is used
		work_order = start_work(job.name, plan, STORE)
		self.assertEqual(frappe.session.user, supervisor_user)
		cards = cards_of(work_order)
		order = order_of(cards["Electrical"])
		self.assertTrue(send_materials(order))
		log_time(cards["Fabrication"], 8)
		finish_operation(cards["Fabrication"])
		receipt = receive(order)
		self.assertEqual(frappe.session.user, supervisor_user)

		frappe.set_user("Administrator")
		po = frappe.get_doc(
			"Purchase Order", frappe.db.get_value("Subcontracting Order", order, "purchase_order")
		)
		self.assertEqual((po.docstatus, po.owner, po.items[0].rate), (1, supervisor_user, 4000))
		self.assertEqual(frappe.db.get_value("Subcontracting Order", order, "owner"), supervisor_user)
		self.assertEqual(
			frappe.db.get_value("Subcontracting Receipt", receipt, ["docstatus", "owner"]),
			(1, supervisor_user),
		)
		self.assertEqual(frappe.db.get_value("Job Card", cards["Electrical"], "docstatus"), 1)

	def test_start_work_needs_bom_backflush(self):
		job, _estimate, _so = make_ordered_job()
		with self.change_settings(
			"Buying Settings",
			{"backflush_raw_materials_of_subcontract_based_on": "Material Transferred for Subcontract"},
		):
			with self.assertRaises(frappe.ValidationError) as caught:
				start_work(job.name, subcontract_plan(job.name, ("Electrical",)), STORE)
		self.assertIn("Backflush Raw Materials of Subcontract Based On", str(caught.exception))
		self.assertFalse(frappe.db.exists("Work Order", {"coach_job": job.name}))

	def test_mapping_as_administrator_keeps_the_session(self):
		supervisor_user, _supervisor = make_worker("Coach Test Map Boss", ["Coach Supervisor"])
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(supervisor_user)
		frappe.local.session.sid = "test-sid"
		frappe.local.session.data["csrf_token"] = "test-token"
		data = frappe.local.session.data
		form_dict = frappe.local.form_dict
		form_dict["cmd"] = "test.cmd"
		seen = {}

		def mapper(name):
			seen["user"] = frappe.session.user
			return frappe.new_doc("ToDo")

		doc = _mapped(mapper, "x")
		self.assertEqual(seen["user"], "Administrator")
		self.assertEqual(doc.owner, supervisor_user)
		self.assertEqual(frappe.session.user, supervisor_user)
		self.assertEqual(frappe.local.session.sid, "test-sid")
		self.assertIs(frappe.local.session.data, data)
		self.assertEqual(frappe.local.session.data["csrf_token"], "test-token")
		self.assertIs(frappe.local.form_dict, form_dict)
		self.assertEqual(frappe.local.form_dict["cmd"], "test.cmd")
