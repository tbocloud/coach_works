"""Subcontracted operations, on ERPNext 16's chain from the Job Card.

For each subcontracted operation, Start Work makes a subcontracting Purchase Order for the service
item `Subcontract - <Operation>` and a Subcontracting Order from it (`create_orders`).

Stock path (ERPNext's own choice in `job_card.make_subcontracting_po` and
`purchase_order.get_mapped_subcontracting_order`): the subcontractor's store is the operation's
work store (WIP).
- The previous operation makes its output straight into that store, so the output is already at
  the subcontractor and is never sent.
- Send Materials moves the operation's own materials from the store into it (`send_materials`).
- Received from Subcontractor makes the Subcontracting Receipt (`receive`): it uses up what is in
  that store as the BOM says, and puts the operation's output into the next operation's work
  store (the finished goods store after the last operation).

A material the estimate does not send to the subcontractor (`send_to_subcontractor` = 0) is put
on the operation's BOM as "sourced by supplier" (production._add_materials). ERPNext leaves it
off the Subcontracting Order, so it is never sent nor taken from our stock: the subcontractor
buys it and bills it in their rate. A line unticked or lowered in the Send Materials dialog is
bought by the subcontractor too: at the receipt, the operation's BOM and order are set to what
was sent (`_subcontractor_bought_the_rest`).

The receipt uses up materials as the BOM says (Buying Settings "Backflush Raw Materials of
Subcontract Based On" = BOM); Start Work refuses another setting (`require_bom_backflush`).

Shared work stores: several operations (or jobs) can use the same WIP warehouse. The stock checks
here look at the store as a whole, so another job's stock of the same item in a shared WIP can
satisfy them; ERPNext's own stock ledger still refuses a real shortage when the receipt posts.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, nowdate

from coach_works.services.company import job_company

SERVICE_ITEM = "Subcontract - {0}"
BY_BOM = "BOM"
COACH_ROLES = {"Coach Supervisor", "Coach Office", "Coach Manager"}


def may_handle_orders() -> bool:
	"""Who may send materials and receive the work through the Job Card buttons.

	A Coach Supervisor cannot read Subcontracting Orders (they show the subcontractor's rates), so
	these buttons read the order themselves and show only items and quantities.
	"""
	return frappe.has_permission("Subcontracting Order", "read") or bool(
		set(frappe.get_roles()) & COACH_ROLES
	)


def require_bom_backflush() -> None:
	"""The receipt must use up materials as the BOM says (see the module notes)."""
	mode = frappe.db.get_single_value("Buying Settings", "backflush_raw_materials_of_subcontract_based_on")
	if mode != BY_BOM:
		frappe.throw(
			_(
				"Subcontracting needs one setting first. Ask the manager to open Buying Settings and set "
				"Backflush Raw Materials of Subcontract Based On to BOM."
			),
			title=_("Setting needed"),
		)


def _coach_jobs_only(sco):
	if not sco.get("coach_job"):
		frappe.throw(
			_("Subcontracting Order {0} is not for a Coach job").format(frappe.bold(sco.name)),
			title=_("Not a Coach job"),
		)


def _mapped(mapper, *args):
	"""Run one ERPNext mapper as Administrator and return its (unsaved) document.

	The mappers check that the user may read the source and create the target
	(frappe/model/mapper.py:89-98) before any ignore_permissions can apply, so a Coach Supervisor
	(no Purchase Order rights, which would show rates) is refused there. Only the mapping runs as
	Administrator; the caller saves the document as the real user, who stays its owner.
	"""
	user = frappe.session.user
	if user == "Administrator":
		doc = mapper(*args)
	else:
		# frappe.set_user (frappe/__init__.py:381-394) also resets the session's sid and data
		# (csrf_token, ...), form_dict and the request cache. The request's Session saves
		# local.session after the response, so all of it is put back exactly as it was.
		local = frappe.local
		sid, data = local.session.sid, local.session.data
		saved_data = dict(data or {})
		form_dict, cache = local.form_dict, local.cache
		# audited: only the mapper runs as Administrator, after the Coach role gates; restored below
		frappe.set_user("Administrator")  # nosemgrep
		try:
			doc = mapper(*args)
		finally:
			frappe.set_user(user)  # nosemgrep
			local.session.sid = sid
			if data is not None:
				data.clear()
				data.update(saved_data)
			local.session.data = data
			local.form_dict = form_dict
			local.cache = cache
	if isinstance(doc, dict) and not hasattr(doc, "get_all_children") and doc.get("doctype"):
		doc = frappe.get_doc(doc)
	doc.owner = user
	for row in doc.get_all_children():
		row.owner = user
	return doc


# ---------------------------------------------------------------- masters


def ensure_service_item(operation: str) -> str:
	"""The non-stock purchase item `Subcontract - <Operation>`, made if missing."""
	code = SERVICE_ITEM.format(operation)
	if frappe.db.exists("Item", code):
		return code
	group = "Services" if frappe.db.exists("Item Group", "Services") else "All Item Groups"
	frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": code,
			"item_name": code[:140],
			"description": _("{0} done by a subcontractor").format(operation),
			"item_group": group,
			"stock_uom": "Nos",
			"is_stock_item": 0,
			"is_purchase_item": 1,
			"is_sales_item": 0,
			"include_item_in_manufacturing": 0,
		}
	).insert(ignore_permissions=True)
	return code


def ensure_subcontracting_bom(fg_item: str, service_item: str, bom: str) -> str:
	"""The active Subcontracting BOM: `fg_item` is made from `bom` by the service item.

	The Subcontracting Order takes its BOM from here (`subcontracting_order.populate_items_table`),
	so an existing one is pointed at `bom` (a job started again has new BOMs).
	"""
	if not bom:
		frappe.throw(_("{0} has no BOM to give to a subcontractor").format(frappe.bold(fg_item)))
	# ERPNext subcontracts only items marked so (Subcontracting BOM, Purchase and Subcontracting Order)
	if not frappe.db.get_value("Item", fg_item, "is_sub_contracted_item"):
		frappe.db.set_value("Item", fg_item, "is_sub_contracted_item", 1)

	values = {
		"finished_good": fg_item,
		"finished_good_qty": 1,
		"finished_good_bom": bom,
		"finished_good_uom": frappe.db.get_value("Item", fg_item, "stock_uom"),
		"service_item": service_item,
		"service_item_qty": 1,
		"service_item_uom": frappe.db.get_value("Item", service_item, "stock_uom"),
		"is_active": 1,
	}
	name = frappe.db.get_value("Subcontracting BOM", {"finished_good": fg_item, "is_active": 1})
	if name:
		doc = frappe.get_doc("Subcontracting BOM", name)
		if doc.finished_good_bom != bom or doc.service_item != service_item:
			doc.update(values)
			doc.save(ignore_permissions=True)
		return name
	return frappe.get_doc({"doctype": "Subcontracting BOM", **values}).insert(ignore_permissions=True).name


# ---------------------------------------------------------------- orders


def create_orders(job: str, work_order: str, rows: list[dict]) -> list[str]:
	"""Make and submit the Purchase Order and the Subcontracting Order of each subcontracted operation.

	`rows` are Start Work plan rows (execution Subcontract) with `position`, `supplier` and
	`subcontract_rate`. Returns the Subcontracting Order names.

	The orders are made from the accepted estimate's supplier and rate, like the BOMs, so the
	person starting the work need not be allowed to make purchase documents (a supervisor does
	not see costs).
	"""
	rows = [row for row in rows or [] if row]
	if not rows:
		return []
	require_bom_backflush()

	from erpnext.buying.doctype.purchase_order.purchase_order import make_subcontracting_order
	from erpnext.manufacturing.doctype.job_card.job_card import make_subcontracting_po

	project = frappe.db.get_value("Work Order", work_order, "project")
	company = job_company(job)
	cards = {
		cint(card.operation_row_id): card
		for card in frappe.get_all(
			"Job Card",
			filters={"work_order": work_order, "docstatus": 0, "is_subcontracted": 1},
			fields=["name", "operation", "operation_row_id", "finished_good", "semi_fg_bom", "wip_warehouse"],
		)
	}
	orders = []
	for row in rows:
		card = cards.get(cint(row.get("position")))
		if not card:
			frappe.throw(_("{0} has no job card to subcontract").format(frappe.bold(row.get("operation"))))
		if not row.get("supplier"):
			frappe.throw(
				_("Choose a supplier for the subcontracted operation {0}").format(frappe.bold(card.operation))
			)
		_refuse_store_as_supplier_place(card)
		service_item = ensure_service_item(card.operation)
		ensure_subcontracting_bom(card.finished_good, service_item, card.semi_fg_bom)

		po = _mapped(make_subcontracting_po, card.name)
		po.update(
			{
				"supplier": row["supplier"],
				"company": company,
				"coach_job": job,
				"project": project,
				"transaction_date": nowdate(),
				"schedule_date": nowdate(),
			}
		)
		for item in po.items:
			item.schedule_date = nowdate()
			item.rate = flt(row.get("subcontract_rate"))
			item.project = project
		po.flags.ignore_permissions = True
		po.insert()
		po.submit()

		sco = _mapped(make_subcontracting_order, po.name)
		sco.coach_job = job
		sco.project = project
		sco.flags.ignore_permissions = True
		sco.insert()
		sco.submit()
		orders.append(sco.name)
	return orders


def _refuse_store_as_supplier_place(card) -> None:
	"""ERPNext needs the subcontractor's store to differ from where the materials come from."""
	stores = set(
		frappe.get_all(
			"Job Card Item", filters={"parent": card.name, "parenttype": "Job Card"}, pluck="source_warehouse"
		)
	)
	if card.wip_warehouse in stores:
		frappe.throw(
			_(
				"The work store of {0} is {1}, where its materials come from. Choose another work store."
			).format(frappe.bold(card.operation), frappe.bold(card.wip_warehouse)),
			title=_("Wrong store"),
		)


def orders_of_card(job_card: str) -> list[str]:
	"""Submitted Subcontracting Orders of a Job Card, oldest first."""
	return list(
		dict.fromkeys(
			frappe.get_all(
				"Subcontracting Order Item",
				filters={"job_card": job_card, "docstatus": 1},
				pluck="parent",
				order_by="creation asc",
			)
		)
	)


def move_delivery(job_cards: list[str], warehouse: str) -> None:
	"""The subcontractor of these Job Cards delivers into `warehouse` (the next operation moved).

	The orders are submitted, so the rows are set directly, as Change Place does for the Job
	Cards; the stock bins' ordered quantities are then worked out again for both stores.
	"""
	if not job_cards:
		return
	from erpnext.stock.stock_balance import get_ordered_qty, update_bin_qty

	rows = frappe.get_all(
		"Subcontracting Order Item",
		filters={"job_card": ["in", job_cards], "docstatus": ["<", 2]},
		fields=["name", "parent", "item_code", "warehouse", "received_qty"],
	)
	bins = set()
	for row in rows:
		if row.warehouse == warehouse:
			continue
		if flt(row.received_qty) > 0:
			frappe.throw(
				_("The subcontractor has already delivered into {0}.").format(frappe.bold(row.warehouse)),
				title=_("Cannot move"),
			)
		frappe.db.set_value("Subcontracting Order Item", row.name, "warehouse", warehouse)
		bins.update({(row.item_code, row.warehouse), (row.item_code, warehouse)})
	for parent in {row.parent for row in rows}:
		if frappe.db.get_value("Subcontracting Order", parent, "set_warehouse"):
			frappe.db.set_value("Subcontracting Order", parent, "set_warehouse", warehouse)

	po_rows = frappe.get_all(
		"Purchase Order Item",
		filters={"job_card": ["in", job_cards], "docstatus": ["<", 2]},
		fields=["name", "parent"],
	)
	for row in po_rows:
		frappe.db.set_value("Purchase Order Item", row.name, "warehouse", warehouse)
	for parent in {row.parent for row in po_rows}:
		if frappe.db.get_value("Purchase Order", parent, "set_warehouse"):
			frappe.db.set_value("Purchase Order", parent, "set_warehouse", warehouse)

	for item_code, store in bins:
		if store:
			update_bin_qty(item_code, store, {"ordered_qty": get_ordered_qty(item_code, store)})


# ---------------------------------------------------------------- what is left


def _outputs(sco) -> set[str]:
	"""Items the job's operations make: they are made straight into the next work store."""
	from coach_works.services.production import _outputs as work_order_outputs

	outputs = set()
	for job_card in {item.job_card for item in sco.items if item.job_card}:
		work_order = frappe.db.get_value("Job Card", job_card, "work_order")
		if work_order:
			outputs |= work_order_outputs(work_order)
	return outputs


def send_rows(sco) -> list[dict]:
	"""The order's materials still to send: [{name, item_code, item_name, qty, uom, ...}]."""
	if sco.docstatus != 1 or sco.status == "Closed":
		return []
	outputs = _outputs(sco)
	rows = []
	for row in sco.supplied_items:
		if row.rm_item_code in outputs:
			continue
		qty = flt(row.required_qty) - flt(row.total_supplied_qty)
		if qty <= 1e-9:
			continue
		rows.append(
			{
				"name": row.name,
				"item_code": row.rm_item_code,
				"item_name": frappe.get_cached_value("Item", row.rm_item_code, "item_name")
				or row.rm_item_code,
				"qty": qty,
				"uom": row.stock_uom,
				"main_item_code": row.main_item_code,
				"reserve_warehouse": row.reserve_warehouse,
				"required_qty": flt(row.required_qty),
				"total_supplied_qty": flt(row.total_supplied_qty),
			}
		)
	return rows


def _shown(rows: list[dict]) -> list[dict]:
	return [{k: row[k] for k in ("item_code", "item_name", "qty", "uom")} for row in rows]


def can_receive(sco) -> bool:
	return sco.docstatus == 1 and sco.status != "Closed" and flt(sco.per_received) < 100


def card_info(jc) -> dict:
	"""What the Job Card's buttons need: its order, what is left to send, whether it can be received."""
	orders = orders_of_card(jc.name)
	if not orders:
		return {}
	sco = frappe.get_doc("Subcontracting Order", orders[-1])
	return {
		"subcontracting_order": sco.name,
		"supplier_name": sco.supplier_name or sco.supplier,
		"send_rows": send_rows(sco),
		"can_receive": can_receive(sco),
		"not_sent": _shown(not_sent_rows(sco)),
	}


@frappe.whitelist()
def get_subcontract_plan(job: str) -> list[dict]:
	"""The job's subcontracted operations with an order: what is left to send, and to receive."""
	frappe.get_doc("Coach Job", job).check_permission("read")
	if not may_handle_orders():
		return []
	cards = frappe.get_list(
		"Job Card",
		filters={"coach_job": job, "is_subcontracted": 1, "docstatus": ["<", 2]},
		fields=["name", "operation", "sequence_id"],
		order_by="sequence_id asc",
	)
	plan = []
	for card in cards:
		for order in orders_of_card(card.name):
			sco = frappe.get_doc("Subcontracting Order", order)
			plan.append(
				{
					"job_card": card.name,
					"operation": card.operation,
					"subcontracting_order": sco.name,
					"supplier_name": sco.supplier_name or sco.supplier,
					"supplier_warehouse": sco.supplier_warehouse,
					"send_rows": send_rows(sco),
					"can_receive": can_receive(sco),
					"not_sent": _shown(not_sent_rows(sco)),
				}
			)
	return plan


# ---------------------------------------------------------------- send and receive


@frappe.whitelist()
def send_materials(subcontracting_order: str, rows: str | list | None = None) -> str | None:
	"""Send the order's materials from the store to the subcontractor; return the Stock Entry.

	`rows` ([{item_code, qty}], optionally `send`: 0 to untick) limits the lines and may lower
	their quantities. The previous operation's output is never sent: it is made straight into the
	subcontractor's store. Returns None, and posts nothing, when nothing is left to send.
	"""
	from erpnext.controllers.subcontracting_controller import make_rm_stock_entry

	from coach_works.services.production import _qty, _refuse_shortage

	sco = frappe.get_doc("Subcontracting Order", subcontracting_order)
	if not may_handle_orders():
		frappe.throw_permission_error()
	_coach_jobs_only(sco)
	frappe.has_permission("Stock Entry", "create", throw=True)
	if sco.docstatus != 1 or sco.status == "Closed":
		frappe.throw(_("Subcontracting Order {0} is not open").format(frappe.bold(sco.name)))

	pending = send_rows(sco)
	if rows not in (None, ""):
		rows = (frappe.parse_json(rows) if isinstance(rows, str) else rows) or []
		wanted = {}
		for row in rows:
			if not row.get("item_code") or row.get("send") in (0, "0", False):
				continue
			wanted[row["item_code"]] = wanted.get(row["item_code"], 0.0) + flt(row.get("qty"))
		left = {}
		for row in pending:
			left[row["item_code"]] = left.get(row["item_code"], 0.0) + row["qty"]
		for item_code, qty in wanted.items():
			if qty <= 0:
				continue
			if item_code not in left:
				frappe.throw(
					_("{0} is not left to send on this order").format(frappe.bold(item_code)),
					title=_("Wrong material"),
				)
			if qty > left[item_code] + 1e-9:
				name = next(row["item_name"] for row in pending if row["item_code"] == item_code)
				frappe.throw(
					_("{0}: only {1} is left to send").format(frappe.bold(name), _qty(left[item_code])),
					title=_("Too much"),
				)
		for row in pending:
			take = min(max(flt(wanted.get(row["item_code"])), 0), row["qty"])
			wanted[row["item_code"]] = flt(wanted.get(row["item_code"])) - take
			row["qty"] = take
	picks = [row for row in pending if row["qty"] > 1e-9]
	if not picks:
		return None

	by_store = {}
	for row in picks:
		by_store.setdefault(row["reserve_warehouse"], []).append(
			frappe._dict(
				item_code=row["item_code"], item_name=row["item_name"], qty=row["qty"], conversion_factor=1
			)
		)
	for store, items in by_store.items():
		_refuse_shortage(items, store)

	rm_items = [
		{
			"name": row["name"],
			"rm_item_code": row["item_code"],
			"item_name": row["item_name"],
			"main_item_code": row["main_item_code"],
			"qty": row["qty"],
			"required_qty": row["required_qty"],
			"total_supplied_qty": row["total_supplied_qty"],
			"reserve_warehouse": row["reserve_warehouse"],
			"stock_uom": row["uom"],
		}
		for row in picks
	]
	# the mapper checks read on the order, which a supervisor lacks: it runs as Administrator
	entry = _mapped(
		make_rm_stock_entry, sco.name, rm_items, "Subcontracting Order", frappe.new_doc("Stock Entry")
	)
	entry.coach_job = sco.get("coach_job")
	entry.project = sco.project
	entry.insert()
	entry.submit()
	return entry.name


@frappe.whitelist()
def receive(subcontracting_order: str) -> str:
	"""The subcontractor's work is back: submit its Job Card and the Subcontracting Receipt.

	Materials not sent by now were bought by the subcontractor (the dialog lists them first).

	The Job Card is submitted first, so the receipt's output counts as the operation's output
	(ERPNext only counts submitted cards); the next operation can then be finished. After the last
	operation the job moves to Quality Check, as with Finish.
	"""
	from erpnext.subcontracting.doctype.subcontracting_order.subcontracting_order import (
		make_subcontracting_receipt,
	)

	from coach_works.services.production import _refuse_out_of_order, move_to_quality_check

	sco = frappe.get_doc("Subcontracting Order", subcontracting_order)
	# the people who see the work come back; the Job Cards' write permission is checked below
	if not may_handle_orders():
		frappe.throw_permission_error()
	_coach_jobs_only(sco)
	require_bom_backflush()
	if not can_receive(sco):
		frappe.throw(
			_("Subcontracting Order {0} is already received or closed").format(frappe.bold(sco.name)),
			title=_("Already received"),
		)

	cards = [
		frappe.get_doc("Job Card", name)
		for name in dict.fromkeys(item.job_card for item in sco.items if item.job_card)
	]
	for jc in cards:
		jc.check_permission("write")
		_refuse_out_of_order(jc)
	_subcontractor_bought_the_rest(sco)

	for jc in cards:
		if jc.docstatus == 0:
			jc.is_paused = 0
			jc.submit()

	receipt = _mapped(make_subcontracting_receipt, sco.name)
	for item in receipt.items:
		item.rejected_qty = 0
	receipt.coach_job = sco.get("coach_job")
	receipt.project = receipt.project or sco.project
	# made by the people who see the work come back; they need not see its costs
	receipt.flags.ignore_permissions = True
	receipt.insert()
	receipt.submit()

	for jc in cards:
		production_item = frappe.db.get_value("Work Order", jc.work_order, "production_item")
		if jc.get("coach_job") and jc.finished_good == production_item:
			move_to_quality_check(jc.coach_job, jc.work_order)
	return receipt.name


def not_sent_rows(sco) -> list[dict]:
	"""The order's materials not (fully) sent: the subcontractor buys the rest (`qty`)."""
	outputs = _outputs(sco)
	rows = []
	for row in sco.supplied_items:
		if row.rm_item_code in outputs:
			continue
		# total_supplied_qty is already net of returns (stock_entry.py:5697)
		sent = max(flt(row.total_supplied_qty) - flt(row.consumed_qty), 0)
		needed = max(flt(row.required_qty) - flt(row.consumed_qty), 0)
		if sent + 1e-9 < needed:
			rows.append(
				{
					"name": row.name,
					"item_code": row.rm_item_code,
					"item_name": frappe.get_cached_value("Item", row.rm_item_code, "item_name")
					or row.rm_item_code,
					"qty": needed - sent,
					"sent": sent,
					"uom": row.stock_uom,
					"reference_name": row.reference_name,
					"bom_detail_no": row.bom_detail_no,
				}
			)
	return rows


def _subcontractor_bought_the_rest(sco) -> None:
	"""What was not sent is bought by the subcontractor: the receipt must not take it from us.

	The receipt uses up the BOM quantities (subcontracting_receipt.py:862, filtered on
	`sourced_by_supplier`), so the operation's own job BOM row is set to what was sent: a line
	not sent at all becomes "sourced by supplier", a lowered one gets the sent quantity. The
	order's required quantity follows, and with it the store's reserved quantity and the Work
	Order's subcontracted quantity. Only the job's generated BOMs (items BW-...) are changed.
	"""
	rows = not_sent_rows(sco)
	if not rows:
		return
	items = {item.name: item for item in sco.items}
	for row in rows:
		item = items.get(row["reference_name"])
		if not item or item.include_exploded_items:
			frappe.throw(
				_("{0} was not sent, and this order cannot change. Send it first.").format(
					frappe.bold(row["item_name"])
				),
				title=_("Materials not sent"),
			)
		bom_item = frappe.db.get_value(
			"BOM Item", row["bom_detail_no"], ["parent", "conversion_factor"], as_dict=True
		)
		bom = bom_item and frappe.db.get_value("BOM", bom_item.parent, ["item", "quantity"], as_dict=True)
		if not bom or not (bom.item or "").startswith("BW-"):
			frappe.throw(
				_("{0} was not sent, and this order's BOM is not a job's own. Send it first.").format(
					frappe.bold(row["item_name"])
				),
				title=_("Materials not sent"),
			)
		fg_qty = flt(item.qty) - flt(item.received_qty)
		if row["sent"] <= 1e-9:
			frappe.db.set_value("BOM Item", row["bom_detail_no"], "sourced_by_supplier", 1)
		else:
			stock_qty = row["sent"] * (flt(bom.quantity) or 1) / fg_qty
			frappe.db.set_value(
				"BOM Item",
				row["bom_detail_no"],
				{"stock_qty": stock_qty, "qty": stock_qty / (flt(bom_item.conversion_factor) or 1)},
			)
		consumed = flt(frappe.db.get_value("Subcontracting Order Supplied Item", row["name"], "consumed_qty"))
		frappe.db.set_value(
			"Subcontracting Order Supplied Item", row["name"], "required_qty", consumed + row["sent"]
		)

	sco.reload()
	sco.update_reserved_qty_for_subcontracting()
	sco.update_subcontracted_qty_in_work_orders()
