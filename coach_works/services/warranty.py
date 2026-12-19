"""Warranty Service: free work on a delivered vehicle, written off to the original job's Project.

A warranty job runs like any job (estimate, Work Order, Job Cards, Quality Check) on the original
job's Project (`projects.ensure_project` follows `original_job`). It has no quotation, order,
delivery note or invoice. Once it has passed Quality Check, `close_warranty_job` takes the
finished build out of the finished goods store with a Material Issue booked to the Warranty
Expense account on that Project, marks the job Delivered and disables the job's items.
"""

import re

import frappe
from frappe import _
from frappe.utils import flt, today

from coach_works.services.delivery import (
	DELIVERED_STAGE,
	READY_STAGE,
	WARRANTY,
	is_build_item,
	refuse_without_qc_pass,
)
from coach_works.services.projects import ensure_project
from coach_works.services.stage import set_stage


@frappe.whitelist()
def close_warranty_job(job: str) -> str:
	"""Write off the warranty job's finished build and mark the job Delivered. Returns the Stock Entry."""
	# the job row is locked first: a second click waits, then finds the job Delivered
	stage = frappe.db.get_value("Coach Job", job, "stage", for_update=True)
	frappe.has_permission("Stock Entry", "create", throw=True)
	job_doc = frappe.get_doc("Coach Job", job)
	job_doc.check_permission("write")
	if job_doc.job_type != WARRANTY:
		frappe.throw(_("This is not a warranty job."), title=_("Not a warranty job"))
	if stage != READY_STAGE:
		frappe.throw(
			_("The warranty job can be closed when it is Ready. It is at {0}.").format(frappe.bold(_(stage))),
			title=_("Not ready"),
		)
	refuse_without_qc_pass(job_doc.name)

	settings = frappe.get_single("Coach Works Settings")
	if not settings.warranty_expense_account:
		frappe.throw(
			_("Set the Warranty Expense Account in Coach Works Settings first."), title=_("Settings missing")
		)
	if not settings.fg_warehouse:
		frappe.throw(
			_("Set the finished goods store in Coach Works Settings first."), title=_("Settings missing")
		)
	company = settings.company or frappe.defaults.get_user_default("Company")
	builds = _finished_builds(job_doc, settings.fg_warehouse)

	project = job_doc.project or ensure_project(job_doc.name)
	cost_center = frappe.get_cached_value("Company", company, "cost_center")
	entry = frappe.new_doc("Stock Entry")
	entry.update(
		{
			"purpose": "Material Issue",
			"company": company,
			"coach_job": job_doc.name,
			"project": project,
			"remarks": _("Warranty work on {0} written off").format(job_doc.original_job or job_doc.name),
		}
	)
	entry.set_stock_entry_type()
	for item_code, qty in builds:
		entry.append(
			"items",
			{
				"item_code": item_code,
				"qty": qty,
				"s_warehouse": settings.fg_warehouse,
				"expense_account": settings.warranty_expense_account,
				"cost_center": cost_center,
				"project": project,
			},
		)
	entry.insert()
	entry.submit()

	job_doc.db_set("delivered_on", today(), update_modified=False)
	set_stage(job_doc, DELIVERED_STAGE)
	disable_job_items(job_doc.name)
	return entry.name


def _finished_builds(job, fg_warehouse: str) -> list[tuple[str, float]]:
	"""The job's builds and their quantity in the finished goods store; refused unless all work is done."""
	# permission was checked on the job: its Work Orders are read with get_all
	orders = frappe.get_all(
		"Work Order",
		filters={"coach_job": job.name, "docstatus": 1, "status": ["!=", "Closed"]},
		fields=["name", "production_item", "status", "qty", "produced_qty"],
	)
	if not orders:
		frappe.throw(_("No work has been done on this job yet."), title=_("No work"))
	unfinished = [row for row in orders if row.status != "Completed" or flt(row.produced_qty) < flt(row.qty)]
	if unfinished:
		frappe.throw(
			_("The work is not finished yet: {0}").format(
				", ".join(frappe.bold(row.name) for row in unfinished)
			),
			title=_("Work not finished"),
		)

	builds = []
	for item_code in sorted({row.production_item for row in orders}):
		if not is_build_item(job.name, item_code):
			continue
		qty = flt(
			frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": fg_warehouse}, "actual_qty")
		)
		if qty <= 0:
			name = frappe.db.get_value("Item", item_code, "item_name") or item_code
			frappe.throw(
				_("{0} is not in {1}.").format(frappe.bold(name), frappe.bold(fg_warehouse)),
				title=_("Not built"),
			)
		builds.append((item_code, qty))
	if not builds:
		frappe.throw(_("This job has nothing built to close."), title=_("Not built"))
	return builds


def disable_job_items(job: str) -> list[str]:
	"""Disable the job's items (`BW-<job>`, `-A<n>` and the `-OP<n>` steps) that have no stock left."""
	pattern = re.compile(re.escape(f"BW-{job}") + r"(-A\d+)?(-OP\d+)?")
	codes = [
		code
		for code in frappe.get_all(
			"Item", filters={"name": ["like", f"BW-{job}%"], "disabled": 0}, pluck="name"
		)
		if pattern.fullmatch(code)
	]
	disabled = []
	for code in codes:
		in_stock = frappe.get_all(
			"Bin", filters={"item_code": code, "actual_qty": ["!=", 0]}, pluck="name", limit=1
		)
		if in_stock:
			continue
		frappe.db.set_value("Item", code, "disabled", 1)
		disabled.append(code)
	return disabled
