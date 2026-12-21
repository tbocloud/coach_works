"""Estimate -> Quotation."""

import frappe
from erpnext.selling.doctype.quotation.quotation import make_sales_order
from frappe import _
from frappe.utils import add_days, getdate, nowdate

from coach_works.services.estimate import net_rate, require_body_work_line
from coach_works.services.items import ensure_job_item
from coach_works.services.stage import advance_stage
from coach_works.services.taxes import fill_and_total

QUOTATION_VALID_DAYS = 30
PAYMENT_TERMS_TEMPLATE = "Coach Works 60-20-20"
DEFAULT_DELIVERY_DAYS = 45
SUPERSEDED_REASON = "Another revision accepted"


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
	company = job.company

	quotation = frappe.new_doc("Quotation")
	quotation.update(
		{
			"quotation_to": "Customer",
			"party_name": job.customer,
			"company": company,
			"coach_job": job.name,
			"build_estimate": doc.name,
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
	advance_stage(job, "Quoted")


def _quotation_context(quotation: str, check_company: bool = True):
	"""The submitted Quotation, its Build Estimate and its Coach Job; refuses anything else."""
	doc = frappe.get_doc("Quotation", quotation)
	doc.check_permission("read")
	if doc.docstatus != 1:
		frappe.throw(_("Submit the quotation first."), title=_("Quotation not submitted"))
	if not doc.get("coach_job") or not doc.get("build_estimate"):
		frappe.throw(_("This quotation was not made from a job estimate."), title=_("Not a job quotation"))
	estimate = frappe.get_doc("Build Estimate", doc.build_estimate)
	job = frappe.get_doc("Coach Job", doc.coach_job)
	if check_company:
		refuse_other_company(doc.company, job)
	return doc, estimate, job


def refuse_other_company(company: str, job, what: str = "quotation") -> None:
	"""A quotation or order of another company cannot become the job's order."""
	if company != job.company:
		message = (
			_("This quotation is for {0}, but the job is in {1}.")
			if what == "quotation"
			else _("This order is for {0}, but the job is in {1}.")
		)
		frappe.throw(message.format(company, job.company), title=_("Wrong company"))


def _existing_order(job_name: str) -> str | None:
	"""The job's live (not cancelled) order, locking the job row so two clicks cannot both pass."""
	order = frappe.db.get_value("Coach Job", job_name, "sales_order", for_update=True)
	if order and frappe.db.get_value("Sales Order", order, "docstatus") == 1:
		return order
	return None


@frappe.whitelist()
def accept_quotation(quotation: str) -> str:
	"""Turn an accepted Quotation into a submitted Sales Order with the 60-20-20 terms."""
	frappe.has_permission("Sales Order", "create", throw=True)
	doc, estimate, job = _quotation_context(quotation)
	estimate.check_permission("write")
	if estimate.estimate_type == "Additional":
		return _accept_additional(doc, estimate, job)

	order = _existing_order(job.name)
	if order:
		frappe.throw(
			_("This job already has an order: {0}").format(frappe.bold(order)), title=_("Already ordered")
		)
	if estimate.status != "Quoted":
		frappe.throw(
			_("This estimate is {0}, so its quotation cannot be accepted.").format(
				frappe.bold(_(estimate.status))
			),
			title=_("Cannot accept"),
		)

	so = make_sales_order(doc.name)
	so.payment_terms_template = PAYMENT_TERMS_TEMPLATE
	so.payment_schedule = []
	so.delivery_date = _delivery_date(job)
	so.coach_job = job.name
	for row in so.items:
		row.delivery_date = so.delivery_date
	so.insert()
	so.submit()

	estimate.db_set({"status": "Accepted", "reject_reason": None}, update_modified=False)
	_reject_other_revisions(estimate)
	return so.name


def _delivery_date(job):
	"""The promised date, unless it is already past: then the usual build time from today."""
	if job.promised_date and getdate(job.promised_date) >= getdate(nowdate()):
		return job.promised_date
	return add_days(nowdate(), DEFAULT_DELIVERY_DAYS)


def reopen_estimates(sales_order) -> None:
	"""A cancelled order puts its estimate, and the revisions it superseded, back to Quoted."""
	estimates = {
		frappe.db.get_value("Quotation", row.prevdoc_docname, "build_estimate")
		for row in sales_order.items
		if row.prevdoc_docname
	}
	for name in [estimate for estimate in estimates if estimate]:
		accepted = frappe.db.get_value(
			"Build Estimate", name, ["coach_job", "estimate_type", "status"], as_dict=True
		)
		if not accepted or accepted.status != "Accepted":
			continue
		frappe.db.set_value(
			"Build Estimate", name, {"status": "Quoted", "reject_reason": None}, update_modified=False
		)
		if accepted.estimate_type == "Additional":
			# an Additional estimate supersedes nothing (see _accept_additional)
			continue
		frappe.db.set_value(
			"Build Estimate",
			{
				"coach_job": accepted.coach_job,
				"estimate_type": accepted.estimate_type,
				"status": "Rejected",
				"reject_reason": SUPERSEDED_REASON,
			},
			{"status": "Quoted", "reject_reason": None},
			update_modified=False,
		)


def _accept_additional(quotation, estimate, job) -> str:
	"""Add the quotation's lines to the job's own order (ERPNext Update Items); return the order.

	The job's existing lines are sent back unchanged. Other Additional estimates are other pieces
	of work, so they stay as they are; the second Work Order is made by Start Additional Work.
	"""
	from erpnext.controllers.accounts_controller import update_child_qty_rate
	from erpnext.controllers.status_updater import StatusUpdater

	from coach_works.events import update_job_money

	refuse_closed_job(job)
	order = _existing_order(job.name)
	if not order:
		frappe.throw(
			_("This job has no order yet. Accept the job's own quotation first, then the additional work."),
			title=_("No order"),
		)
	# read again after the job row is locked: a second click waits and then sees Accepted
	status = frappe.db.get_value("Build Estimate", estimate.name, "status", for_update=True)
	already = frappe.db.get_value(
		"Sales Order Item", {"parent": order, "prevdoc_docname": quotation.name}, "name"
	)
	if status != "Quoted" or already:
		frappe.throw(
			_("This estimate is {0}, so its quotation cannot be accepted.").format(frappe.bold(_(status))),
			title=_("Cannot accept"),
		)

	so = frappe.get_doc("Sales Order", order)
	if so.status in ("Closed", "On Hold", "Completed"):
		frappe.throw(
			_("Order {0} is {1}, so no work can be added to it.").format(
				frappe.bold(so.name), frappe.bold(_(so.status))
			),
			title=_("Cannot add work"),
		)

	old_rows = {row.name for row in so.items}
	trans_items = [_unchanged_row(row) for row in so.items]
	warehouse = so.items[0].warehouse if so.items else None
	for row in quotation.items:
		trans_items.append(
			{
				"item_code": row.item_code,
				"description": row.description,
				"qty": row.qty,
				"rate": row.rate,
				"uom": row.uom,
				"conversion_factor": row.conversion_factor,
				"delivery_date": str(so.delivery_date),
				"warehouse": row.warehouse or warehouse,
			}
		)
	update_child_qty_rate("Sales Order", frappe.as_json(trans_items), so.name)

	# Update Items copies none of these: link each new line to its quotation line and its display
	so.reload()
	added = sorted((row for row in so.items if row.name not in old_rows), key=lambda row: row.idx)
	if len(added) != len(quotation.items):
		frappe.throw(
			_("The order did not get every line of quotation {0}. Nothing was changed.").format(
				frappe.bold(quotation.name)
			),
			title=_("Lines not added"),
		)
	for row, source in zip(added, quotation.items, strict=True):
		if row.item_code != source.item_code:
			frappe.throw(
				_("Order line {0} is {1}, but the quotation line is {2}. Nothing was changed.").format(
					row.idx, frappe.bold(row.item_code), frappe.bold(source.item_code)
				),
				title=_("Lines do not match"),
			)
		row.db_set(
			{
				"price_display": source.get("price_display") or "Priced",
				"prevdoc_docname": quotation.name,
				"quotation_item": source.name,
			},
			update_modified=False,
		)
	so.reload()
	# as on submit: the quotation's lines count as ordered (ordered_qty), then ERPNext marks it Ordered
	StatusUpdater.update_prevdoc_status(so)
	# "submit", as on submit: an Opportunity of the job's own quotation stays Converted
	so.update_prevdoc_status("submit")
	if frappe.db.get_value("Quotation", quotation.name, "status") != "Ordered":
		frappe.db.set_value("Quotation", quotation.name, "status", "Ordered", update_modified=False)

	estimate.db_set({"status": "Accepted", "reject_reason": None}, update_modified=False)
	update_job_money(job.name)
	return so.name


CLOSED_STAGES = ("Delivered", "Cancelled")


def refuse_closed_job(job) -> None:
	"""No additional work on a job that is delivered, cancelled or closed."""
	if job.stage in CLOSED_STAGES or (job.status or "Open") != "Open":
		frappe.throw(
			_("Job {0} is {1}, so no additional work can be added to it.").format(
				frappe.bold(job.name), frappe.bold(_(job.stage if job.stage in CLOSED_STAGES else job.status))
			),
			title=_("Job closed"),
		)


def _unchanged_row(row) -> dict:
	"""An order line as Update Items needs it to leave the line exactly as it is."""
	return {
		"docname": row.name,
		"item_code": row.item_code,
		"description": row.description,
		"qty": row.qty,
		"rate": row.rate,
		"uom": row.uom,
		"conversion_factor": row.conversion_factor,
		"delivery_date": str(row.delivery_date) if row.delivery_date else None,
		"idx": row.idx,
	}


def _reject_other_revisions(accepted) -> None:
	others = frappe.get_all(
		"Build Estimate",
		filters={
			"coach_job": accepted.coach_job,
			"estimate_type": accepted.estimate_type,
			"status": "Quoted",
			"name": ["!=", accepted.name],
		},
		pluck="name",
	)
	for name in others:
		frappe.db.set_value(
			"Build Estimate",
			name,
			{"status": "Rejected", "reject_reason": SUPERSEDED_REASON},
			update_modified=False,
		)


@frappe.whitelist()
def reject_quotation(quotation: str, reason: str) -> None:
	"""The customer said no: the estimate is Rejected with the reason."""
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Write why the quotation was rejected."), title=_("Reason missing"))
	doc, estimate, _job = _quotation_context(quotation, check_company=False)
	estimate.check_permission("write")
	if estimate.status != "Quoted":
		frappe.throw(
			_("This estimate is {0}, so its quotation cannot be rejected.").format(
				frappe.bold(_(estimate.status))
			),
			title=_("Cannot reject"),
		)
	estimate.db_set({"status": "Rejected", "reject_reason": reason}, update_modified=False)
	estimate.add_comment("Info", _("Quotation {0} rejected: {1}").format(doc.name, reason))
	if doc.status not in ("Ordered", "Lost"):
		doc.db_set("status", "Lost", update_modified=False)
