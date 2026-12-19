"""Jobs In Progress: open jobs from the order to Ready, latest promised date last, with days late."""

import frappe
from frappe import _
from frappe.utils import date_diff, getdate, today

IN_PROGRESS = ("Ordered", "In Work", "Quality Check", "Ready")


def execute(filters=None):
	filters = frappe._dict(filters or {})
	return get_columns(), get_data(filters)


def get_columns() -> list[dict]:
	return [
		{"fieldname": "name", "label": _("Job"), "fieldtype": "Link", "options": "Coach Job", "width": 130},
		{"fieldname": "title", "label": _("Title"), "fieldtype": "Data", "width": 220},
		{"fieldname": "job_type", "label": _("Job Type"), "fieldtype": "Data", "width": 120},
		{
			"fieldname": "stage",
			"label": _("Stage"),
			"fieldtype": "Link",
			"options": "Work Stage",
			"width": 120,
		},
		{
			"fieldname": "supervisor",
			"label": _("Supervisor"),
			"fieldtype": "Link",
			"options": "Employee",
			"width": 120,
		},
		{"fieldname": "supervisor_name", "label": _("Supervisor Name"), "fieldtype": "Data", "width": 150},
		{"fieldname": "priority", "label": _("Priority"), "fieldtype": "Data", "width": 90},
		{"fieldname": "promised_date", "label": _("Promised Date"), "fieldtype": "Date", "width": 110},
		{"fieldname": "days_late", "label": _("Days Late"), "fieldtype": "Int", "width": 90},
	]


def get_data(filters) -> list[dict]:
	stages = [filters.stage] if filters.get("stage") in IN_PROGRESS else list(IN_PROGRESS)
	job_filters = {"status": "Open", "stage": ["in", stages]}
	for field in ("supervisor", "priority"):
		if filters.get(field):
			job_filters[field] = filters.get(field)
	jobs = frappe.get_list(
		"Coach Job",
		filters=job_filters,
		fields=["name", "title", "job_type", "stage", "supervisor", "priority", "promised_date"],
		order_by="promised_date asc",
		limit_page_length=0,
	)
	return add_people_and_lateness(jobs)


def add_people_and_lateness(jobs: list) -> list:
	"""Supervisor names, and days past the promised date (0 when not late or no date)."""
	supervisors = {job.supervisor for job in jobs if job.supervisor}
	names = {}
	if supervisors:
		# the user may read the jobs (get_list above); only the names are read
		names = dict(
			frappe.get_all(
				"Employee",
				filters={"name": ["in", list(supervisors)]},
				fields=["name", "employee_name"],
				as_list=True,
			)
		)
	now = getdate(today())
	for job in jobs:
		job.supervisor_name = names.get(job.supervisor) if job.supervisor else None
		job.days_late = max(date_diff(now, job.promised_date), 0) if job.promised_date else 0
	# jobs without a promised date go last
	jobs.sort(
		key=lambda job: (not job.promised_date, getdate(job.promised_date) if job.promised_date else now)
	)
	return jobs
