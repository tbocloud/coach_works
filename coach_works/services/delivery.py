"""Delivery and invoice: hand the finished build to the customer, then bill the job.

`deliver` makes and submits the Delivery Note of everything left on the job's order, taking the
builds (`BW-<job>` and `BW-<job>-A<n>`) from the finished goods store. A Delivery Note of a job,
however it is made, is refused until the job's Quality Check has passed (`has_qc_pass`, called
from `coach_works.events`). `make_invoice` makes a draft Sales Invoice from the order, with the
customer's advances allocated, for the office to check and submit.
"""

import re

import frappe
from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note, make_sales_invoice
from frappe import _
from frappe.utils import flt

from coach_works.services.company import get_company_settings
from coach_works.services.stage import PASSED_STAGES, set_stage
from coach_works.services.taxes import fill_and_total

READY_STAGE = "Ready"
DELIVERED_STAGE = "Delivered"
PASS = "PASS"
WARRANTY = "Warranty Service"


def has_qc_pass(job: str) -> bool:
	"""The job is Ready or Delivered, and the PASS that made it Ready still stands.

	A submitted PASS moves the job to Ready and is stored in `qc_passed_by`; `stage.set_stage`
	clears it when the job goes back to Quality Check or to work (additional work), so an older
	PASS never counts. Only `overall_result` is read: a draft's `status` defaults to Accepted.
	"""
	values = frappe.db.get_value("Coach Job", job, ["stage", "qc_passed_by"], as_dict=True)
	if not values or values.stage not in PASSED_STAGES or not values.qc_passed_by:
		return False
	# a check that guards delivery, not a user read
	qi = frappe.db.get_value(
		"Quality Inspection", values.qc_passed_by, ["docstatus", "overall_result", "coach_job"], as_dict=True
	)
	return bool(qi and qi.docstatus == 1 and qi.overall_result == PASS and qi.coach_job == job)


def refuse_jobs_without_qc_pass(doc, order_field: str) -> None:
	"""A stock document taking a job's build out (Delivery Note, or Sales Invoice with Update Stock):
	refused for every job of it, from `coach_job` or the items' orders, that has not passed QC."""
	jobs = {doc.coach_job} if doc.get("coach_job") else set()
	orders = {row.get(order_field) for row in doc.get("items") or [] if row.get(order_field)}
	for order in orders:
		job = frappe.db.get_value("Sales Order", order, "coach_job")
		if job:
			jobs.add(job)
	for job in sorted(jobs):
		refuse_without_qc_pass(job)


def refuse_without_qc_pass(job: str) -> None:
	if not has_qc_pass(job):
		title = frappe.db.get_value("Coach Job", job, "title") or job
		frappe.throw(
			_("Quality check has not passed for {0}.").format(frappe.bold(title)),
			title=_("Quality check not passed"),
		)


def is_build_item(job: str, item_code: str | None) -> bool:
	"""The job's finished build `BW-<job>` or an additional build `BW-<job>-A<n>`."""
	if not item_code:
		return False
	return bool(re.fullmatch(re.escape(f"BW-{job}") + r"(-A\d+)?", item_code))


def refuse_warranty(job, message: str) -> None:
	"""A warranty job is free: no delivery note and no bill. It is closed with warranty.close_warranty_job."""
	if job.job_type == WARRANTY:
		frappe.throw(message, title=_("Warranty job"))


def _live_order(job) -> str:
	if not job.sales_order or frappe.db.get_value("Sales Order", job.sales_order, "docstatus") != 1:
		frappe.throw(_("This job has no order."), title=_("No order"))
	return job.sales_order


@frappe.whitelist()
def deliver(job: str) -> str:
	"""Deliver everything left on the job's order, the builds from the finished goods store. Returns the Delivery Note."""
	# the job row is locked first: a second click waits, then finds the job Delivered
	stage = frappe.db.get_value("Coach Job", job, "stage", for_update=True)
	frappe.has_permission("Delivery Note", "create", throw=True)
	job_doc = frappe.get_doc("Coach Job", job)
	job_doc.check_permission("read")
	refuse_warranty(
		job_doc, _("This is a warranty job. It is closed with Deliver on the job, without a delivery note.")
	)
	if stage != READY_STAGE:
		frappe.throw(
			_("The job can be delivered when it is Ready. It is at {0}.").format(frappe.bold(_(stage))),
			title=_("Not ready"),
		)
	refuse_without_qc_pass(job_doc.name)
	order = _live_order(job_doc)

	fg_warehouse = get_company_settings(job_doc.company).fg_warehouse
	if not fg_warehouse:
		frappe.throw(
			_("Set the finished goods store in Coach Works Settings first."), title=_("Settings missing")
		)

	dn = make_delivery_note(order)
	if not dn.get("items"):
		frappe.throw(_("Everything on the order is already delivered."), title=_("Nothing to deliver"))
	dn.coach_job = job_doc.name
	for row in dn.items:
		if is_build_item(job_doc.name, row.item_code):
			row.warehouse = fg_warehouse
	_refuse_unbuilt(job_doc, dn, fg_warehouse)
	dn.insert()
	dn.submit()  # delivery_note_on_submit moves the job to Delivered
	return dn.name


def _refuse_unbuilt(job, dn, fg_warehouse: str) -> None:
	"""Every build on the note is in the finished goods store (its Work Order is finished)."""
	for row in dn.items:
		if not is_build_item(job.name, row.item_code):
			continue
		in_store = flt(
			frappe.db.get_value("Bin", {"item_code": row.item_code, "warehouse": fg_warehouse}, "actual_qty")
		)
		if in_store >= flt(row.stock_qty or row.qty):
			continue
		if row.item_code == job.fg_item:
			message = _("The build {0} is not finished yet.")
		else:
			message = _("Additional work {0} is not built yet.")
		frappe.throw(message.format(frappe.bold(row.item_name or row.item_code)), title=_("Not built"))


def after_delivery(dn) -> None:
	"""When no build is left to deliver on the job's order, the job is Delivered on the note's date."""
	job = frappe.get_doc("Coach Job", dn.coach_job)
	if job.stage != READY_STAGE or _builds_left(job):
		return
	job.db_set("delivered_on", dn.posting_date, update_modified=False)
	set_stage(job, DELIVERED_STAGE)


def refuse_delivery_cancel(dn) -> None:
	"""A delivery is cancelled only while its job is Delivered or still open (not cancelled or closed)."""
	job = frappe.db.get_value("Coach Job", dn.coach_job, ["stage", "status", "title"], as_dict=True)
	if not job or job.stage == DELIVERED_STAGE or (job.status or "Open") == "Open":
		return
	frappe.throw(
		_("Job {0} is {1}, so its delivery cannot be cancelled.").format(
			frappe.bold(job.title or dn.coach_job), frappe.bold(_(job.stage))
		),
		title=_("Job closed"),
	)


def after_delivery_cancel(dn) -> None:
	"""A cancelled delivery puts a Delivered job back to Ready."""
	job = frappe.get_doc("Coach Job", dn.coach_job)
	if job.stage != DELIVERED_STAGE or not _builds_left(job):
		return
	job.db_set("delivered_on", None, update_modified=False)
	set_stage(job, READY_STAGE)


def _builds_left(job) -> bool:
	if not job.sales_order:
		return False
	rows = frappe.get_all(
		"Sales Order Item",
		filters={"parent": job.sales_order, "parenttype": "Sales Order"},
		fields=["item_code", "qty", "delivered_qty"],
	)
	return any(
		is_build_item(job.name, row.item_code) and flt(row.delivered_qty) < flt(row.qty) for row in rows
	)


@frappe.whitelist()
def make_invoice(job: str) -> str:
	"""A draft Sales Invoice of what is left to bill on the job's order, with the advances allocated.

	The job's open draft is returned if it has one, so a second click opens the same draft.
	"""
	# the job row is locked first: a second click waits for the first one's draft
	frappe.db.get_value("Coach Job", job, "name", for_update=True)
	frappe.has_permission("Sales Invoice", "create", throw=True)
	job_doc = frappe.get_doc("Coach Job", job)
	job_doc.check_permission("read")
	refuse_warranty(job_doc, _("This is a warranty job. Warranty work is free, so there is no bill."))

	# a locking read sees the draft the first click committed (a plain read may not)
	draft = frappe.db.get_value(
		"Sales Invoice",
		{"coach_job": job_doc.name, "docstatus": 0, "is_return": 0},
		"name",
		order_by="creation desc",
		for_update=True,
	)
	if draft:
		frappe.get_doc("Sales Invoice", draft).check_permission("read")
		return draft
	order = _live_order(job_doc)

	si = make_sales_invoice(order)
	if not si.get("items"):
		frappe.throw(_("Everything on the order is already invoiced."), title=_("Nothing to invoice"))
	si.coach_job = job_doc.name
	si.allocate_advances_automatically = 1
	fill_and_total(si)  # the order's taxes are mapped; the default template only when it has none
	si.insert()  # validate allocates the advances (allocate_advances_automatically)
	return si.name
