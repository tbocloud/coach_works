"""Start Work: from the accepted estimate, the job's BOMs, Work Order and Job Cards.

The main BOM tracks semi-finished goods (ERPNext 16): every operation is a step with its own
output item, WIP warehouse and Job Card. Each step but the last makes `BW-<job>[-A<n>]-OP<idx>`
from a small submitted BOM (its materials plus the previous step's output); the last step makes
the job's finished good from materials listed on the main BOM itself.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

from coach_works.services import subcontract
from coach_works.services.estimate import first_operation_warning, require_subcontract_suppliers
from coach_works.services.items import ensure_job_item
from coach_works.services.projects import ensure_project
from coach_works.services.selling import _build_item as build_item
from coach_works.services.stage import advance_stage

IN_HOUSE = "In-house"
SUBCONTRACT = "Subcontract"
EXECUTIONS = (IN_HOUSE, SUBCONTRACT)
WARRANTY = "Warranty Service"
OPERATION_ITEM_SUFFIX = "-OP{0}"


# ---------------------------------------------------------------- plan


@frappe.whitelist()
def get_start_plan(job: str, estimate: str | None = None) -> list[dict]:
	"""One row per estimate operation, for the Start Work dialog to edit."""
	job_doc = frappe.get_doc("Coach Job", job)
	job_doc.check_permission("read")
	doc = _estimate_for(job_doc, estimate)
	show_rates = _can_read_costs()
	rows = [
		{
			"idx": op.idx,
			"operation": op.operation,
			"workstation": op.workstation,
			"wip_warehouse": _workstation_wip(op.workstation),
			"execution": op.execution or IN_HOUSE,
			"supplier": op.supplier,
			"subcontract_rate": flt(op.subcontract_rate) if show_rates else None,
		}
		for op in sorted(doc.operations, key=lambda row: row.idx)
	]
	# the dialog shows this above the table: Start would be refused
	rows[0]["warning"] = first_operation_warning(doc)
	return rows


@frappe.whitelist()
def get_stores() -> dict:
	"""The stores the dialog offers, and the default one."""
	frappe.has_permission("Coach Job", "read", throw=True)
	settings = frappe.get_single("Coach Works Settings")
	stores = [settings.default_store] if settings.default_store else []
	for row in settings.get("store_warehouses") or []:
		if row.warehouse and row.warehouse not in stores:
			stores.append(row.warehouse)
	return {"default": settings.default_store, "stores": stores}


def _can_read_costs() -> bool:
	return 1 in frappe.get_meta("Build Estimate").get_permlevel_access("read")


def _workstation_wip(workstation: str | None) -> str | None:
	return frappe.db.get_value("Workstation", workstation, "warehouse") if workstation else None


def _estimate_for(job, estimate: str | None = None):
	"""The estimate work starts from: the one asked for, else the latest Accepted Initial estimate.

	A warranty job has no quotation, so its latest estimate that is not Rejected is used.
	Callers have checked permission on the job, so the job's estimates are read with get_all.
	"""
	warranty = job.job_type == WARRANTY
	if estimate:
		name = estimate
	else:
		filters = {"coach_job": job.name, "estimate_type": "Initial", "status": "Accepted"}
		names = frappe.get_all(
			"Build Estimate", filters=filters, pluck="name", order_by="creation desc", limit=1
		)
		if not names and warranty:
			filters["status"] = ["!=", "Rejected"]
			names = frappe.get_all(
				"Build Estimate", filters=filters, pluck="name", order_by="creation desc", limit=1
			)
		if not names:
			frappe.throw(
				_("This job has no accepted estimate yet. Work starts from the accepted estimate."),
				title=_("No accepted estimate"),
			)
		name = names[0]

	doc = frappe.get_doc("Build Estimate", name)
	if doc.coach_job != job.name:
		frappe.throw(_("Estimate {0} is not for this job").format(frappe.bold(name)))
	if doc.status != "Accepted" and not (warranty and doc.status != "Rejected"):
		frappe.throw(
			_("Estimate {0} is {1}. Work starts from an accepted estimate.").format(
				frappe.bold(name), frappe.bold(_(doc.status))
			),
			title=_("Estimate not accepted"),
		)
	if not doc.operations:
		frappe.throw(
			_("Estimate {0} has no operations. Add the operations first.").format(frappe.bold(name)),
			title=_("No operations"),
		)
	return doc


# ---------------------------------------------------------------- start work


@frappe.whitelist()
def start_work(job: str, plan: str | list, store: str, estimate: str | None = None) -> str:
	"""Build the BOMs, the Work Order and its Job Cards from the estimate; return the Work Order.

	Runs in the request's one transaction: if any step fails, nothing is kept.
	"""
	job_doc = frappe.get_doc("Coach Job", job)
	job_doc.check_permission("write")
	# a plain refusal before anything is built: Start Work makes all of these
	for doctype in ("Work Order", "Job Card", "Stock Entry"):
		frappe.has_permission(doctype, "create", throw=True)
	# a second click waits here until the first one has finished, then sees its Work Order
	frappe.db.get_value("Coach Job", job_doc.name, "name", for_update=True)

	doc = _estimate_for(job_doc, estimate)
	if doc.fg_item:
		_refuse_open_work_order(doc.fg_item)

	steps = _apply_plan(doc, frappe.parse_json(plan) if isinstance(plan, str) else plan or [])
	require_subcontract_suppliers(doc)

	settings = frappe.get_single("Coach Works Settings")
	company = settings.company or frappe.defaults.get_user_default("Company")
	store = _check_warehouse(store or settings.default_store, company, _("the store"))
	fg_warehouse = _check_warehouse(settings.fg_warehouse, company, _("the finished goods store"))
	for step in steps:
		_check_warehouse(step.wip_warehouse, company, _("the work store of {0}").format(step.operation))

	fg = build_item(doc, job_doc)
	_refuse_open_work_order(fg)
	project = job_doc.project or ensure_project(job_doc.name)
	if not job_doc.project:
		job_doc.db_set("project", project, update_modified=False)

	_add_materials(doc, steps)
	_set_outputs(doc, job_doc, fg, steps)
	bom = _make_main_bom(fg, steps, company, project, store, fg_warehouse)
	work_order = _make_work_order(job_doc, fg, bom, company, project, store, fg_warehouse, steps)

	# the first in-house operation gets its materials now; one that only works on the previous
	# operation's output has nothing to take from the store
	first = next((s for s in steps if s.execution == IN_HOUSE), None)
	if first and first.materials:
		job_card = frappe.db.get_value(
			"Job Card", {"work_order": work_order, "operation_row_id": first.position, "docstatus": 0}
		)
		if job_card:
			issue_materials(job_card, store)

	subcontract.create_orders(
		job_doc.name,
		work_order,
		[step.plan_row() for step in steps if step.execution == SUBCONTRACT],
	)
	advance_stage(job_doc, "In Work")
	return work_order


def _refuse_open_work_order(fg: str) -> None:
	open_order = frappe.db.get_value(
		"Work Order",
		{"production_item": fg, "docstatus": ["<", 2], "status": ["not in", ["Closed", "Cancelled"]]},
		"name",
		# a locking read: a second request waits for the first one's Work Order and then sees it
		for_update=True,
	)
	if open_order:
		frappe.throw(
			_("Work has already started on {0}: {1}").format(frappe.bold(fg), frappe.bold(open_order)),
			title=_("Already started"),
		)


class Step(frappe._dict):
	"""One operation of the plan: where it is done, by whom, what it uses and what it makes."""

	def plan_row(self) -> dict:
		return {
			"idx": self.idx,
			"operation": self.operation,
			"workstation": self.workstation,
			"wip_warehouse": self.wip_warehouse,
			"execution": self.execution,
			"supplier": self.supplier,
			"subcontract_rate": self.subcontract_rate,
			"position": self.position,
		}


def _apply_plan(doc, plan: list) -> list[Step]:
	"""Put the dialog's choices on the estimate's operation rows (in memory only) and return the steps."""
	rows = {cint(row.get("idx")): row for row in plan if row}
	may_set_rate = _can_read_costs()
	steps = []
	for position, op in enumerate(sorted(doc.operations, key=lambda r: r.idx), start=1):
		row = rows.get(op.idx) or {}
		if "workstation" in row:
			op.workstation = row.get("workstation") or None
		if "execution" in row:
			op.execution = row.get("execution") or IN_HOUSE
		op.execution = op.execution or IN_HOUSE
		if op.execution not in EXECUTIONS:
			frappe.throw(_("Row {0}: choose In-house or Subcontract").format(op.idx))
		if "supplier" in row:
			op.supplier = row.get("supplier") or None
		if op.execution != SUBCONTRACT:
			op.supplier = None
		if may_set_rate and row.get("subcontract_rate") not in (None, ""):
			op.subcontract_rate = flt(row.get("subcontract_rate"))

		if not op.workstation:
			frappe.throw(
				_("Row {0}: choose where {1} will be done").format(op.idx, frappe.bold(op.operation)),
				title=_("Workstation missing"),
			)
		wip = row.get("wip_warehouse") or _workstation_wip(op.workstation)
		if not wip:
			frappe.throw(
				_("Row {0}: choose the work store for {1}").format(op.idx, frappe.bold(op.operation)),
				title=_("Work store missing"),
			)
		steps.append(
			Step(
				idx=op.idx,
				position=position,
				operation=op.operation,
				workstation=op.workstation,
				wip_warehouse=wip,
				execution=op.execution,
				supplier=op.supplier,
				subcontract_rate=flt(op.subcontract_rate),
				planned_hours=flt(op.planned_hours),
				materials=[],
			)
		)
	return steps


def _check_warehouse(warehouse: str | None, company: str, label: str) -> str:
	if not warehouse:
		frappe.throw(_("Choose {0}").format(label), title=_("Store missing"))
	values = frappe.db.get_value("Warehouse", warehouse, ["company", "is_group"], as_dict=True)
	if not values or values.is_group or values.company != company:
		frappe.throw(
			_("{0} cannot be used as {1}").format(frappe.bold(warehouse), label), title=_("Wrong store")
		)
	return warehouse


def _add_materials(doc, steps: list[Step]) -> None:
	"""Each step gets its estimate materials. A material with no operation goes to the first step."""
	by_operation = {step.operation: step for step in steps}
	for row in doc.get("materials") or []:
		if not row.item_code or flt(row.qty) <= 0:
			continue
		step = by_operation.get(row.operation) or steps[0]
		step.materials.append(
			{
				"item_code": row.item_code,
				"qty": flt(row.qty),
				"uom": row.uom or frappe.db.get_value("Item", row.item_code, "stock_uom"),
			}
		)


def _set_outputs(doc, job, fg: str, steps: list[Step]) -> None:
	"""Every step but the last makes its own item; the last one makes the finished good."""
	prefix = f"BW-{job.name}"
	if not fg.startswith(prefix):
		frappe.throw(_("The job's item {0} does not start with {1}").format(frappe.bold(fg), prefix))
	for step in steps[:-1]:
		code = f"{fg}{OPERATION_ITEM_SUFFIX.format(step.idx)}"
		step.finished_good = _ensure_operation_item(job, code[len(prefix) :], step.operation)
	steps[-1].finished_good = fg

	previous = None
	for step in steps:
		step.inputs = list(step.materials)
		if previous:
			step.inputs.append(
				{
					"item_code": previous.finished_good,
					"qty": 1,
					"uom": frappe.db.get_value("Item", previous.finished_good, "stock_uom"),
					"do_not_explode": 1,
				}
			)
		if not step.inputs:
			frappe.throw(
				first_operation_warning(doc)
				or _("The first job, {0}, has no materials.").format(step.operation),
				title=_("Materials missing"),
			)
		previous = step


def _ensure_operation_item(job, suffix: str, operation: str) -> str:
	return ensure_job_item(job.name, suffix, f"{operation} \u2013 {job.title or job.name}")


def _new_bom(item: str, company: str, project: str | None):
	bom = frappe.new_doc("BOM")
	bom.update(
		{
			"item": item,
			"company": company,
			"currency": frappe.get_cached_value("Company", company, "default_currency"),
			"quantity": 1,
			"rm_cost_as_per": "Valuation Rate",
			"project": project,
			"is_active": 1,
			"is_default": 1,
		}
	)
	# generated from the estimate: the user starting the work need not be allowed to make BOMs
	bom.flags.ignore_permissions = True
	return bom


def _make_main_bom(fg, steps, company, project, store, fg_warehouse) -> str:
	for step in steps[:-1]:
		sub_bom = _new_bom(step.finished_good, company, project)
		for row in step.inputs:
			sub_bom.append("items", dict(row))
		sub_bom.insert()
		sub_bom.submit()
		step.bom_no = sub_bom.name

	bom = _new_bom(fg, company, project)
	bom.with_operations = 1
	bom.track_semi_finished_goods = 1
	for i, step in enumerate(steps):
		last = i == len(steps) - 1
		bom.append(
			"operations",
			{
				"operation": step.operation,
				"workstation": step.workstation,
				# ERPNext needs a time above zero; a subcontracted step may have no hours planned
				"time_in_mins": max(flt(step.planned_hours) * 60, 1),
				"finished_good": step.finished_good,
				"finished_good_qty": 1,
				"bom_no": None if last else step.bom_no,
				"is_final_finished_good": 1 if last else 0,
				"wip_warehouse": step.wip_warehouse,
				"source_warehouse": store,
				"fg_warehouse": fg_warehouse if last else steps[i + 1].wip_warehouse,
				"is_subcontracted": 1 if step.execution == SUBCONTRACT else 0,
				"sequence_id": step.idx,
			},
		)
		# each step's materials, tagged with its row so its Job Card gets them
		for row in step.inputs:
			bom.append("items", {**row, "do_not_explode": 1, "operation_row_id": step.position})
	bom.insert()
	bom.submit()
	return bom.name


def _make_work_order(job, fg, bom, company, project, store, fg_warehouse, steps) -> str:
	wo = frappe.new_doc("Work Order")
	item = frappe.db.get_value("Item", fg, ["item_name", "stock_uom", "description"], as_dict=True)
	wo.update(
		{
			"production_item": fg,
			"item_name": item.item_name,
			"description": item.description,
			"stock_uom": item.stock_uom,
			"bom_no": bom,
			"company": company,
			"qty": 1,
			"use_multi_level_bom": 0,
			"track_semi_finished_goods": 1,
			"source_warehouse": store,
			# ERPNext needs one WIP on the Work Order; each Job Card gets its own (events.job_card_before_insert)
			"wip_warehouse": steps[0].wip_warehouse,
			"fg_warehouse": fg_warehouse,
			"project": project,
			"coach_job": job.name,
		}
	)
	sales_order, sales_order_item = _sales_order_line(job, fg)
	if sales_order_item:
		wo.sales_order = sales_order
		wo.sales_order_item = sales_order_item
	wo.get_items_and_operations_from_bom()
	wo.insert()
	wo.submit()
	return wo.name


def _sales_order_line(job, fg: str) -> tuple[str | None, str | None]:
	"""The job's order and its line for `fg`, if the job has a live order (a warranty job has none)."""
	if not job.sales_order or frappe.db.get_value("Sales Order", job.sales_order, "docstatus") != 1:
		return None, None
	line = frappe.db.get_value("Sales Order Item", {"parent": job.sales_order, "item_code": fg}, "name")
	return (job.sales_order, line) if line else (None, None)


# ---------------------------------------------------------------- materials


@frappe.whitelist()
def issue_materials(job_card: str, store: str | None = None, rows: str | list | None = None) -> str:
	"""Move a Job Card's materials from the store into its WIP and return the submitted Stock Entry.

	`rows` ([{item_code, qty}]) limits and sets the quantities. The previous operation's output is
	left out: it is made straight into this operation's WIP. Task 10 adds the shortage check.
	"""
	from erpnext.manufacturing.doctype.job_card.job_card import make_stock_entry

	jc = frappe.get_doc("Job Card", job_card)
	jc.check_permission("write")
	frappe.has_permission("Stock Entry", "create", throw=True)
	store = store or frappe.db.get_single_value("Coach Works Settings", "default_store")
	if not store:
		frappe.throw(_("Choose the store to take the materials from"), title=_("Store missing"))

	wanted = None
	if rows:
		rows = frappe.parse_json(rows) if isinstance(rows, str) else rows
		wanted = {row.get("item_code"): flt(row.get("qty")) for row in rows if row.get("item_code")}

	outputs = set(
		frappe.get_all(
			"Work Order Operation",
			filters={"parent": jc.work_order, "parenttype": "Work Order"},
			pluck="finished_good",
		)
	)
	entry = make_stock_entry(jc.name)
	items = []
	for row in entry.items:
		if row.item_code in outputs:
			continue
		if wanted is not None:
			if flt(wanted.get(row.item_code)) <= 0:
				continue
			row.qty = wanted[row.item_code]
		row.s_warehouse = store
		items.append(row)
	if not items:
		frappe.throw(
			_("There are no materials to issue for {0}").format(frappe.bold(jc.operation)),
			title=_("Nothing to issue"),
		)

	entry.set("items", items)
	for idx, row in enumerate(entry.items, start=1):
		row.idx = idx
	entry.coach_job = jc.get("coach_job")
	entry.project = jc.project
	entry.insert()
	entry.submit()
	return entry.name
