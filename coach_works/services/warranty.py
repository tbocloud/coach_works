"""Warranty Service: free work on a delivered vehicle, written off to the original job's Project.

A warranty job runs like any job (estimate, Work Order, Job Cards, Quality Check) on the original
job's Project (`projects.ensure_project` follows `original_job`). It has no quotation, order,
delivery note or invoice. Once it has passed Quality Check, `close_warranty_job` takes the
finished build out of the finished goods store with a Material Issue booked to the Warranty
Expense account on that Project, marks the job Delivered and disables the job's items.
"""

import re

import erpnext
import frappe
from frappe import _
from frappe.utils import flt, today

from coach_works.services.company import get_company_settings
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

	company = job_doc.company
	settings = get_company_settings(company)
	if not settings.warranty_expense_account:
		frappe.throw(
			_("Set the Warranty Expense Account in Coach Works Settings first."), title=_("Settings missing")
		)
	if not settings.fg_warehouse:
		frappe.throw(
			_("Set the finished goods store in Coach Works Settings first."), title=_("Settings missing")
		)
	if not erpnext.is_perpetual_inventory_enabled(company):
		# without it a Material Issue posts no accounting entry, so nothing would be written off
		frappe.throw(
			_("Turn on perpetual inventory for {0} so the warranty cost can be written off.").format(
				frappe.bold(company)
			),
			title=_("Perpetual inventory off"),
		)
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

	# everything of the job's builds in the store goes, also what a Closed Work Order left there
	builds = [
		(row.item_code, flt(row.actual_qty))
		for row in frappe.get_all(
			"Bin",
			filters={
				"warehouse": fg_warehouse,
				"item_code": ["like", f"BW-{job.name}%"],
				"actual_qty": [">", 0],
			},
			fields=["item_code", "actual_qty"],
			order_by="item_code asc",
		)
		if is_build_item(job.name, row.item_code)
	]
	built = {code for code, _qty in builds}
	for item_code in sorted({row.production_item for row in orders}):
		if is_build_item(job.name, item_code) and item_code not in built:
			name = frappe.db.get_value("Item", item_code, "item_name") or item_code
			frappe.throw(
				_("{0} is not in {1}.").format(frappe.bold(name), frappe.bold(fg_warehouse)),
				title=_("Not built"),
			)
	if not builds:
		frappe.throw(_("This job has nothing built to close."), title=_("Not built"))
	return builds


def _job_items(job: str, disabled: int) -> list[str]:
	"""The job's items (`BW-<job>`, `-A<n>` and the `-OP<n>` steps) with the given disabled flag."""
	pattern = re.compile(re.escape(f"BW-{job}") + r"(-A\d+)?(-OP\d+)?")
	return [
		code
		for code in frappe.get_all(
			"Item", filters={"name": ["like", f"BW-{job}%"], "disabled": disabled}, pluck="name"
		)
		if pattern.fullmatch(code)
	]


def disable_job_items(job: str) -> list[str]:
	"""Disable the job's items that have no stock left."""
	codes = _job_items(job, 0)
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


def is_write_off(entry) -> bool:
	"""A warranty write-off: a Material Issue of a Warranty Service job to the Warranty Expense account."""
	if entry.purpose != "Material Issue" or not entry.get("coach_job"):
		return False
	if frappe.db.get_value("Coach Job", entry.coach_job, "job_type") != WARRANTY:
		return False
	company = entry.get("company") or frappe.db.get_value("Coach Job", entry.coach_job, "company")
	settings = frappe.get_cached_doc("Coach Works Settings")
	# checked here, not caught: get_company_settings throws, and a throw leaves a popup behind
	if company != settings.company and not any(row.company == company for row in settings.company_stores):
		return False  # a company with no Coach Works settings has no write-off; never block a cancel
	account = get_company_settings(company).warranty_expense_account
	return bool(account) and any(row.expense_account == account for row in entry.items)


def before_write_off_cancel(entry) -> None:
	"""The job's items are enabled again first, so the stock can come back into the store."""
	if not is_write_off(entry):
		return
	if frappe.db.get_value("Coach Job", entry.coach_job, "stage") != DELIVERED_STAGE:
		return
	for code in _job_items(entry.coach_job, 1):
		frappe.db.set_value("Item", code, "disabled", 0)


def after_write_off_cancel(entry) -> None:
	"""A cancelled write-off puts the Delivered warranty job back to Ready."""
	if not is_write_off(entry):
		return
	job = frappe.get_doc("Coach Job", entry.coach_job)
	if job.stage != DELIVERED_STAGE:
		return
	job.db_set("delivered_on", None, update_modified=False)
	set_stage(job, READY_STAGE)
