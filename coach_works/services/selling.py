"""Estimate -> Quotation."""

import frappe
from frappe import _
from frappe.utils import add_days, flt, nowdate

from coach_works.services.estimate import net_rate, require_body_work_line
from coach_works.services.items import ensure_job_item
from coach_works.services.stage import set_stage
from coach_works.services.taxes import fill_and_total

QUOTATION_VALID_DAYS = 30


def additional_suffix(estimate) -> str:
	"""`-A<n>` for an Additional estimate, "" for an Initial one.

	n follows the highest existing `BW-<job>-A<n>` item, so an estimate that was deleted or is
	hidden from the user can never make two estimates share an item.
	"""
	if estimate.estimate_type != "Additional":
		return ""
	prefix = f"BW-{estimate.coach_job}-A"
	codes = frappe.db.sql_list("select name from `tabItem` where name like %s", (prefix + "%",))
	highest = 0
	for code in codes:
		tail = code[len(prefix) :]
		if code.startswith(prefix) and tail.isdigit():
			highest = max(highest, int(tail))
	return f"-A{highest + 1}"


def _build_item(estimate, job) -> str:
	"""The item of the body-work line. It is remembered, so a re-quote reuses it."""
	if estimate.fg_item:
		return estimate.fg_item
	item = ensure_job_item(estimate.coach_job, additional_suffix(estimate), job.title)
	estimate.db_set("fg_item", item, update_modified=False)
	if estimate.estimate_type != "Additional" and not job.fg_item:
		job.db_set("fg_item", item, update_modified=False)
	return item


@frappe.whitelist()
def make_quotation(estimate: str) -> str:
	"""Make a draft Quotation from a Build Estimate and return its name."""
	doc = frappe.get_doc("Build Estimate", estimate)
	doc.check_permission("read")
	frappe.has_permission("Quotation", "create", throw=True)
	if doc.status not in ("Draft", "Quoted"):
		frappe.throw(
			_("This estimate is {0}, so it cannot be quoted again.").format(frappe.bold(_(doc.status))),
			title=_("Cannot quote"),
		)
	require_body_work_line(doc)

	job = frappe.get_doc("Coach Job", doc.coach_job)
	company = frappe.db.get_single_value(
		"Coach Works Settings", "company"
	) or frappe.defaults.get_user_default("Company")
	if not company:
		frappe.throw(_("Set the company in Coach Works Settings first"), title=_("Settings missing"))

	quotation = frappe.new_doc("Quotation")
	quotation.update(
		{
			"quotation_to": "Customer",
			"party_name": job.customer,
			"company": company,
			"coach_job": job.name,
			"transaction_date": nowdate(),
			"valid_till": add_days(nowdate(), QUOTATION_VALID_DAYS),
			"ignore_pricing_rule": 1,
		}
	)

	rows = []
	for line in doc.quote_lines:
		if line.is_body_work:
			item_code = _build_item(doc, job)
		elif line.item_code:
			item_code = line.item_code
		else:
			frappe.throw(
				_("Row {0}: choose an item for this quotation line").format(line.idx),
				title=_("Item missing"),
			)
		display = line.price_display or "Priced"
		rate = net_rate(line) if display == "Priced" else 0
		row = quotation.append(
			"items",
			{
				"item_code": item_code,
				"description": line.description,
				"qty": line.qty or 1,
				"rate": rate,
				"price_display": display,
			},
		)
		rows.append((row, rate))

	fill_and_total(quotation)
	# the estimate's price is final: no price list or pricing rule may change it
	for row, rate in rows:
		row.price_list_rate = rate
		row.discount_percentage = 0
		row.discount_amount = 0
		row.rate = rate
	quotation.run_method("calculate_taxes_and_totals")
	quotation.insert()

	doc.db_set("status", "Quoted", update_modified=False)
	_move_job_to_quoted(job)
	return quotation.name


def _move_job_to_quoted(job) -> None:
	"""Stages only move forward: an Additional estimate quoted during the work leaves the stage alone."""

	def sequence(stage):
		return flt(frappe.db.get_value("Work Stage", stage, "sequence")) if stage else 0

	if sequence(job.stage) < sequence("Quoted"):
		set_stage(job, "Quoted")
