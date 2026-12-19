"""Ready for Delivery: jobs that passed Quality Check (stage Ready), with what the customer still owes."""

import frappe
from frappe import _

from coach_works.job_work.report.jobs_in_progress.jobs_in_progress import add_people_and_lateness

MONEY_FIELDS = ("advance_received", "balance_due")


def execute(filters=None):
	filters = frappe._dict(filters or {})
	show_money = can_see_money()
	return get_columns(show_money), get_data(filters, show_money)


def can_see_money() -> bool:
	"""What the customer paid and owes is permlevel 1 on Coach Job (not for a Coach Supervisor)."""
	return 1 in frappe.get_meta("Coach Job").get_permlevel_access("read")


def get_columns(show_money: bool = True) -> list[dict]:
	columns = [
		{"fieldname": "name", "label": _("Job"), "fieldtype": "Link", "options": "Coach Job", "width": 130},
		{"fieldname": "title", "label": _("Title"), "fieldtype": "Data", "width": 220},
		{
			"fieldname": "customer",
			"label": _("Customer"),
			"fieldtype": "Link",
			"options": "Customer",
			"width": 160,
		},
		{"fieldname": "job_type", "label": _("Job Type"), "fieldtype": "Data", "width": 120},
		{
			"fieldname": "supervisor",
			"label": _("Supervisor"),
			"fieldtype": "Link",
			"options": "Employee",
			"width": 120,
		},
		{"fieldname": "supervisor_name", "label": _("Supervisor Name"), "fieldtype": "Data", "width": 150},
		{"fieldname": "promised_date", "label": _("Promised Date"), "fieldtype": "Date", "width": 110},
		{"fieldname": "days_late", "label": _("Days Late"), "fieldtype": "Int", "width": 90},
		{"fieldname": "advance_received", "label": _("Received"), "fieldtype": "Currency", "width": 120},
		{"fieldname": "balance_due", "label": _("Balance Due"), "fieldtype": "Currency", "width": 120},
	]
	return [c for c in columns if show_money or c["fieldname"] not in MONEY_FIELDS]


def get_data(filters, show_money: bool = True) -> list[dict]:
	job_filters = {"status": "Open", "stage": "Ready"}
	if filters.get("customer"):
		job_filters["customer"] = filters.customer
	jobs = frappe.get_list(
		"Coach Job",
		filters=job_filters,
		fields=[
			"name",
			"title",
			"customer",
			"job_type",
			"supervisor",
			"promised_date",
			*(MONEY_FIELDS if show_money else ()),
		],
		order_by="promised_date asc",
		limit_page_length=0,
	)
	return add_people_and_lateness(jobs)
