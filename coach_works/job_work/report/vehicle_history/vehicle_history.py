"""Vehicle History: every job on one vehicle, and per operation who did the work and who supervised it."""

import frappe
from frappe import _
from frappe.utils import flt, getdate


def execute(filters=None):
	filters = frappe._dict(filters or {})
	return get_columns(), get_data(filters)


def get_columns() -> list[dict]:
	return [
		{
			"fieldname": "coach_job",
			"label": _("Job"),
			"fieldtype": "Link",
			"options": "Coach Job",
			"width": 130,
		},
		{"fieldname": "job_type", "label": _("Job Type"), "fieldtype": "Data", "width": 130},
		{
			"fieldname": "stage",
			"label": _("Stage"),
			"fieldtype": "Link",
			"options": "Work Stage",
			"width": 110,
		},
		{"fieldname": "job_date", "label": _("Job Date"), "fieldtype": "Date", "width": 100},
		{"fieldname": "delivered_on", "label": _("Delivered On"), "fieldtype": "Date", "width": 110},
		{
			"fieldname": "operation",
			"label": _("Operation"),
			"fieldtype": "Link",
			"options": "Operation",
			"width": 130,
		},
		{"fieldname": "workers", "label": _("Workers"), "fieldtype": "Data", "width": 200},
		{"fieldname": "supervisor", "label": _("Supervisor"), "fieldtype": "Data", "width": 150},
		{"fieldname": "hours", "label": _("Hours"), "fieldtype": "Float", "precision": 2, "width": 80},
		{"fieldname": "work_from", "label": _("From"), "fieldtype": "Date", "width": 100},
		{"fieldname": "work_to", "label": _("To"), "fieldtype": "Date", "width": 100},
	]


def get_data(filters) -> list[dict]:
	if not filters.get("customer_vehicle"):
		return []
	jobs = frappe.get_list(
		"Coach Job",
		filters={"customer_vehicle": filters.customer_vehicle},
		fields=["name", "job_type", "stage", "creation", "delivered_on", "supervisor"],
		order_by="creation asc",
		limit_page_length=0,
	)
	if not jobs:
		return []

	# the user may read these jobs (get_list above): their Job Cards and time logs are read with get_all
	cards = frappe.get_all(
		"Job Card",
		filters={"coach_job": ["in", [job.name for job in jobs]], "docstatus": ["<", 2]},
		fields=["name", "coach_job", "operation", "coach_supervisor", "sequence_id"],
		order_by="creation asc",
	)
	logs = {}
	if cards:
		for log in frappe.get_all(
			"Job Card Time Log",
			filters={"parenttype": "Job Card", "parent": ["in", [card.name for card in cards]]},
			fields=["parent", "employee", "from_time", "to_time", "time_in_mins"],
			order_by="from_time asc",
		):
			logs.setdefault(log.parent, []).append(log)

	people = {job.supervisor for job in jobs if job.supervisor}
	people |= {card.coach_supervisor for card in cards if card.coach_supervisor}
	people |= {log.employee for rows in logs.values() for log in rows if log.employee}
	names = {}
	if people:
		names = dict(
			frappe.get_all(
				"Employee",
				filters={"name": ["in", list(people)]},
				fields=["name", "employee_name"],
				as_list=True,
			)
		)

	data = []
	for job in jobs:
		base = {
			"coach_job": job.name,
			"job_type": job.job_type,
			"stage": job.stage,
			"job_date": getdate(job.creation),
			"delivered_on": job.delivered_on,
		}
		operations = {}
		for card in cards:
			if card.coach_job != job.name:
				continue
			row = operations.get(card.operation)
			if not row:
				row = operations[card.operation] = {
					**base,
					"operation": card.operation,
					"worker_ids": [],
					"supervisor_ids": [],
					"minutes": 0.0,
					"work_from": None,
					"work_to": None,
				}
			supervisor = card.coach_supervisor or job.supervisor
			if supervisor and supervisor not in row["supervisor_ids"]:
				row["supervisor_ids"].append(supervisor)
			for log in logs.get(card.name, []):
				if log.employee and log.employee not in row["worker_ids"]:
					row["worker_ids"].append(log.employee)
				row["minutes"] += flt(log.time_in_mins)
				if log.from_time and (not row["work_from"] or getdate(log.from_time) < row["work_from"]):
					row["work_from"] = getdate(log.from_time)
				if log.to_time and (not row["work_to"] or getdate(log.to_time) > row["work_to"]):
					row["work_to"] = getdate(log.to_time)
		if not operations:
			supervisor = names.get(job.supervisor, job.supervisor) if job.supervisor else None
			data.append({**base, "operation": None, "workers": None, "supervisor": supervisor, "hours": 0})
			continue
		for row in operations.values():
			data.append(
				{
					**{
						key: value
						for key, value in row.items()
						if key not in ("worker_ids", "supervisor_ids", "minutes")
					},
					"workers": ", ".join(names.get(e, e) for e in row["worker_ids"]),
					"supervisor": ", ".join(names.get(e, e) for e in row["supervisor_ids"]),
					"hours": flt(row["minutes"] / 60, 2),
				}
			)
	return data
