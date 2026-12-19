"""Ready for Delivery: jobs that passed Quality Check (stage Ready), with what the customer still owes."""

import frappe
from frappe import _

from coach_works.job_work.report.jobs_in_progress.jobs_in_progress import add_people_and_lateness


def execute(filters=None):
	filters = frappe._dict(filters or {})
	return get_columns(), get_data(filters)


def get_columns() -> list[dict]:
	return [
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


def get_data(filters) -> list[dict]:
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
			"advance_received",
			"balance_due",
		],
		order_by="promised_date asc",
		limit_page_length=0,
	)
	return add_people_and_lateness(jobs)
