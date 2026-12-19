"""Worker Quality: per worker, and per supervisor, the work done and the problems traced back to it.

- jobs and hours: from the time logged on the jobs' Job Cards (a supervisor: all the time on the
  Job Cards they supervise);
- QC NOT OK points: NOT OK readings of submitted Quality Inspections that name them (the
  readings keep the names, `quality.people_of`: "A, B (Supervisor: C)");
- warranty issues: problem rows of Warranty Service jobs traced to them (Coach Job Issue);
- repeat issues: the operations with more than one of those points and issues.

People are matched to Employees by name, as the readings and issue rows store names.
"""

from collections import Counter

import frappe
from frappe import _
from frappe.query_builder.functions import Coalesce
from frappe.utils import add_days, flt, getdate

WARRANTY = "Warranty Service"
NOT_OK = "Rejected"
WORKER = "Worker"
SUPERVISOR = "Supervisor"


def execute(filters=None):
	filters = frappe._dict(filters or {})
	frappe.has_permission("Coach Job", "read", throw=True)
	return get_columns(), get_data(filters)


def get_columns() -> list[dict]:
	return [
		{
			"fieldname": "employee",
			"label": _("Employee"),
			"fieldtype": "Link",
			"options": "Employee",
			"width": 130,
		},
		{"fieldname": "employee_name", "label": _("Name"), "fieldtype": "Data", "width": 170},
		{"fieldname": "role", "label": _("As"), "fieldtype": "Data", "width": 100},
		{"fieldname": "jobs", "label": _("Jobs"), "fieldtype": "Int", "width": 70},
		{"fieldname": "hours", "label": _("Hours"), "fieldtype": "Float", "precision": 2, "width": 80},
		{"fieldname": "qc_not_ok", "label": _("QC NOT OK Points"), "fieldtype": "Int", "width": 130},
		{"fieldname": "warranty_issues", "label": _("Warranty Issues"), "fieldtype": "Int", "width": 120},
		{
			"fieldname": "repeat_issues",
			"label": _("Repeat Issues by Operation"),
			"fieldtype": "Data",
			"width": 220,
		},
	]


class People:
	"""Rows by (employee, role); a name that matches no Employee keeps a row of its own."""

	def __init__(self):
		self.by_name = {}
		self.names = {}
		# permission on Coach Job was checked; names only
		for row in frappe.get_all("Employee", fields=["name", "employee_name"], order_by="creation asc"):
			self.names[row.name] = row.employee_name or row.name
			self.by_name.setdefault(row.employee_name or row.name, row.name)
		self.rows = {}

	def row(self, employee: str | None, role: str, name: str | None = None):
		key = (employee or f"name:{name}", role)
		if key not in self.rows:
			self.rows[key] = frappe._dict(
				employee=employee,
				employee_name=self.names.get(employee, employee) if employee else name,
				role=role,
				job_set=set(),
				minutes=0.0,
				qc_not_ok=0,
				warranty_issues=0,
				operations=Counter(),
			)
		return self.rows[key]

	def by_text(self, name: str, role: str):
		return self.row(self.by_name.get(name), role, name)


def split_people(text: str | None) -> tuple[list[str], list[str]]:
	"""'A, B (Supervisor: C)' -> (['A', 'B'], ['C']); 'Supervisor: C' -> ([], ['C'])."""
	text = (text or "").strip()
	workers, supervisors = text, ""
	if text.endswith(")") and " (" in text:
		workers, _sep, inside = text[:-1].rpartition(" (")
		supervisors = inside.partition(": ")[2]
	elif ": " in text:
		workers, supervisors = "", text.partition(": ")[2]
	return names_in(workers), names_in(supervisors)


def names_in(text: str | None) -> list[str]:
	return [name.strip() for name in (text or "").split(",") if name.strip()]


def get_data(filters) -> list[dict]:
	people = People()
	add_work(people, filters)
	add_qc_points(people, filters)
	add_warranty_issues(people, filters)

	data = []
	for row in people.rows.values():
		if filters.get("employee") and row.employee != filters.employee:
			continue
		repeats = sorted((op, n) for op, n in row.operations.items() if n > 1)
		data.append(
			{
				"employee": row.employee,
				"employee_name": row.employee_name,
				"role": row.role,
				"jobs": len(row.job_set),
				"hours": flt(row.minutes / 60, 2),
				"qc_not_ok": row.qc_not_ok,
				"warranty_issues": row.warranty_issues,
				"repeat_issues": ", ".join(f"{op} ({n})" for op, n in repeats),
			}
		)
	data.sort(key=lambda row: (row["employee_name"] or "", row["role"]))
	return data


def _date_range(query, field, filters):
	if filters.get("from_date"):
		query = query.where(field >= getdate(filters.from_date))
	if filters.get("to_date"):
		# datetimes: the whole of the last day counts
		query = query.where(field < add_days(getdate(filters.to_date), 1))
	return query


def add_work(people: People, filters) -> None:
	card = frappe.qb.DocType("Job Card")
	log = frappe.qb.DocType("Job Card Time Log")
	query = (
		frappe.qb.from_(log)
		.join(card)
		.on(card.name == log.parent)
		.select(card.coach_job, card.coach_supervisor, log.employee, log.time_in_mins)
		.where((log.parenttype == "Job Card") & (card.docstatus < 2) & (Coalesce(card.coach_job, "") != ""))
	)
	query = _date_range(query, log.from_time, filters)
	if filters.get("supervisor"):
		query = query.where(card.coach_supervisor == filters.supervisor)
	for entry in query.run(as_dict=True):
		minutes = flt(entry.time_in_mins)
		if entry.employee:
			row = people.row(entry.employee, WORKER)
			row.job_set.add(entry.coach_job)
			row.minutes += minutes
		if entry.coach_supervisor:
			row = people.row(entry.coach_supervisor, SUPERVISOR)
			row.job_set.add(entry.coach_job)
			row.minutes += minutes


def add_qc_points(people: People, filters) -> None:
	inspection = frappe.qb.DocType("Quality Inspection")
	reading = frappe.qb.DocType("Quality Inspection Reading")
	job = frappe.qb.DocType("Coach Job")
	query = (
		frappe.qb.from_(reading)
		.join(inspection)
		.on(inspection.name == reading.parent)
		.join(job)
		.on(job.name == inspection.coach_job)
		.select(reading.responsible_employees, reading.responsible_operation)
		.where(
			(reading.parenttype == "Quality Inspection")
			& (inspection.docstatus == 1)
			& (reading.status == NOT_OK)
			& (Coalesce(reading.responsible_employees, "") != "")
		)
	)
	query = _date_range(query, inspection.report_date, filters)
	if filters.get("supervisor"):
		query = query.where(job.supervisor == filters.supervisor)
	for point in query.run(as_dict=True):
		workers, supervisors = split_people(point.responsible_employees)
		for role, names in ((WORKER, workers), (SUPERVISOR, supervisors)):
			for name in names:
				row = people.by_text(name, role)
				row.qc_not_ok += 1
				if point.responsible_operation:
					row.operations[point.responsible_operation] += 1


def add_warranty_issues(people: People, filters) -> None:
	issue = frappe.qb.DocType("Coach Job Issue")
	job = frappe.qb.DocType("Coach Job")
	query = (
		frappe.qb.from_(issue)
		.join(job)
		.on(job.name == issue.parent)
		.select(issue.original_workers, issue.original_supervisor, issue.problem_area)
		.where(
			(issue.parenttype == "Coach Job")
			& (job.job_type == WARRANTY)
			& (Coalesce(job.status, "") != "Cancelled")
		)
	)
	query = _date_range(query, job.creation, filters)
	if filters.get("supervisor"):
		query = query.where(issue.original_supervisor == filters.supervisor)
	for entry in query.run(as_dict=True):
		rows = [people.by_text(name, WORKER) for name in names_in(entry.original_workers)]
		if entry.original_supervisor:
			rows.append(people.row(entry.original_supervisor, SUPERVISOR))
		for row in rows:
			row.warranty_issues += 1
			if entry.problem_area:
				row.operations[entry.problem_area] += 1
