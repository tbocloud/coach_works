"""Document event handlers for standard ERPNext DocTypes.

Hooked from `hooks.doc_events`. The heavier work lives in coach_works/services; these handlers
only pick out the job's documents and call it.
"""

import frappe
from frappe import _
from frappe.query_builder.functions import Sum
from frappe.utils import flt

from coach_works.services.access import _is_worker_only
from coach_works.services.projects import ensure_project
from coach_works.services.selling import refuse_other_company, reopen_estimates
from coach_works.services.stage import advance_stage


def sales_order_on_submit(doc, method=None):
	"""The first order of a job becomes the job's order, and the job gets its Project."""
	if not doc.get("coach_job"):
		return
	job = frappe.get_doc("Coach Job", doc.coach_job)
	refuse_other_company(doc.company, job, "order")
	project = ensure_project(job.name)
	doc.db_set("project", project, update_modified=False)

	values = {"project": project}
	live_order = job.sales_order and frappe.db.get_value("Sales Order", job.sales_order, "docstatus") == 1
	if not live_order or job.sales_order == doc.name:
		# an order for additional work does not replace the job's own order
		values["sales_order"] = doc.name
	job.db_set(values, update_modified=False)
	advance_stage(job, "Ordered")
	update_job_money(job.name)


def sales_order_on_cancel(doc, method=None):
	"""The job is open for a new order again, and its estimates can be accepted again.

	Without a live order nothing is due, so the job's balance goes to 0.
	"""
	if not doc.get("coach_job"):
		return
	if frappe.db.get_value("Coach Job", doc.coach_job, "sales_order") == doc.name:
		frappe.db.set_value("Coach Job", doc.coach_job, "sales_order", None, update_modified=False)
		reopen_estimates(doc)
	update_job_money(doc.coach_job)


def sales_invoice_before_validate(doc, method=None):
	"""Invoices made from the order keep its job (the field is not copied when duplicating)."""
	if doc.get("coach_job"):
		return
	for row in doc.get("items") or []:
		if row.get("sales_order"):
			job = frappe.db.get_value("Sales Order", row.sales_order, "coach_job")
			if job:
				doc.coach_job = job
				return


def sales_invoice_validate(doc, method=None):
	"""An invoice with Update Stock delivers too: not before the job's Quality Check has passed."""
	if not doc.get("update_stock") or doc.get("is_return"):
		return
	from coach_works.services.delivery import refuse_jobs_without_qc_pass

	refuse_jobs_without_qc_pass(doc, "sales_order")


def sales_invoice_on_submit(doc, method=None):
	"""The job's money counts the invoice's payments."""
	if not doc.get("coach_job") or doc.get("is_return"):
		# a credit note refers to the job's invoice; the job stays billed on the original
		return
	update_job_money(doc.coach_job)


sales_invoice_on_cancel = sales_invoice_on_submit


def delivery_note_before_validate(doc, method=None):
	"""A Delivery Note made from the order (not from the job's Deliver button) gets the order's job."""
	if doc.get("coach_job"):
		return
	for row in doc.get("items") or []:
		if row.get("against_sales_order"):
			job = frappe.db.get_value("Sales Order", row.against_sales_order, "coach_job")
			if job:
				doc.coach_job = job
				return


def delivery_note_validate(doc, method=None):
	"""Nothing of a job is delivered before its Quality Check has passed."""
	if doc.get("is_return"):
		return
	from coach_works.services.delivery import refuse_jobs_without_qc_pass

	refuse_jobs_without_qc_pass(doc, "against_sales_order")


def delivery_note_on_submit(doc, method=None):
	"""The job is Delivered once all its builds are delivered."""
	if not doc.get("coach_job") or doc.get("is_return"):
		return
	from coach_works.services.delivery import after_delivery

	after_delivery(doc)


def delivery_note_before_cancel(doc, method=None):
	"""A cancelled or closed job keeps its delivery."""
	if not doc.get("coach_job") or doc.get("is_return"):
		return
	from coach_works.services.delivery import refuse_delivery_cancel

	refuse_delivery_cancel(doc)


def delivery_note_on_cancel(doc, method=None):
	if not doc.get("coach_job") or doc.get("is_return"):
		return
	from coach_works.services.delivery import after_delivery_cancel

	after_delivery_cancel(doc)


def payment_entry_on_submit(doc, method=None):
	for job in _jobs_of_payment(doc):
		update_job_money(job)


payment_entry_on_cancel = payment_entry_on_submit


def _jobs_of_payment(doc) -> list[str]:
	jobs = {doc.get("coach_job")} if doc.get("coach_job") else set()
	for ref in doc.get("references") or []:
		if ref.reference_doctype in ("Sales Order", "Sales Invoice"):
			job = frappe.db.get_value(ref.reference_doctype, ref.reference_name, "coach_job")
			if job:
				jobs.add(job)
	if doc.docstatus == 1 and not doc.get("coach_job") and len(jobs) == 1:
		doc.db_set("coach_job", next(iter(jobs)), update_modified=False)
	return sorted(jobs)


def update_job_money(job: str) -> None:
	"""advance_received: submitted payments for the job. balance_due: order total less that.

	A payment counts by its allocations to the job's order and submitted invoices, plus the
	unallocated part of the job's own receipts (`coach_job` set). A cancelled invoice or order
	takes its allocation off the payment and leaves it unallocated, so the money still counts.
	Each amount is either allocated or unallocated, never both, so nothing counts twice.
	"""
	order = frappe.db.get_value("Coach Job", job, "sales_order")
	documents = [("Sales Order", order)] if order else []
	documents += [
		("Sales Invoice", name)
		for name in frappe.get_all("Sales Invoice", filters={"coach_job": job, "docstatus": 1}, pluck="name")
	]

	received = 0.0
	if documents:
		ref = frappe.qb.DocType("Payment Entry Reference")
		payment = frappe.qb.DocType("Payment Entry")
		condition = None
		for doctype, name in documents:
			part = (ref.reference_doctype == doctype) & (ref.reference_name == name)
			condition = part if condition is None else condition | part
		query = (
			frappe.qb.from_(ref)
			.join(payment)
			.on(payment.name == ref.parent)
			.select(Sum(ref.allocated_amount))
			.where((payment.docstatus == 1) & condition)
		)
		received = query.run()[0][0] or 0.0

	payment = frappe.qb.DocType("Payment Entry")
	unallocated = (
		frappe.qb.from_(payment)
		.select(Sum(payment.unallocated_amount))
		.where(
			(payment.docstatus == 1)
			& (payment.coach_job == job)
			& (payment.payment_type == "Receive")
			& (payment.party_type == "Customer")
		)
	).run()[0][0] or 0.0
	received = flt(received) + flt(unallocated)

	values = {"advance_received": received, "balance_due": 0}
	if order and frappe.db.get_value("Sales Order", order, "docstatus") == 1:
		total, rounded = frappe.db.get_value("Sales Order", order, ["grand_total", "rounded_total"])
		values["balance_due"] = (rounded or total or 0) - received
	frappe.db.set_value("Coach Job", job, values, update_modified=False)


def job_card_before_insert(doc, method=None):
	"""A Job Card of a job's Work Order carries the job, its supervisor and its own operation's WIP.

	ERPNext gives every Job Card the Work Order's WIP; with semi-finished goods tracked, each
	operation has its own WIP on its Work Order Operation row, so that one is used instead.
	"""
	if not doc.work_order:
		return
	order = frappe.db.get_value(
		"Work Order", doc.work_order, ["coach_job", "project", "track_semi_finished_goods"], as_dict=True
	)
	if not order or not order.coach_job:
		return
	doc.coach_job = order.coach_job
	doc.project = doc.project or order.project
	doc.coach_supervisor = frappe.db.get_value("Coach Job", order.coach_job, "supervisor")
	if not order.track_semi_finished_goods:
		return
	if doc.operation_id:
		wip = frappe.db.get_value("Work Order Operation", doc.operation_id, "wip_warehouse")
		if wip:
			doc.wip_warehouse = wip
	_skip_transfer_of_previous_output(doc)


def _skip_transfer_of_previous_output(doc):
	"""A card that only works on an earlier operation's output has nothing to move from the store.

	That output is made straight into this operation's WIP, so the card skips the transfer and its
	Manufacture entry takes the output from the WIP. Otherwise ERPNext refuses to submit the card
	("Raw Materials Not Moved"), as nothing can ever be transferred for it.
	"""
	outputs = set(
		frappe.get_all(
			"Work Order Operation",
			filters={
				"parent": doc.work_order,
				"parenttype": "Work Order",
				"name": ["!=", doc.operation_id or ""],
			},
			pluck="finished_good",
		)
	)
	outputs.discard(None)
	if all(row.item_code in outputs for row in doc.get("items") or []):
		doc.skip_material_transfer = 1
		doc.backflush_from_wip_warehouse = 1


def job_card_validate(doc, method=None):
	"""Every new time log records who logged it; only allowed people log for others; work done is a listed option.

	A worker-only user changes Job Cards only through the worker app, which sets `frappe.flags.cw_app`:
	the read and write rights the app needs would otherwise let them edit any log on a card at their place.
	"""
	session_user = frappe.session.user
	if _is_worker_only(session_user) and not frappe.flags.cw_app:
		frappe.throw(_("Use the worker app for this."), frappe.PermissionError)
	roles = set(frappe.get_roles(session_user))
	supervisor_only = "Coach Supervisor" in roles and "Coach Manager" not in roles
	options = _work_done_options(doc.get("operation"))

	for row in doc.get("time_logs") or []:
		is_new = not row.get("name") or bool(row.get("__islocal"))
		if is_new:
			row.logged_by = session_user
			if supervisor_only:
				_check_may_log(row.get("employee"), session_user)
		else:
			# logged_by cannot be forged, and moving a row to another worker needs the same permission
			stored = frappe.db.get_value(
				"Job Card Time Log", row.name, ["employee", "logged_by"], as_dict=True
			)
			if stored:
				row.logged_by = stored.logged_by
				if supervisor_only and row.get("employee") != stored.employee:
					_check_may_log(row.get("employee"), session_user)
		if (
			options
			and row.get("work_done")
			and (is_new or frappe.db.get_value("Job Card Time Log", row.name, "work_done") != row.work_done)
		):
			if row.work_done.strip() not in options:
				frappe.throw(_("Row #{0}: Work Done must be one of: {1}").format(row.idx, ", ".join(options)))


def job_card_on_submit(doc, method=None):
	"""A finished rework card: with no other one open, the job goes back to Quality Check."""
	if not (doc.get("is_corrective_job_card") and doc.get("coach_job")):
		return
	from coach_works.services.production import move_to_quality_check

	# ERPNext only completes cards that make an item; a rework card makes none
	doc.db_set("status", "Completed")
	move_to_quality_check(doc.coach_job, doc.work_order)


def _check_may_log(employee, session_user):
	"""A supervisor logs for a worker with a login only when the manager allowed it."""
	values = frappe.db.get_value("Employee", employee, ["user_id", "supervisor_may_log", "employee_name"])
	if not values:
		return  # no such employee: Link validation reports it
	worker_user, may_log, worker_name = values
	if worker_user and worker_user != session_user and not may_log:
		frappe.throw(
			_("{0} logs their own work. Ask the manager to allow supervisor logging for them.").format(
				worker_name or employee
			)
		)


def _work_done_options(operation) -> list[str]:
	if not operation:
		return []
	text = frappe.db.get_value("Operation", operation, "work_done_options") or ""
	return [line.strip() for line in text.splitlines() if line.strip()]


def job_card_onload(doc, method=None):
	"""What the Job Card buttons need: materials to issue, materials in the WIP, and the subcontract."""
	if not doc.get("coach_job") or doc.docstatus != 0:
		return
	from coach_works.services.production import issue_rows, wip_rows
	from coach_works.services.subcontract import card_info, may_handle_orders

	in_wip = [{k: v for k, v in row.items() if k != "job_card_items"} for row in wip_rows(doc)]
	info = {"issue_rows": issue_rows(doc), "wip_rows": in_wip}
	if doc.is_subcontracted and may_handle_orders():
		info["subcontract"] = card_info(doc)
	doc.set_onload("coach_works", info)


def workstation_before_insert(doc, method=None):
	"""A new place takes many workers at once (see install.sync_workstation_capacity)."""
	from coach_works.install import WORKSTATION_CAPACITY

	if (doc.get("production_capacity") or 0) <= 1:
		doc.production_capacity = WORKSTATION_CAPACITY


def stock_entry_before_validate(doc, method=None):
	"""A job's stock entries carry the job; its Manufacture entries use the right materials."""
	if not doc.get("job_card"):
		return
	if not doc.get("coach_job"):
		doc.coach_job = frappe.db.get_value("Job Card", doc.job_card, "coach_job")
	if doc.coach_job and doc.purpose == "Manufacture":
		from coach_works.services.production import complete_manufacture_rows

		complete_manufacture_rows(doc)


def stock_entry_on_submit(doc, method=None):
	"""The job's finished good is made (by Finish or ERPNext's own Job Card button): Quality Check."""
	if doc.purpose != "Manufacture" or not (doc.get("job_card") and doc.get("coach_job") and doc.work_order):
		return
	production_item = frappe.db.get_value("Work Order", doc.work_order, "production_item")
	if any(row.item_code == production_item and row.t_warehouse for row in doc.items):
		from coach_works.services.production import move_to_quality_check

		move_to_quality_check(doc.coach_job, doc.work_order)


def subcontracting_receipt_on_submit(doc, method=None):
	"""The subcontractor made the job's finished good (the last operation): Quality Check."""
	from coach_works.services.production import move_to_quality_check

	for job_card in dict.fromkeys(row.get("job_card") for row in doc.items if row.get("job_card")):
		card = frappe.db.get_value(
			"Job Card", job_card, ["coach_job", "work_order", "finished_good"], as_dict=True
		)
		if not (card and card.coach_job and card.work_order):
			continue
		if card.finished_good == frappe.db.get_value("Work Order", card.work_order, "production_item"):
			move_to_quality_check(card.coach_job, card.work_order)


def stock_entry_before_cancel(doc, method=None):
	from coach_works.services.warranty import before_write_off_cancel

	before_write_off_cancel(doc)


def stock_entry_on_cancel(doc, method=None):
	from coach_works.services.warranty import after_write_off_cancel

	after_write_off_cancel(doc)


def quality_inspection_before_validate(doc, method=None):
	"""A job's inspection is marked by hand, so ERPNext does not work out the statuses itself."""
	if doc.get("coach_job"):
		from coach_works.services.quality import set_manual

		set_manual(doc)


def quality_inspection_validate(doc, method=None):
	"""Overall result -> status, PASS only with every point OK, and NOT OK points tagged to their workers."""
	if not doc.get("coach_job"):
		return
	from coach_works.services.quality import check_result, tag_not_ok_points

	check_result(doc)
	tag_not_ok_points(doc)


def quality_inspection_on_submit(doc, method=None):
	"""PASS moves the job to Ready; FAIL keeps it in Quality Check with a note of the NOT OK points; REWORK
	REQUIRED also makes rework cards and takes it back to In Work."""
	if not doc.get("coach_job"):
		return
	from coach_works.services.quality import after_submit

	after_submit(doc)
