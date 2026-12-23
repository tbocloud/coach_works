"""Coach Works skills: ready-made answers the assistant can call.

This is the only assistant module that imports from the rest of coach_works. Every skill runs as the
session user, checks read permission on what it returns, and returns totals so the model never adds up.
A Coach Supervisor (money_hidden) gets no money from any skill.
"""

import frappe
from frappe.utils import add_days, flt, getdate, nowdate

from coach_works import api
from coach_works.assistant.tools import Tool, _count_by, money_hidden, register
from coach_works.services.estimate import GST_DIVISOR, net_rate

NOT_PERMITTED = {"error": "Not permitted"}
OPEN_CARD_STATUSES = ("Open", "Work In Progress", "On Hold", "Material Transferred")
MAX_ROWS = 50


def _can_read(doctype: str, doc=None) -> bool:
	return bool(frappe.has_permission(doctype, "read", doc=doc))


def _can_read_field(doctype: str, fieldname: str) -> bool:
	"""Money is shown only to a role that is not money_hidden and may read the field's permission level."""
	if money_hidden():
		return False
	df = frappe.get_meta(doctype).get_field(fieldname)
	return bool(df) and df.permlevel in frappe.get_meta(doctype).get_permlevel_access("read")


def _employee_names(ids: set) -> dict:
	ids = {i for i in ids if i}
	if not ids or not _can_read("Employee"):
		return {}
	rows = frappe.get_list(
		"Employee", filters={"name": ("in", list(ids))}, fields=["name", "employee_name"], limit_page_length=0
	)
	return {r.name: r.employee_name for r in rows}


def job_status(job: str) -> dict:
	if not frappe.db.exists("Coach Job", job) or not _can_read("Coach Job", job):
		return NOT_PERMITTED
	doc = frappe.get_doc("Coach Job", job)
	today = getdate(nowdate())
	out = {
		"job": doc.name,
		"title": doc.title,
		"stage": doc.stage,
		"status": doc.status,
		"promised_date": str(doc.promised_date) if doc.promised_date else None,
		"days_left": (getdate(doc.promised_date) - today).days if doc.promised_date else None,
	}
	if _can_read_field("Coach Job", "balance_due"):
		out["balance_due"] = flt(doc.balance_due, 2)

	steps = []
	workstations = set()
	if _can_read("Job Card"):
		cards = frappe.get_list(
			"Job Card",
			filters={"coach_job": job, "docstatus": ("!=", 2)},
			fields=["name", "operation", "workstation", "status"],
			order_by="creation asc",
			limit_page_length=MAX_ROWS,
		)
		for card in cards:
			card_doc = frappe.get_doc("Job Card", card.name)
			ids = {r.employee for r in (card_doc.get("employee") or [])}
			ids |= {r.employee for r in (card_doc.get("time_logs") or [])}
			names = _employee_names(ids)
			steps.append(
				{
					"operation": card.operation,
					"workstation": card.workstation,
					"employees": sorted({names.get(i, i) for i in ids if i}),
					"status": card.status,
				}
			)
			if card.workstation:
				workstations.add(card.workstation)
	out["steps"] = steps
	out["open_jobs_at_workstations"] = _open_jobs_at(workstations)
	return out


def _open_jobs_at(workstations: set) -> dict:
	"""workstation -> count and names of the open jobs with an unfinished step there."""
	if not workstations or not _can_read("Job Card"):
		return {}
	cards = frappe.get_list(
		"Job Card",
		filters={
			"workstation": ("in", list(workstations)),
			"status": ("in", OPEN_CARD_STATUSES),
			"docstatus": ("!=", 2),
			"coach_job": ("is", "set"),
		},
		fields=["workstation", "coach_job"],
		limit_page_length=0,
	)
	open_jobs = set(
		frappe.get_list(
			"Coach Job",
			filters={"name": ("in", list({c.coach_job for c in cards})), "status": "Open"},
			pluck="name",
			limit_page_length=0,
		)
		if cards
		else []
	)
	out = {}
	for ws in workstations:
		jobs = sorted({c.coach_job for c in cards if c.workstation == ws and c.coach_job in open_jobs})
		out[ws] = {"count": len(jobs), "jobs": jobs[:MAX_ROWS]}
	return out


def _late_rows(company: str | None, today) -> list:
	"""Open jobs past their promised date, the latest first, as the session user."""
	_need_read("Coach Job")
	open_jobs = frappe.get_list(
		"Coach Job",
		filters=api.with_company({"status": "Open"}, company),
		fields=["name", "title", "customer", "customer_vehicle", "stage", "promised_date", "company"],
		limit_page_length=0,
	)
	for job in open_jobs:
		job.vehicle = job.customer_vehicle
	companies = {job.name: job.company for job in open_jobs}
	late = api.late_jobs(open_jobs=open_jobs, today=today)
	for row in late:
		row["company"] = companies.get(row["name"])
	return late


def late_jobs(company: str | None = None) -> dict:
	if not _can_read("Coach Job"):
		return NOT_PERMITTED
	company = company or None
	late = _late_rows(company, getdate(nowdate()))
	return {"company": company, "count": len(late), "jobs": late[:MAX_ROWS]}


def deliveries(from_date: str, to_date: str, company: str | None = None) -> dict:
	if not _can_read("Coach Job"):
		return NOT_PERMITTED
	company = company or None
	jobs = frappe.get_list(
		"Coach Job",
		filters=api.with_company(
			{"delivered_on": ("between", (getdate(from_date), getdate(to_date)))}, company
		),
		fields=["name", "title", "customer_vehicle", "delivered_on", "company"],
		order_by="delivered_on asc",
		limit_page_length=0,
	)
	margins = _margin_percent([j.name for j in jobs[:MAX_ROWS]])
	rows = []
	for job in jobs[:MAX_ROWS]:
		row = {
			"job": job.name,
			"title": job.title,
			"vehicle": job.customer_vehicle,
			"delivered_on": str(job.delivered_on),
			"company": job.company,
		}
		if margins is not None:
			row["margin_percent"] = margins.get(job.name)
		rows.append(row)
	return {
		"from_date": str(from_date),
		"to_date": str(to_date),
		"company": company,
		"count": len(jobs),
		"jobs": rows,
	}


def _margin_percent(jobs: list) -> dict | None:
	"""Margin % per job; None for anyone but a Coach Manager who may read invoices."""
	if not jobs or money_hidden() or "Coach Manager" not in frappe.get_roles():
		return None
	if not _can_read("Sales Invoice"):
		return None
	from coach_works.job_work.report.job_profitability.job_profitability import (
		labour_cost,
		material_cost,
		percent,
		revenue_of,
		subcontract_cost,
	)

	revenue = revenue_of(jobs)
	costs = [material_cost(jobs), labour_cost(jobs), subcontract_cost(jobs)]
	out = {}
	for job in jobs:
		rev = flt(revenue.get(job))
		cost = sum(flt(c.get(job)) for c in costs)
		out[job] = flt(percent(rev - cost, rev), 2) if rev else None
	return out


def balance_to_collect(company: str | None = None) -> dict:
	if money_hidden():
		return {"error": "Not available for your role"}
	if not _can_read("Sales Invoice"):
		return NOT_PERMITTED
	company = company or None
	rows = api.unpaid_invoices(today=getdate(nowdate()), company=company)
	return {
		"company": company,
		"count": len(rows),
		"total": flt(sum(r["outstanding"] for r in rows), 2),
		"invoices": rows[:MAX_ROWS],
	}


def template_price(template: str) -> dict:
	if money_hidden():
		return {"error": "Not available for your role"}
	if not frappe.db.exists("Build Template", template) or not _can_read("Build Template", template):
		return NOT_PERMITTED
	doc = frappe.get_doc("Build Template", template)
	lines = []
	body_price = 0.0
	for line in doc.quote_lines:
		net = flt(line.qty) * net_rate(line)
		gst = flt(net * (GST_DIVISOR - 1), 2)
		lines.append(
			{
				"description": line.description or line.item_code,
				"qty": flt(line.qty),
				"rate": flt(line.rate),
				"price_includes_gst": 1 if line.price_includes_gst else 0,
				"price_before_gst": flt(net, 2),
				"gst": gst,
				"total": flt(net + gst, 2),
				"is_body_work": 1 if line.is_body_work else 0,
			}
		)
		if line.is_body_work:
			body_price = flt(net, 2)
	return {
		"template": doc.name,
		"standard_price": flt(doc.standard_price, 2),
		"body_price_before_gst": body_price,
		"body_gst": flt(body_price * (GST_DIVISOR - 1), 2),
		"body_total": flt(body_price * GST_DIVISOR, 2),
		"lines": lines,
		"price_before_gst": flt(sum(x["price_before_gst"] for x in lines), 2),
		"gst": flt(sum(x["gst"] for x in lines), 2),
		"total": flt(sum(x["total"] for x in lines), 2),
	}


def _section(read, extra=()):
	"""One part of an answer, read as the user: `{"no_access": True}` when they may not read it.

	`extra` names more exceptions that also mean "may not read it" for this section.
	"""
	try:
		return read()
	except (frappe.PermissionError, *extra):
		frappe.clear_messages()
		return {"no_access": True}


def _need_read(doctype: str):
	if not _can_read(doctype):
		raise frappe.PermissionError


def _once(parents: list) -> list:
	"""Each parent once: a child-table filter returns a parent for every matching child row."""
	return list({p.name: p for p in parents}.values())


def _rows_with_total(rows: list) -> dict:
	return {"rows": rows, "total": flt(sum(r["amount"] for r in rows), 2)}


def _paid_section(invoice: str) -> dict:
	"""Payment Entries (submitted) that settle part of the invoice, with the amount each put on it."""
	_need_read("Payment Entry")
	parents = frappe.get_list(
		"Payment Entry",
		filters=[
			["Payment Entry Reference", "reference_doctype", "=", "Sales Invoice"],
			["Payment Entry Reference", "reference_name", "=", invoice],
			["docstatus", "=", 1],
		],
		fields=["name", "posting_date"],
		order_by="posting_date asc",
		limit_page_length=MAX_ROWS,
	)
	rows = []
	for parent in _once(parents):
		doc = frappe.get_doc("Payment Entry", parent.name)
		doc.check_permission("read")
		amount = sum(
			flt(ref.allocated_amount)
			for ref in doc.get("references") or []
			if ref.reference_doctype == "Sales Invoice" and ref.reference_name == invoice
		)
		rows.append({"payment_entry": doc.name, "amount": flt(amount, 2), "date": str(parent.posting_date)})
	return _rows_with_total(rows)


def _advances_section(doc) -> dict:
	"""Advances already allocated on the invoice itself (its own child rows)."""
	rows = [
		{"payment_entry": row.reference_name, "amount": flt(row.allocated_amount, 2)}
		for row in doc.get("advances") or []
	]
	return _rows_with_total(rows)


def _credit_notes_section(invoice: str) -> dict:
	_need_read("Sales Invoice")
	notes = frappe.get_list(
		"Sales Invoice",
		filters={"is_return": 1, "return_against": invoice, "docstatus": 1},
		fields=["name", "posting_date", "grand_total"],
		order_by="posting_date asc",
		limit_page_length=MAX_ROWS,
	)
	return _rows_with_total(
		[
			{"credit_note": n.name, "amount": flt(abs(flt(n.grand_total)), 2), "date": str(n.posting_date)}
			for n in notes
		]
	)


def _journal_section(invoice: str) -> dict:
	"""Journal Entries (submitted) with a line against the invoice; the amount is credit less debit."""
	_need_read("Journal Entry")
	parents = frappe.get_list(
		"Journal Entry",
		filters=[
			["Journal Entry Account", "reference_type", "=", "Sales Invoice"],
			["Journal Entry Account", "reference_name", "=", invoice],
			["docstatus", "=", 1],
		],
		fields=["name", "posting_date"],
		order_by="posting_date asc",
		limit_page_length=MAX_ROWS,
	)
	rows = []
	for parent in _once(parents):
		doc = frappe.get_doc("Journal Entry", parent.name)
		doc.check_permission("read")
		amount = sum(
			flt(line.credit_in_account_currency) - flt(line.debit_in_account_currency)
			for line in doc.get("accounts") or []
			if line.reference_type == "Sales Invoice" and line.reference_name == invoice
		)
		rows.append({"journal_entry": doc.name, "amount": flt(amount, 2), "date": str(parent.posting_date)})
	return _rows_with_total(rows)


def _unallocated_advances(pairs: set) -> list:
	"""Customer advances not yet put on any invoice: same customer and same company as the invoices."""
	_need_read("Payment Entry")
	found = {}
	for customer, company in sorted(pairs):
		rows = frappe.get_list(
			"Payment Entry",
			filters={
				"party_type": "Customer",
				"party": customer,
				"company": company,
				"payment_type": "Receive",
				"docstatus": 1,
				"unallocated_amount": (">", 0),
			},
			fields=["name", "unallocated_amount", "posting_date"],
			order_by="posting_date asc",
			limit_page_length=MAX_ROWS,
		)
		for row in rows:
			found[row.name] = {
				"payment_entry": row.name,
				"unallocated_amount": flt(row.unallocated_amount, 2),
				"posting_date": str(row.posting_date),
			}
	return list(found.values())[:MAX_ROWS]


def _explain_invoice(doc, today) -> dict:
	outstanding = flt(doc.outstanding_amount, 2)
	days = max((today - getdate(doc.due_date)).days, 0) if doc.due_date and outstanding > 0 else 0
	return {
		"invoice": doc.name,
		"customer": doc.customer,
		"company": doc.company,
		"grand_total": flt(doc.grand_total, 2),
		"paid": _section(lambda: _paid_section(doc.name)),
		"advances": _section(lambda: _advances_section(doc)),
		"credit_notes": _section(lambda: _credit_notes_section(doc.name)),
		"journal_entries": _section(lambda: _journal_section(doc.name)),
		"outstanding": outstanding,
		"due_date": str(doc.due_date) if doc.due_date else None,
		"days_overdue": int(days),
	}


def why_outstanding(invoice: str | None = None, job: str | None = None) -> dict:
	if bool(invoice) == bool(job):
		raise ValueError("Give an invoice or a job.")
	if money_hidden():
		raise ValueError("Not available for your role")
	if not _can_read("Sales Invoice"):
		return NOT_PERMITTED
	if invoice:
		names = [invoice]
	else:
		names = frappe.get_list(
			"Sales Invoice",
			filters={"coach_job": job, "docstatus": 1, "is_return": 0},
			pluck="name",
			order_by="posting_date asc",
			limit_page_length=MAX_ROWS,
		)
	today = getdate(nowdate())
	explained, pairs = [], set()
	for name in names:
		if not frappe.db.exists("Sales Invoice", name) or not _can_read("Sales Invoice", name):
			return NOT_PERMITTED
		doc = frappe.get_doc("Sales Invoice", name)
		if doc.docstatus != 1:
			return {"error": "That invoice is not submitted."}
		explained.append(_explain_invoice(doc, today))
		pairs.add((doc.customer, doc.company))
	return {
		"invoices": explained,
		"unallocated_advances": _section(lambda: _unallocated_advances(pairs)) if pairs else [],
	}


MY_DAY_ROWS = 5


def _due_in_7_days(company: str | None, today) -> dict:
	_need_read("Coach Job")
	jobs = frappe.get_list(
		"Coach Job",
		filters=api.with_company(
			{"status": "Open", "promised_date": ("between", (str(today), str(add_days(today, 7))))}, company
		),
		fields=["name", "title", "customer", "stage", "promised_date"],
		order_by="promised_date asc",
		limit_page_length=0,
	)
	rows = [{**job, "promised_date": str(job.promised_date)} for job in jobs]
	return {"count": len(rows), "jobs": rows[:MY_DAY_ROWS]}


def _by_stage(company: str | None) -> list:
	_need_read("Coach Job")
	rows = _count_by("Coach Job", "stage", api.with_company({"status": "Open"}, company))
	return [{"stage": r["stage"], "count": r["count"]} for r in rows]


def _qc_failed_7_days(today) -> dict:
	_need_read("Quality Inspection")
	rows = frappe.get_list(
		"Quality Inspection",
		filters={"status": "Rejected", "docstatus": ("!=", 2), "modified": (">=", str(add_days(today, -7)))},
		fields=["name", "coach_job", "reference_name", "modified"],
		order_by="modified desc",
		limit_page_length=0,
	)
	rows = [{**r, "modified": str(r.modified)} for r in rows]
	return {"count": len(rows), "rows": rows[:MY_DAY_ROWS]}


def _to_collect(company: str | None, today) -> dict:
	_need_read("Sales Invoice")
	rows = api.unpaid_invoices(today=today, company=company)
	top = sorted(rows, key=lambda r: r["outstanding"], reverse=True)
	return {"count": len(rows), "rows": top[:MY_DAY_ROWS]}


def my_day(company: str | None = None) -> dict:
	company = company or None
	today = getdate(nowdate())
	late = _section(lambda: _late_rows(company, today))
	if isinstance(late, list):
		late = {"count": len(late), "jobs": late[:MY_DAY_ROWS]}
	out = {
		"date": str(today),
		"company": company,
		"late": late,
		"due_7_days": _section(lambda: _due_in_7_days(company, today)),
		"by_stage": _section(lambda: _by_stage(company), extra=(ValueError,)),
		"qc_failed_7_days": _section(lambda: _qc_failed_7_days(today)),
	}
	if not money_hidden():
		out["to_collect"] = _section(lambda: _to_collect(company, today))
	return out


_DATE = {"type": "string", "description": "YYYY-MM-DD"}
_COMPANY = {
	"type": "string",
	"description": "Only this company. Leave out for all the companies the user can see.",
}

register(
	Tool(
		"job_status",
		"Where a Coach Job is: stage, promised date, days left, and each work step with its workstation, "
		"workers and the open jobs at that workstation. Balance due only for roles allowed money.",
		{"type": "object", "properties": {"job": {"type": "string"}}, "required": ["job"]},
		job_status,
	)
)
register(
	Tool(
		"late_jobs",
		"Open jobs past their promised date, with a count, days late and company.",
		{"type": "object", "properties": {"company": _COMPANY}},
		late_jobs,
	)
)
register(
	Tool(
		"deliveries",
		"Jobs delivered between two dates: a count and a list. Margin percent only for a Coach Manager.",
		{
			"type": "object",
			"properties": {"from_date": _DATE, "to_date": _DATE, "company": _COMPANY},
			"required": ["from_date", "to_date"],
		},
		deliveries,
	)
)
register(
	Tool(
		"balance_to_collect",
		"Money still owed on submitted job invoices: count, total and the list. Not for supervisors.",
		{"type": "object", "properties": {"company": _COMPANY}},
		balance_to_collect,
	)
)
register(
	Tool(
		"template_price",
		"Price of a Build Template: body price, GST and quote lines. Not for supervisors.",
		{"type": "object", "properties": {"template": {"type": "string"}}, "required": ["template"]},
		template_price,
	)
)
register(
	Tool(
		"why_outstanding",
		"Why money is still due on a job invoice: total, paid, advances, credit notes, journal entries, "
		"outstanding, and customer advances not yet allocated. Not for supervisors.",
		{
			"type": "object",
			"properties": {
				"invoice": {"type": "string", "description": "A Sales Invoice number."},
				"job": {"type": "string", "description": "A Coach Job; explains all its submitted invoices."},
			},
		},
		why_outstanding,
	)
)
register(
	Tool(
		"my_day",
		"The user's day on demand: late jobs, deliveries due in 7 days, open jobs by stage, QC failures in "
		"7 days, and money to collect (not for supervisors).",
		{"type": "object", "properties": {"company": _COMPANY}},
		my_day,
	)
)
