"""Who may see which Job Card: a Coach Worker sees the cards they worked on, the open rework of
operations they worked on, and the open cards of their own company at their place."""

import frappe

BROADER_ROLES = {"Coach Supervisor", "Coach Office", "Coach Manager", "System Manager"}


def _is_worker_only(user: str) -> bool:
	if user == "Administrator":
		return False
	roles = set(frappe.get_roles(user))
	return "Coach Worker" in roles and not roles & BROADER_ROLES


def _employees_of(user: str) -> list[str]:
	return frappe.get_all("Employee", filters={"user_id": user}, pluck="name")


def worker_place_and_company(user: str) -> tuple[str | None, str | None]:
	"""(Workstation set as the workplace, company) of the user's Employee that has a workplace."""
	for employee in _employees_of(user):
		place, company = frappe.db.get_value("Employee", employee, ["coach_workstation", "company"])
		if place:
			return place, company
	return None, None


def worker_place(user: str) -> str | None:
	"""The Workstation set as the workplace on the user's Employee."""
	return worker_place_and_company(user)[0]


def job_card_query(user: str | None = None) -> str | None:
	"""SQL condition for Job Card lists. Time logs and the card's `employee` table are both
	rows of Job Card Time Log, so one look-up covers both."""
	user = user or frappe.session.user
	if not _is_worker_only(user):
		return None
	employees = _employees_of(user)
	if not employees:
		return "1=0"
	names = ", ".join(frappe.db.escape(e) for e in employees)
	condition = (
		"`tabJob Card`.`name` in (select `parent` from `tabJob Card Time Log` "
		f"where `parenttype` = 'Job Card' and `employee` in ({names}))"
	)
	# the open rework of an operation they did on the job, also when it is not at their place
	condition = (
		f"({condition} or (`tabJob Card`.`is_corrective_job_card` = 1 and `tabJob Card`.`docstatus` = 0 "
		"and exists (select 1 from `tabJob Card` worked "
		"join `tabJob Card Time Log` worked_log on worked_log.`parent` = worked.`name` "
		"where worked_log.`parenttype` = 'Job Card' "
		"and worked.`coach_job` = `tabJob Card`.`coach_job` "
		"and worked.`operation` = `tabJob Card`.`operation` "
		f"and worked_log.`employee` in ({names}))))"
	)
	place, company = worker_place_and_company(user)
	if place and company:
		condition = (
			f"({condition} or (`tabJob Card`.`workstation` = {frappe.db.escape(place)} "
			f"and `tabJob Card`.`company` = {frappe.db.escape(company)} "
			"and `tabJob Card`.`docstatus` = 0))"
		)
	return condition


def job_card_has_permission(doc, ptype=None, user=None, **kwargs) -> bool:
	user = user or frappe.session.user
	if not _is_worker_only(user):
		return True
	employees = set(_employees_of(user))
	if not employees:
		return False
	place, company = worker_place_and_company(user)
	if (
		place
		and company
		and doc.get("workstation") == place
		and doc.get("company") == company
		and doc.docstatus == 0
	):
		# an open card of their company at the worker's place, including their first log on a card
		# with no rows yet
		return True
	if doc.is_new():
		return False
	rows = list(doc.get("time_logs") or []) + list(doc.get("employee") or [])
	if any(row.get("employee") in employees for row in rows):
		return True
	if doc.docstatus == 0 and doc.get("is_corrective_job_card") and _worked_on_operation(doc, employees):
		return True
	return bool(
		frappe.db.exists(
			"Job Card Time Log",
			{"parent": doc.name, "parenttype": "Job Card", "employee": ["in", list(employees)]},
		)
	)


def _worked_on_operation(doc, employees: set) -> bool:
	"""Did one of these employees log time on the rework card's operation on its job?"""
	if not doc.get("coach_job"):
		return False
	cards = frappe.get_all(
		"Job Card", filters={"coach_job": doc.coach_job, "operation": doc.operation}, pluck="name"
	)
	return bool(
		cards
		and frappe.db.exists(
			"Job Card Time Log",
			{"parent": ["in", cards], "parenttype": "Job Card", "employee": ["in", list(employees)]},
		)
	)
