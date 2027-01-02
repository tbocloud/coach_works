"""Start Work: from the accepted estimate, the job's BOMs, Work Order and Job Cards.

The main BOM tracks semi-finished goods (ERPNext 16): every operation is a step with its own
output item, WIP warehouse and Job Card. Each step but the last makes `BW-<job>[-A<n>]-OP<idx>`
from a small submitted BOM (its materials plus the previous step's output); the last step makes
the job's finished good from materials listed on the main BOM itself.
"""

import erpnext
import frappe
from frappe import _
from frappe.query_builder.functions import Sum
from frappe.utils import cint, flt, get_datetime, now_datetime

from coach_works.services import subcontract
from coach_works.services.company import find_wip, get_company_settings, job_company, wip_for
from coach_works.services.estimate import first_operation_warning, require_subcontract_suppliers
from coach_works.services.items import ensure_job_item
from coach_works.services.projects import ensure_project
from coach_works.services.rework import has_open_rework
from coach_works.services.selling import _build_item as build_item
from coach_works.services.selling import refuse_closed_job
from coach_works.services.stage import advance_stage, set_stage

IN_HOUSE = "In-house"
SUBCONTRACT = "Subcontract"
EXECUTIONS = (IN_HOUSE, SUBCONTRACT)
WARRANTY = "Warranty Service"
OPERATION_ITEM_SUFFIX = "-OP{0}"
TRANSFERRED = "Material Transferred for Manufacture"
ADDITIONAL = "Additional"
# stages after the work: additional work started then takes the job back to In Work
AFTER_WORK = ("Quality Check", "Ready")
# a Work Order in these is not being worked on any more (Stopped is only paused: it can be restarted)
WORK_ORDER_DONE = ("Completed", "Closed", "Cancelled")
# a Work Order in these no longer blocks a new one for its item (as _refuse_open_work_order)
WORK_ORDER_GONE = ("Closed", "Cancelled")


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
			"wip_warehouse": find_wip(job_doc.company, op.workstation),
			"execution": op.execution or IN_HOUSE,
			"supplier": op.supplier,
			"subcontract_rate": flt(op.subcontract_rate) if show_rates else None,
		}
		for op in sorted(doc.operations, key=lambda row: row.idx)
	]
	# the dialog shows this above the table: Start would be refused
	rows[0]["warning"] = first_operation_warning(doc)
	for row in rows:
		if row["workstation"] and not row["wip_warehouse"]:
			row["note"] = _("Choose the work store for {0}.").format(row["operation"])
	return rows


@frappe.whitelist()
def get_wip(company: str, workstation: str | None = None) -> str | None:
	"""The work store a dialog fills in for `workstation` in `company`; None when there is none."""
	# a worker changing the place of a Job Card has no read on Coach Job; the answer is only a warehouse name
	if not (frappe.has_permission("Job Card", "read") or frappe.has_permission("Workstation", "read")):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	return find_wip(company, workstation)


@frappe.whitelist()
def get_stores(job: str | None = None) -> dict:
	"""The stores the dialog offers, and the default one: those of the job's company, else the Default Company."""
	frappe.has_permission("Coach Job", "read", throw=True)
	company = job_company(job) if job else frappe.db.get_single_value("Coach Works Settings", "company")
	if not company:
		return {"default": None, "stores": []}
	settings = get_company_settings(company)
	return {"default": settings.default_store, "stores": settings.stores}


def _can_read_costs() -> bool:
	return 1 in frappe.get_meta("Build Estimate").get_permlevel_access("read")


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
	if doc.estimate_type == ADDITIONAL:
		refuse_closed_job(job_doc)
		_refuse_before_main_work(job_doc)
	if doc.fg_item:
		_refuse_open_work_order(doc.fg_item)

	company = job_doc.company
	steps = _apply_plan(doc, frappe.parse_json(plan) if isinstance(plan, str) else plan or [], company)
	require_subcontract_suppliers(doc)
	if any(step.execution == SUBCONTRACT for step in steps):
		subcontract.require_bom_backflush()

	settings = get_company_settings(company)
	store = _check_warehouse(store or settings.default_store, company, _("the store"))
	fg_warehouse = _check_warehouse(settings.fg_warehouse, company, _("the finished goods store"))
	for step in steps:
		_check_warehouse(step.wip_warehouse, company, _("the work store of {0}").format(step.operation))
	require_operating_cost_account(company)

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
	if doc.estimate_type == ADDITIONAL and job_doc.stage in AFTER_WORK:
		# Quality Check must also cover the additional work, so the job goes back to In Work
		set_stage(job_doc, "In Work")
	else:
		advance_stage(job_doc, "In Work")
	return work_order


def _refuse_before_main_work(job) -> None:
	"""Additional work starts once the job's own build has started (its Start Work button is then gone)."""
	started = job.fg_item and frappe.db.exists(
		"Work Order", {"production_item": job.fg_item, "coach_job": job.name, "docstatus": 1}
	)
	if not started:
		frappe.throw(
			_("Start the job's own work first, then the additional work."), title=_("Work not started")
		)


@frappe.whitelist()
def additional_to_start(job: str) -> list[str]:
	"""The job's accepted Additional estimates whose work has not started, oldest first."""
	job_doc = frappe.get_doc("Coach Job", job)
	job_doc.check_permission("read")
	# permission was checked on the job: its estimates and Work Orders are read with get_all
	estimates = frappe.get_all(
		"Build Estimate",
		filters={"coach_job": job_doc.name, "estimate_type": ADDITIONAL, "status": "Accepted"},
		fields=["name", "fg_item"],
		order_by="creation asc",
	)
	return [
		row.name
		for row in estimates
		if not (
			row.fg_item
			and frappe.db.exists(
				"Work Order",
				{
					"production_item": row.fg_item,
					"docstatus": ["<", 2],
					"status": ["not in", list(WORK_ORDER_GONE)],
				},
			)
		)
	]


def move_to_quality_check(job: str, work_order: str) -> None:
	"""After a Work Order's last operation or a rework card: Quality Check, unless another Work Order or
	rework card of the job is still open.

	With additional work a job has more than one Work Order; QC checks the whole vehicle once.
	"""
	others = frappe.get_all(
		"Work Order",
		filters={
			"coach_job": job,
			"docstatus": 1,
			"name": ["!=", work_order],
			"status": ["not in", list(WORK_ORDER_DONE)],
		},
		fields=["name", "qty", "produced_qty"],
	)
	if any(flt(row.produced_qty) < flt(row.qty) for row in others):
		return
	if has_open_rework(job):
		return
	advance_stage(job, "Quality Check")


def _refuse_open_work_order(fg: str) -> None:
	open_order = frappe.db.get_value(
		"Work Order",
		{"production_item": fg, "docstatus": ["<", 2], "status": ["not in", list(WORK_ORDER_GONE)]},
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


def _apply_plan(doc, plan: list, company: str) -> list[Step]:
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
		# a picked store is checked against the company later; with none, the workstation must have one
		# for this company, or this refuses before anything is made
		wip = row.get("wip_warehouse") or wip_for(company, op.workstation)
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
		material = {
			"item_code": row.item_code,
			"qty": flt(row.qty),
			"uom": row.uom or frappe.db.get_value("Item", row.item_code, "stock_uom"),
		}
		# a material we do not send to the subcontractor is bought by them (in their rate): ERPNext
		# leaves it off the Subcontracting Order and does not take it from our stock
		if step.execution == SUBCONTRACT and row.get("send_to_subcontractor") in (0, "0"):
			material["sourced_by_supplier"] = 1
		step.materials.append(material)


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
			# Finish uses what was issued to the operation (less what came back), whatever the
			# Manufacturing Settings say. It also keeps the BOM check off the transfers, which
			# never carry the previous step's output (it is made straight into the next WIP).
			"backflush_based_on": TRANSFERRED,
		}
	)
	# generated from the estimate: the user starting the work need not be allowed to make BOMs
	bom.flags.ignore_permissions = True
	return bom


def _make_main_bom(fg, steps, company, project, store, fg_warehouse) -> str:
	for i, step in enumerate(steps):
		last = i == len(steps) - 1
		# the last step makes the finished good from the main BOM's own rows; when a subcontractor
		# does it, their order needs a BOM of the finished good with only that step's inputs
		if last and step.execution != SUBCONTRACT:
			continue
		sub_bom = _new_bom(step.finished_good, company, project)
		if last:
			# the main BOM (submitted next) stays the finished good's default
			sub_bom.is_default = 0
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
				"bom_no": step.get("bom_no"),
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
def get_issue_plan(job: str) -> list[dict]:
	"""The job's operations that still have materials to take from the store, with their WIP and rows.

	An operation that only works on the previous operation's output (or is subcontracted) is not
	listed: it has nothing to issue.
	"""
	frappe.get_doc("Coach Job", job).check_permission("read")
	cards = frappe.get_list(
		"Job Card",
		filters={"coach_job": job, "docstatus": 0, "skip_material_transfer": 0, "is_subcontracted": 0},
		fields=["name", "operation", "wip_warehouse", "workstation"],
		order_by="sequence_id asc",
	)
	plan = []
	for card in cards:
		rows = issue_rows(frappe.get_doc("Job Card", card.name))
		if rows:
			plan.append({"job_card": card.name, **card, "rows": rows})
	return plan


def issue_rows(jc) -> list[dict]:
	"""The card's own materials still to move into its WIP: [{item_code, item_name, qty, uom}]."""
	if jc.docstatus != 0 or jc.skip_material_transfer or jc.is_subcontracted:
		return []
	outputs = _outputs(jc.work_order)
	rows = {}
	for item in jc.get("items") or []:
		if item.item_code in outputs:
			continue
		pending = flt(item.required_qty) - flt(item.transferred_qty)
		if pending <= 0:
			continue
		row = rows.setdefault(
			item.item_code,
			{"item_code": item.item_code, "item_name": item.item_name, "qty": 0.0, "uom": item.stock_uom},
		)
		row["qty"] += pending
	return list(rows.values())


def wip_rows(jc) -> list[dict]:
	"""The card's own materials that are in its WIP now (issued, less returned and used)."""
	outputs = _outputs(jc.work_order)
	rows = {}
	for item in jc.get("items") or []:
		if item.item_code in outputs:
			continue
		in_wip = flt(item.transferred_qty) - flt(item.consumed_qty)
		if in_wip <= 0:
			continue
		row = rows.setdefault(
			item.item_code,
			{
				"item_code": item.item_code,
				"item_name": item.item_name,
				"qty": 0.0,
				"uom": item.stock_uom,
				"job_card_items": [],
			},
		)
		row["qty"] += in_wip
		row["job_card_items"].append((item.name, in_wip))
	return list(rows.values())


def _outputs(work_order: str, exclude_operation: str | None = None) -> set[str]:
	"""Items made by the Work Order's operations (each one is made straight into the next WIP)."""
	filters = {"parent": work_order, "parenttype": "Work Order"}
	if exclude_operation:
		filters["name"] = ["!=", exclude_operation]
	outputs = set(frappe.get_all("Work Order Operation", filters=filters, pluck="finished_good"))
	outputs.discard(None)
	return outputs


@frappe.whitelist()
def issue_materials(job_card: str, store: str | None = None, rows: str | list | None = None) -> str:
	"""Move a Job Card's materials from the store into its WIP and return the submitted Stock Entry.

	`rows` ([{item_code, qty}]) limits the lines and may lower their quantities. The previous
	operation's output is left out: it is made straight into this operation's WIP. When the store
	is short of anything, nothing is posted and one message lists every short item.
	"""
	jc = frappe.get_doc("Job Card", job_card)
	jc.check_permission("write")
	frappe.has_permission("Stock Entry", "create", throw=True)
	_refuse_finished(jc)
	store = _check_warehouse(
		store or get_company_settings(jc.company).default_store,
		jc.company,
		_("the store"),
	)

	wanted = None
	if rows not in (None, ""):
		# an empty list means nothing was picked, not everything
		rows = (frappe.parse_json(rows) if isinstance(rows, str) else rows) or []
		wanted = {}
		for row in rows:
			if row.get("item_code"):
				wanted[row["item_code"]] = wanted.get(row["item_code"], 0.0) + flt(row.get("qty"))

	if wanted is not None:
		materials = {item.item_code for item in jc.items}
		unknown = [code for code in wanted if code not in materials]
		if unknown:
			frappe.throw(
				_("{0} is not a material of {1}").format(frappe.bold(unknown[0]), frappe.bold(jc.operation)),
				title=_("Wrong material"),
			)
		if not any(qty > 0 for qty in wanted.values()):
			frappe.throw(_("Enter how much to issue."), title=_("Nothing to issue"))

	outputs = _outputs(jc.work_order)
	# with excess transfers allowed, ERPNext offers rows that are already issued: never issue twice
	pending = {item.name: flt(item.required_qty) - flt(item.transferred_qty) for item in jc.items}
	entry = _transfer_entry(jc, outputs, store)
	items = []
	for row in entry.items:
		if flt(pending.get(row.job_card_item)) <= 0:
			continue
		row.qty = min(flt(row.qty), flt(pending[row.job_card_item]))
		if wanted is not None:
			qty = flt(wanted.get(row.item_code))
			if qty <= 0:
				continue
			if qty > flt(row.qty) + 1e-9:
				frappe.throw(
					_("{0}: only {1} is still needed for {2}").format(
						frappe.bold(row.item_name or row.item_code), _qty(row.qty), frappe.bold(jc.operation)
					),
					title=_("Too much"),
				)
			row.qty = qty
			# the same item twice on the card: the first row takes all of it
			wanted[row.item_code] = 0
		row.s_warehouse = store
		items.append(row)
	if not items:
		frappe.throw(
			_("There are no materials to issue for {0}").format(frappe.bold(jc.operation)),
			title=_("Nothing to issue"),
		)

	_refuse_shortage(items, store)

	entry.set("items", items)
	for idx, row in enumerate(entry.items, start=1):
		row.idx = idx
	entry.coach_job = jc.get("coach_job")
	entry.project = jc.project
	entry.insert()
	entry.submit()
	return entry.name


def _transfer_entry(jc, outputs: set[str], store: str):
	"""The card's Material Transfer for Manufacture, as ERPNext's `job_card.make_stock_entry` maps
	it, without the earlier operations' outputs and taking everything from `store`.

	ERPNext prices every row while it maps the card. An earlier output is made straight into this
	operation's WIP and is never in the store, so with perpetual inventory its row would stop the
	mapping ("Valuation Rate ... is required"): it is left out before the rows are priced.
	"""
	from frappe.model.mapper import get_mapped_doc

	def update_item(source, target, source_parent):
		target.s_warehouse = store
		target.t_warehouse = source_parent.wip_warehouse
		target.conversion_factor = target.conversion_factor or 1
		pending = flt(source.required_qty) - flt(source.transferred_qty)
		target.qty = pending if pending > 0 else flt(source.required_qty)

	def set_missing_values(source, target):
		if not source.wip_warehouse:
			frappe.throw(_("Please set the WIP Warehouse in the Job Card"))
		target.purpose = "Material Transfer for Manufacture"
		target.from_bom = 1
		if source.semi_fg_bom:
			target.bom_no = source.semi_fg_bom
		pending_fg_qty = flt(source.get("for_quantity")) - flt(source.get("transferred_qty"))
		target.fg_completed_qty = pending_fg_qty if pending_fg_qty > 0 else 0
		target.set_missing_values()
		target.set_stock_entry_type()
		allows_alternate = frappe.db.get_value("Work Order", target.work_order, "allow_alternative_item")
		for item in target.items:
			item.allow_alternative_item = cint(
				allows_alternate and frappe.get_cached_value("Item", item.item_code, "allow_alternative_item")
			)

	return get_mapped_doc(
		"Job Card",
		jc.name,
		{
			"Job Card": {
				"doctype": "Stock Entry",
				"field_map": {"name": "job_card", "for_quantity": "fg_completed_qty"},
			},
			"Job Card Item": {
				"doctype": "Stock Entry Detail",
				"field_map": {
					"source_warehouse": "s_warehouse",
					"required_qty": "qty",
					"name": "job_card_item",
				},
				"postprocess": update_item,
				"condition": lambda row: (
					row.item_code not in outputs and flt(row.required_qty) > flt(row.transferred_qty)
				),
			},
		},
		None,
		set_missing_values,
	)


def _refuse_shortage(items, store: str) -> None:
	"""One message naming every item the store has too little of. Nothing has been posted yet."""
	from erpnext.stock.utils import get_stock_balance

	need, names = {}, {}
	for row in items:
		# row.transfer_qty is stale when `rows` lowered the qty
		qty = flt(row.qty) * (flt(row.conversion_factor) or 1)
		need[row.item_code] = need.get(row.item_code, 0.0) + qty
		names[row.item_code] = row.item_name
	short = []
	for item_code, qty in need.items():
		have = flt(get_stock_balance(item_code, store))
		if have + 1e-9 < qty:
			name = names[item_code] or frappe.db.get_value("Item", item_code, "item_name") or item_code
			short.append(_("{0}: need {1}, have {2}").format(name, _qty(qty), _qty(have)))
	if short:
		frappe.throw(
			_("{0} does not have enough of these:").format(frappe.bold(store)) + "<br>" + "<br>".join(short),
			title=_("Not enough stock"),
		)


def _qty(qty) -> str:
	return f"{flt(qty, 3):g}"


@frappe.whitelist()
def return_materials(job_card: str, rows: str | list) -> str:
	"""Move unused materials from the Job Card's WIP back to the store they came from."""
	jc = frappe.get_doc("Job Card", job_card)
	jc.check_permission("write")
	frappe.has_permission("Stock Entry", "create", throw=True)
	_refuse_finished(jc)

	rows = frappe.parse_json(rows) if isinstance(rows, str) else rows or []
	wanted = {}
	for row in rows:
		if row.get("item_code") and flt(row.get("qty")) > 0:
			wanted[row["item_code"]] = wanted.get(row["item_code"], 0.0) + flt(row.get("qty"))
	if not wanted:
		frappe.throw(_("Enter how much to return"), title=_("Nothing to return"))

	in_wip = {row["item_code"]: row for row in wip_rows(jc)}
	entry = frappe.new_doc("Stock Entry")
	entry.update(
		{
			"purpose": "Material Transfer",
			"company": jc.company,
			"job_card": jc.name,
			"work_order": jc.work_order,
			"coach_job": jc.get("coach_job"),
			"project": jc.project,
			"remarks": _("Returned from {0}").format(jc.operation),
		}
	)
	entry.set_stock_entry_type()
	for item_code, qty in wanted.items():
		have = in_wip.get(item_code)
		if not have or qty > flt(have["qty"]) + 1e-9:
			name = (have or {}).get("item_name") or frappe.db.get_value("Item", item_code, "item_name")
			frappe.throw(
				_("{0}: only {1} is in {2}").format(
					frappe.bold(name or item_code),
					_qty(have["qty"] if have else 0),
					frappe.bold(jc.wip_warehouse),
				),
				title=_("Too much"),
			)
		for job_card_item, available in have["job_card_items"]:
			take = min(qty, available)
			if take <= 0:
				continue
			entry.append(
				"items",
				{
					"item_code": item_code,
					"qty": take,
					"uom": have["uom"],
					"stock_uom": have["uom"],
					"conversion_factor": 1,
					"s_warehouse": jc.wip_warehouse,
					"t_warehouse": _store_it_came_from(job_card_item, jc.company),
					"job_card_item": job_card_item,
				},
			)
			qty -= take
	entry.insert()
	entry.submit()
	return entry.name


def _store_it_came_from(job_card_item: str, company: str) -> str:
	"""The store of the latest issue of this card row, else the default store."""
	entry, row = frappe.qb.DocType("Stock Entry"), frappe.qb.DocType("Stock Entry Detail")
	found = (
		frappe.qb.from_(row)
		.join(entry)
		.on(entry.name == row.parent)
		.select(row.s_warehouse)
		.where(
			(row.job_card_item == job_card_item)
			& (entry.docstatus == 1)
			& (entry.purpose == "Material Transfer for Manufacture")
		)
		.orderby(entry.posting_date, order=frappe.qb.desc)
		.orderby(entry.creation, order=frappe.qb.desc)
		.limit(1)
	).run()
	return (found and found[0][0]) or get_company_settings(company).default_store


def _moved_qty(job_card: str, purpose: str) -> dict:
	"""{job_card_item: qty} of the card's submitted entries of `purpose`."""
	entry, row = frappe.qb.DocType("Stock Entry"), frappe.qb.DocType("Stock Entry Detail")
	return frappe._dict(
		(
			frappe.qb.from_(row)
			.join(entry)
			.on(entry.name == row.parent)
			.select(row.job_card_item, Sum(row.qty))
			.where(
				(entry.job_card == job_card)
				& (entry.docstatus == 1)
				& (entry.purpose == purpose)
				& row.job_card_item.isnotnull()
				# a return is a plain transfer that Coach Works made for the job
				& ((entry.purpose != "Material Transfer") | entry.coach_job.isnotnull())
			)
			.groupby(row.job_card_item)
		).run()
	)


def _returned_qty(job_card: str) -> dict:
	return _moved_qty(job_card, "Material Transfer")


def net_transferred_qty(job_card: str) -> dict:
	"""{job_card_item: issued less returned} of a card (see overrides.CoachJobCard)."""
	issued = _moved_qty(job_card, "Material Transfer for Manufacture")
	returned = _returned_qty(job_card)
	return {name: flt(qty) - flt(returned.get(name)) for name, qty in issued.items()}


def returned_by_operation(work_order: str) -> dict:
	"""{(item_code, store, operation_row_id, operation): qty} returned from the Work Order's cards."""
	entry, row = frappe.qb.DocType("Stock Entry"), frappe.qb.DocType("Stock Entry Detail")
	card = frappe.qb.DocType("Job Card")
	data = (
		frappe.qb.from_(row)
		.join(entry)
		.on(entry.name == row.parent)
		.join(card)
		.on(card.name == entry.job_card)
		.select(
			row.item_code,
			row.original_item,
			row.t_warehouse,
			card.operation_row_id,
			card.operation,
			Sum(row.transfer_qty).as_("qty"),
		)
		.where(
			(entry.work_order == work_order)
			& (entry.docstatus == 1)
			& (entry.purpose == "Material Transfer")
			& entry.coach_job.isnotnull()
			& row.job_card_item.isnotnull()
		)
		.groupby(row.item_code, row.original_item, row.t_warehouse, card.operation_row_id, card.operation)
	).run(as_dict=True)
	returned = {}
	for d in data:
		key = (d.original_item or d.item_code, d.t_warehouse, d.operation_row_id, d.operation)
		returned[key] = returned.get(key, 0.0) + flt(d.qty)
	return returned


def complete_manufacture_rows(entry) -> None:
	"""Make a job's Manufacture entry use up the previous step's output and only what is in the WIP.

	Called before the entry is validated. ERPNext builds the rows from the Job Card; two cases need
	help, both because the previous output is made straight into this WIP and never transferred:
	- when consumption follows the transferred qty, that output gets qty 0 and is left out, so it
	  is added here (BOM qty, from the card's WIP);
	- a material is never used beyond what is in the WIP (issued, less returned and used).
	"""
	card = frappe.db.get_value(
		"Job Card",
		entry.job_card,
		["name", "work_order", "wip_warehouse", "for_quantity", "operation_id", "skip_material_transfer"],
		as_dict=True,
	)
	if not card or not card.work_order:
		return
	order = frappe.db.get_value(
		"Work Order", card.work_order, ["coach_job", "track_semi_finished_goods"], as_dict=True
	)
	if not order or not order.coach_job or not order.track_semi_finished_goods:
		return

	outputs = _outputs(card.work_order, exclude_operation=card.operation_id)
	share = min(flt(entry.fg_completed_qty) / flt(card.for_quantity), 1) if flt(card.for_quantity) else 1
	items = frappe.get_all(
		"Job Card Item",
		filters={"parent": card.name, "parenttype": "Job Card"},
		fields=[
			"name",
			"item_code",
			"item_name",
			"description",
			"required_qty",
			"transferred_qty",
			"consumed_qty",
			"stock_uom",
		],
		order_by="idx asc",
	)
	used = {}
	for row in entry.items:
		if row.s_warehouse and not row.is_finished_item:
			used.setdefault(row.item_code, []).append(row)

	to_add, in_wip = {}, {}
	for item in items:
		if item.item_code in outputs:
			qty = flt(item.required_qty) * share - flt(item.consumed_qty)
			if item.item_code not in used and qty > 0:
				to_add[item.item_code] = _consumption_row(item, qty, card.wip_warehouse, entry.company)
		elif not card.skip_material_transfer:
			in_wip[item.item_code] = in_wip.get(item.item_code, 0.0) + max(
				flt(item.transferred_qty) - flt(item.consumed_qty), 0
			)

	for item_code, available in in_wip.items():
		for row in used.get(item_code, []):
			row.qty = max(min(flt(row.qty), available), 0)
			available -= flt(row.qty)
	entry.set(
		"items",
		[row for row in entry.items if row.is_finished_item or not row.s_warehouse or flt(row.qty) > 0],
	)
	if to_add:
		entry.add_to_stock_entry_detail(to_add)
	for idx, row in enumerate(entry.items, start=1):
		row.idx = idx


def _consumption_row(item, qty: float, warehouse: str, company: str) -> frappe._dict:
	return frappe._dict(
		{
			"item_code": item.item_code,
			"item_name": item.item_name,
			"description": item.description,
			"qty": qty,
			"stock_uom": item.stock_uom,
			"uom": item.stock_uom,
			"conversion_factor": 1,
			"from_warehouse": warehouse,
			"to_warehouse": "",
			"job_card_item": item.name,
			"expense_account": frappe.get_cached_value("Company", company, "stock_adjustment_account"),
		}
	)


# ---------------------------------------------------------------- place and finish


@frappe.whitelist()
def change_wip(job_card: str, workstation: str | None, wip_warehouse: str) -> None:
	"""Move an operation to another place (workstation and WIP) before its materials are issued.

	The previous operation makes its output straight into this WIP, so its output follows the
	change; once that output is made, the WIP can no longer change.
	"""
	jc = frappe.get_doc("Job Card", job_card)
	jc.check_permission("write")
	_refuse_finished(jc)
	if jc.is_subcontracted and subcontract.orders_of_card(jc.name):
		# the order names this store as the subcontractor's, and materials may already be sent there
		frappe.throw(
			_("{0} is given to a subcontractor, so its place cannot change.").format(
				frappe.bold(jc.operation)
			),
			title=_("Subcontracted"),
		)
	if flt(jc.transferred_qty) > 0:
		frappe.throw(
			_("Materials are already in {0}. Return them first.").format(frappe.bold(jc.wip_warehouse)),
			title=_("Materials issued"),
		)
	workstation = workstation or jc.workstation
	if workstation != jc.workstation and not frappe.db.exists("Workstation", workstation):
		frappe.throw(_("Workstation {0} not found").format(frappe.bold(workstation)))
	wip_warehouse = _check_warehouse(
		wip_warehouse, jc.company, _("the work store of {0}").format(jc.operation)
	)

	# a rework card moves alone: it takes no output, and the Work Order's operation is already done
	if wip_warehouse != jc.wip_warehouse and not jc.is_corrective_job_card:
		previous = _previous_operation(jc)
		if previous:
			cards = frappe.get_all(
				"Job Card",
				filters={"operation_id": previous.name, "docstatus": ["<", 2]},
				fields=["name", "manufactured_qty"],
			)
			if any(flt(card.manufactured_qty) > 0 for card in cards):
				frappe.throw(
					_("The previous job's output is already in {0}.").format(frappe.bold(jc.wip_warehouse)),
					title=_("Cannot move"),
				)
			for card in cards:
				frappe.db.set_value("Job Card", card.name, "target_warehouse", wip_warehouse)
			frappe.db.set_value("Work Order Operation", previous.name, "fg_warehouse", wip_warehouse)
			# a subcontractor doing the previous operation delivers here
			subcontract.move_delivery([card.name for card in cards], wip_warehouse)
		else:
			# the Work Order's own WIP is the first operation's one (see start_work); set directly,
			# as the submitted Work Order cannot be saved
			frappe.db.set_value("Work Order", jc.work_order, "wip_warehouse", wip_warehouse)

	# set directly: saving a later card before the earlier one is finished is refused by ERPNext
	values = {"workstation": workstation, "wip_warehouse": wip_warehouse}
	if workstation != jc.workstation:
		values["hour_rate"] = flt(frappe.get_cached_value("Workstation", workstation, "hour_rate"))
	jc.db_set(values)
	if jc.operation_id and not jc.is_corrective_job_card:
		frappe.db.set_value("Work Order Operation", jc.operation_id, values)


def _previous_operation(jc):
	"""The Work Order operation just before this card's one, by sequence."""
	operations = frappe.get_all(
		"Work Order Operation",
		filters={"parent": jc.work_order, "parenttype": "Work Order"},
		fields=["name", "operation", "sequence_id", "idx"],
		order_by="idx asc",
	)
	operations.sort(key=lambda row: (cint(row.sequence_id), row.idx))
	names = [row.name for row in operations]
	if jc.operation_id not in names:
		return None
	position = names.index(jc.operation_id)
	return operations[position - 1] if position else None


@frappe.whitelist()
def finish_operation(job_card: str) -> str | None:
	"""Close the operation: submit its Job Card and make its output. Returns the Manufacture entry;
	a rework card makes none.

	After the last operation, or the last rework card, the job moves to Quality Check.
	"""
	jc = frappe.get_doc("Job Card", job_card)
	jc.check_permission("write")
	return finish_card(jc)


def finish_card(jc) -> str | None:
	"""`finish_operation` for a card the caller has checked the user may finish."""
	_refuse_finished(jc)
	if jc.is_subcontracted:
		frappe.throw(
			_("{0} is done by a subcontractor. It finishes when their work is received.").format(
				frappe.bold(jc.operation)
			),
			title=_("Subcontracted"),
		)
	_refuse_out_of_order(jc)
	if not jc.time_logs:
		frappe.throw(
			_("No time is recorded on {0} yet. Start the job first.").format(frappe.bold(jc.operation)),
			title=_("Not started"),
		)
	if not jc.skip_material_transfer and not flt(jc.transferred_qty) and issue_rows(jc):
		frappe.throw(
			_("Issue the materials for {0} first.").format(frappe.bold(jc.operation)),
			title=_("Materials not issued"),
		)

	if not jc.is_corrective_job_card:
		require_operating_cost_account(jc.company)

	now = now_datetime()
	for row in jc.time_logs:
		if row.from_time and not row.to_time:
			row.to_time = max(now, get_datetime(row.from_time))
	accounted = (
		sum(flt(row.completed_qty) for row in jc.time_logs) + flt(jc.process_loss_qty) + flt(jc.pending_qty)
	)
	short = flt(jc.for_quantity) - accounted
	if short > 0:
		jc.time_logs[-1].completed_qty = flt(jc.time_logs[-1].completed_qty) + short
	jc.is_paused = 0
	jc.submit()
	if jc.is_corrective_job_card:
		# job_card_on_submit (events.py) moves the job
		return None

	entry = jc.make_stock_entry_for_semi_fg_item(auto_submit=True)

	production_item = frappe.db.get_value("Work Order", jc.work_order, "production_item")
	if jc.get("coach_job") and jc.finished_good == production_item:
		move_to_quality_check(jc.coach_job, jc.work_order)
	return entry["name"]


def require_operating_cost_account(company: str) -> None:
	"""With perpetual inventory each finished operation books its operating cost to an account.

	ERPNext takes the company's Default Operating Cost Account for it; when that is blank the
	Manufacture entry fails with "Account is required".
	"""
	if not erpnext.is_perpetual_inventory_enabled(company):
		return
	if frappe.get_cached_value("Company", company, "default_operating_cost_account"):
		return
	frappe.throw(
		_(
			"Set the Default Operating Cost Account on company {0} first. The cost of each finished operation is booked to it."
		).format(frappe.bold(company)),
		title=_("Account missing"),
	)


def _refuse_finished(jc) -> None:
	if jc.docstatus != 0:
		frappe.throw(_("{0} is already finished").format(frappe.bold(jc.operation)), title=_("Finished"))


def _refuse_out_of_order(jc) -> None:
	"""ERPNext refuses a later operation before the earlier ones have made their output."""
	if not jc.sequence_id:
		return
	earlier = frappe.get_all(
		"Work Order Operation",
		filters={"parent": jc.work_order, "parenttype": "Work Order", "sequence_id": ["<", jc.sequence_id]},
		fields=["name", "operation"],
		order_by="idx asc",
	)
	for operation in earlier:
		made = sum(
			flt(qty)
			for qty in frappe.get_all(
				"Job Card",
				filters={"operation_id": operation.name, "docstatus": 1, "is_corrective_job_card": 0},
				pluck="manufactured_qty",
			)
		)
		if made <= 0:
			frappe.throw(
				_("Finish {0} first.").format(frappe.bold(operation.operation)), title=_("Not in order")
			)
