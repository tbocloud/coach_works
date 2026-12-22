"""Coach Works skills: ready-made answers the assistant can call.

This is the only assistant module that imports from the rest of coach_works. Every skill runs as the
session user, checks read permission on what it returns, and returns totals so the model never adds up.
A Coach Supervisor (money_hidden) gets no money from any skill.
"""

import frappe
from frappe.utils import flt, getdate, nowdate

from coach_works import api
from coach_works.assistant.tools import Tool, money_hidden, register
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


def late_jobs(company: str | None = None) -> dict:
	if not _can_read("Coach Job"):
		return NOT_PERMITTED
	company = company or None
	open_jobs = frappe.get_list(
		"Coach Job",
		filters=api.with_company({"status": "Open"}, company),
		fields=["name", "title", "customer", "customer_vehicle", "stage", "promised_date", "company"],
		limit_page_length=0,
	)
	for job in open_jobs:
		job.vehicle = job.customer_vehicle
	companies = {job.name: job.company for job in open_jobs}
	late = api.late_jobs(open_jobs=open_jobs, today=getdate(nowdate()))
	for row in late:
		row["company"] = companies.get(row["name"])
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
