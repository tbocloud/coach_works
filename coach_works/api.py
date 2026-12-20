"""Numbers for the Coach Works dashboard page, in one read-only round trip.

Everything is read with `frappe.get_list`, so each user sees only what their role may read: a
Coach Supervisor gets no order, invoice or payment figures, and only a Coach Manager gets the margin.
"""

import frappe
from frappe.utils import flt, get_first_day, getdate, nowdate

from coach_works.services.quality import READY_STAGE

ADVANCE_SHARE = 0.6  # the 60% advance of the Coach Works 60-20-20 payment terms
MARGIN_ROLE = "Coach Manager"
WARRANTY = "Warranty Service"


@frappe.whitelist()
def get_dashboard_data() -> dict:
	frappe.has_permission("Coach Job", "read", throw=True)
	today = getdate(nowdate())
	month_start = get_first_day(today)

	open_jobs = frappe.get_list(
		"Coach Job",
		filters={"status": "Open"},
		fields=[
			"name",
			"title",
			"customer",
			"customer_vehicle",
			"stage",
			"promised_date",
			"sales_order",
			"advance_received",
		],
		limit_page_length=0,
	)
	vehicles = vehicle_details({job.customer_vehicle for job in open_jobs if job.customer_vehicle})
	for job in open_jobs:
		job.vehicle = vehicles.get(job.customer_vehicle, {}).get("title") or job.customer_vehicle

	return {
		"stages": stage_counts(open_jobs),
		"late": late_jobs(open_jobs, today),
		"advance_pending": advance_pending(open_jobs),
		"to_collect": unpaid_invoices(today),
		"this_month": this_month(month_start, today),
		"margin_this_month": margin_this_month(month_start, today),
		"by_vehicle_type": by_vehicle_type(),
		"ready_stage": READY_STAGE,
	}


def stage_counts(open_jobs: list) -> list[dict]:
	"""Every open stage in order, with its colour and the open jobs in it."""
	stages = frappe.get_list(
		"Work Stage",
		filters={"job_status": "Open"},
		fields=["name", "color"],
		order_by="sequence asc",
		limit_page_length=0,
	)
	counts = {}
	for job in open_jobs:
		counts[job.stage] = counts.get(job.stage, 0) + 1
	return [{"stage": s.name, "color": s.color, "count": counts.get(s.name, 0)} for s in stages]


def late_jobs(open_jobs: list, today) -> list[dict]:
	"""Open jobs past their promised date, the latest first."""
	late = [
		{
			"name": job.name,
			"title": job.title,
			"customer": job.customer,
			"vehicle": job.vehicle,
			"stage": job.stage,
			"promised_date": str(job.promised_date),
			"days_late": (today - getdate(job.promised_date)).days,
		}
		for job in open_jobs
		if job.promised_date and getdate(job.promised_date) < today
	]
	late.sort(key=lambda row: row["days_late"], reverse=True)
	return late


def advance_pending(open_jobs: list) -> list[dict]:
	"""Submitted job orders whose payments so far are below the 60% advance.

	Empty for a user who cannot read Sales Orders (a Coach Supervisor). The amounts (total,
	received, advance_due, short_by) are left out for a user who cannot read invoices and payments.
	"""
	jobs = {job.sales_order: job for job in open_jobs if job.sales_order}
	if not jobs or not frappe.has_permission("Sales Order", "read"):
		return []
	show_money = False
	if frappe.has_permission("Sales Invoice", "read") and frappe.has_permission("Payment Entry", "read"):
		show_money = True
	orders = frappe.get_list(
		"Sales Order",
		filters={"name": ("in", list(jobs)), "docstatus": 1, "status": ("not in", ("Closed", "Completed"))},
		fields=["name", "customer", "grand_total", "rounded_total", "advance_paid"],
		limit_page_length=0,
	)
	pending = []
	for order in orders:
		job = jobs[order.name]
		total = flt(order.rounded_total or order.grand_total)
		# the job's figure also counts payments made against its invoices
		received = max(flt(order.advance_paid), flt(job.advance_received))
		due = flt(total * ADVANCE_SHARE, 2)
		if flt(received, 2) < due:
			row = {
				"sales_order": order.name,
				"coach_job": job.name,
				"customer": order.customer,
				"vehicle": job.vehicle,
			}
			if show_money:
				row.update(
					total=total,
					received=flt(received, 2),
					advance_due=due,
					short_by=flt(due - received, 2),
				)
			pending.append((flt(due - received, 2), row))
	pending.sort(key=lambda pair: pair[0], reverse=True)
	return [row for _short_by, row in pending]


def unpaid_invoices(today) -> list[dict]:
	"""Submitted job invoices with money still owed, the oldest due first."""
	if not frappe.has_permission("Sales Invoice", "read"):
		return []
	rows = frappe.get_list(
		"Sales Invoice",
		filters={"docstatus": 1, "outstanding_amount": (">", 0), "coach_job": ("is", "set")},
		fields=["name", "customer", "coach_job", "outstanding_amount", "due_date"],
		order_by="due_date asc",
		limit_page_length=0,
	)
	return [
		{
			"name": row.name,
			"customer": row.customer,
			"coach_job": row.coach_job,
			"outstanding": flt(row.outstanding_amount, 2),
			"due_date": str(row.due_date) if row.due_date else None,
			"days_overdue": max((today - getdate(row.due_date)).days, 0) if row.due_date else 0,
		}
		for row in rows
	]


def this_month(month_start, today) -> dict:
	"""New and delivered jobs, and job invoices and job payments, from the 1st of the month.

	invoiced and received are None for a user who cannot read invoices or payments.
	"""
	between = ("between", (month_start, today))
	new_jobs = frappe.get_list(
		"Coach Job",
		filters={"creation": (">=", month_start)},
		pluck="name",
		limit_page_length=0,
	)
	delivered = frappe.get_list(
		"Coach Job",
		filters={"delivered_on": between},
		pluck="name",
		limit_page_length=0,
	)

	invoiced = received = None
	if frappe.has_permission("Sales Invoice", "read"):
		invoiced = flt(
			sum(
				flt(v)
				for v in frappe.get_list(
					"Sales Invoice",
					filters={"docstatus": 1, "posting_date": between, "coach_job": ("is", "set")},
					pluck="base_grand_total",
					limit_page_length=0,
				)
			),
			2,
		)
	if frappe.has_permission("Payment Entry", "read"):
		received = flt(
			sum(
				flt(v)
				for v in frappe.get_list(
					"Payment Entry",
					filters={
						"docstatus": 1,
						"posting_date": between,
						"payment_type": "Receive",
						"party_type": "Customer",
						"coach_job": ("is", "set"),
					},
					pluck="base_received_amount",
					limit_page_length=0,
				)
			),
			2,
		)
	return {
		"from_date": str(month_start),
		"new_jobs": len(new_jobs),
		"delivered": len(delivered),
		"invoiced": invoiced,
		"received": received,
	}


def margin_this_month(month_start, today) -> float | None:
	"""Margin at delivery of the jobs delivered this month; None for anyone but a Coach Manager.

	Revenue (invoices before GST) less actual cost (material, labour, subcontract), worked out the
	same way as the Job Profitability report. Warranty jobs are left out: they have no revenue.
	"""
	if MARGIN_ROLE not in frappe.get_roles():
		return None
	from coach_works.job_work.report.job_profitability.job_profitability import (
		labour_cost,
		material_cost,
		revenue_of,
		subcontract_cost,
	)

	jobs = frappe.get_list(
		"Coach Job",
		filters={"delivered_on": ("between", (month_start, today)), "job_type": ("!=", WARRANTY)},
		pluck="name",
		limit_page_length=0,
	)
	if not jobs:
		return 0.0
	revenue = sum(revenue_of(jobs).values())
	cost = sum(
		sum(costs.values()) for costs in (material_cost(jobs), labour_cost(jobs), subcontract_cost(jobs))
	)
	return flt(revenue - cost, 2)


def vehicle_details(names: set) -> dict:
	if not names or not frappe.has_permission("Customer Vehicle", "read"):
		return {}
	rows = frappe.get_list(
		"Customer Vehicle",
		filters={"name": ("in", list(names))},
		fields=["name", "title", "vehicle_type"],
		limit_page_length=0,
	)
	return {row.name: row for row in rows}


def by_vehicle_type() -> list[dict]:
	"""Per vehicle type: open jobs and delivered jobs."""
	jobs = frappe.get_list(
		"Coach Job",
		filters={"status": ("in", ("Open", "Closed")), "customer_vehicle": ("is", "set")},
		fields=["customer_vehicle", "status"],
		limit_page_length=0,
	)
	vehicles = vehicle_details({job.customer_vehicle for job in jobs})
	table = {}
	for job in jobs:
		vehicle_type = vehicles.get(job.customer_vehicle, {}).get("vehicle_type") or ""
		row = table.setdefault(vehicle_type, {"vehicle_type": vehicle_type, "open": 0, "delivered": 0})
		row["open" if job.status == "Open" else "delivered"] += 1
	return sorted(table.values(), key=lambda row: (-row["open"], row["vehicle_type"]))
