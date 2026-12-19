"""Estimate -> Quotation."""

import frappe
from erpnext.selling.doctype.quotation.quotation import make_sales_order
from frappe import _
from frappe.utils import add_days, flt, getdate, nowdate

from coach_works.services.estimate import net_rate, require_body_work_line
from coach_works.services.items import ensure_job_item
from coach_works.services.stage import advance_stage, set_stage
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


def _quotation_context(quotation: str):
	"""The submitted Quotation, its Build Estimate and its Coach Job; refuses anything else."""
	doc = frappe.get_doc("Quotation", quotation)
	doc.check_permission("read")
	if doc.docstatus != 1:
		frappe.throw(_("Submit the quotation first."), title=_("Quotation not submitted"))
	if not doc.get("coach_job") or not doc.get("build_estimate"):
		frappe.throw(_("This quotation was not made from a job estimate."), title=_("Not a job quotation"))
	estimate = frappe.get_doc("Build Estimate", doc.build_estimate)
	job = frappe.get_doc("Coach Job", doc.coach_job)
	return doc, estimate, job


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
	for name in filter(None, estimates):
		accepted = frappe.db.get_value(
			"Build Estimate", name, ["coach_job", "estimate_type", "status"], as_dict=True
		)
		if not accepted or accepted.status != "Accepted":
			continue
		frappe.db.set_value(
			"Build Estimate", name, {"status": "Quoted", "reject_reason": None}, update_modified=False
		)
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
	"""Additional work gets its own order and Work Order: Task 13 fills this in."""
	frappe.throw(_("Additional work cannot be accepted yet."), title=_("Not available"))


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
	doc, estimate, _job = _quotation_context(quotation)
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
