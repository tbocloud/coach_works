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
from frappe.utils import flt, get_datetime

from coach_works.services.stage import set_stage
from coach_works.services.taxes import fill_and_total

READY_STAGE = "Ready"
DELIVERED_STAGE = "Delivered"
PASS = "PASS"
# a job's stages once its Quality Check has passed
PASSED_STAGES = (READY_STAGE, DELIVERED_STAGE)


def has_qc_pass(job: str) -> bool:
	"""The job's latest submitted Quality Inspection is a PASS made after the job last entered Quality Check.

	A submitted inspection cannot be cancelled while its Job Card links it, so the latest one is
	the result. Additional work started at Quality Check or Ready sends the job back to In Work;
	an older PASS then does not count. Only `overall_result` is read: a draft's `status` defaults
	to Accepted.
	"""
	values = frappe.db.get_value("Coach Job", job, ["stage", "qc_entered_on"], as_dict=True)
	if not values or values.stage not in PASSED_STAGES:
		return False
	# a check that guards delivery, not a user read: it must see every inspection of the job
	latest = frappe.get_all(
		"Quality Inspection",
		filters={"coach_job": job, "docstatus": 1},
		fields=["overall_result", "modified"],
		order_by="modified desc",
		limit=1,
	)
	if not latest or latest[0].overall_result != PASS:
		return False
	return not values.qc_entered_on or get_datetime(latest[0].modified) >= get_datetime(values.qc_entered_on)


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


def _live_order(job) -> str:
	if not job.sales_order or frappe.db.get_value("Sales Order", job.sales_order, "docstatus") != 1:
		frappe.throw(_("This job has no order."), title=_("No order"))
	return job.sales_order


@frappe.whitelist()
def deliver(job: str) -> str:
	"""Deliver everything left on the job's order, the builds from the finished goods store. Returns the Delivery Note."""
	frappe.has_permission("Delivery Note", "create", throw=True)
	job_doc = frappe.get_doc("Coach Job", job)
	job_doc.check_permission("read")

	# the job row is locked: a second click waits, then finds the job Delivered
	stage = frappe.db.get_value("Coach Job", job_doc.name, "stage", for_update=True)
	if stage != READY_STAGE:
		frappe.throw(
			_("The job can be delivered when it is Ready. It is at {0}.").format(frappe.bold(_(stage))),
			title=_("Not ready"),
		)
	refuse_without_qc_pass(job_doc.name)
	order = _live_order(job_doc)

	fg_warehouse = frappe.db.get_single_value("Coach Works Settings", "fg_warehouse")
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
	dn.insert()
	dn.submit()  # delivery_note_on_submit moves the job to Delivered
	return dn.name


def after_delivery(dn) -> None:
	"""When no build is left to deliver on the job's order, the job is Delivered on the note's date."""
	job = frappe.get_doc("Coach Job", dn.coach_job)
	if job.stage != READY_STAGE or _builds_left(job):
		return
	job.db_set("delivered_on", dn.posting_date, update_modified=False)
	set_stage(job, DELIVERED_STAGE)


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
	frappe.has_permission("Sales Invoice", "create", throw=True)
	job_doc = frappe.get_doc("Coach Job", job)
	job_doc.check_permission("read")
	frappe.db.get_value("Coach Job", job_doc.name, "name", for_update=True)

	draft = frappe.get_list(
		"Sales Invoice",
		filters={"coach_job": job_doc.name, "docstatus": 0, "is_return": 0},
		pluck="name",
		order_by="creation desc",
		limit=1,
	)
	if draft:
		return draft[0]
	order = _live_order(job_doc)

	si = make_sales_invoice(order)
	if not si.get("items"):
		frappe.throw(_("Everything on the order is already invoiced."), title=_("Nothing to invoice"))
	si.coach_job = job_doc.name
	si.allocate_advances_automatically = 1
	fill_and_total(si)  # the order's taxes are mapped; the default template only when it has none
	si.insert()  # validate allocates the advances (allocate_advances_automatically)
	return si.name
