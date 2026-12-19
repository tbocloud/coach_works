"""Who may see which Job Card: a Coach Worker sees only the cards they worked on."""

import frappe

BROADER_ROLES = {"Coach Supervisor", "Coach Office", "Coach Manager", "System Manager"}


def _is_worker_only(user: str) -> bool:
	if user == "Administrator":
		return False
	roles = set(frappe.get_roles(user))
	return "Coach Worker" in roles and not roles & BROADER_ROLES


def _employees_of(user: str) -> list[str]:
	return frappe.get_all("Employee", filters={"user_id": user}, pluck="name")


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
	return (
		"`tabJob Card`.`name` in (select `parent` from `tabJob Card Time Log` "
		f"where `parenttype` = 'Job Card' and `employee` in ({names}))"
	)


def job_card_has_permission(doc, ptype=None, user=None, **kwargs) -> bool:
	user = user or frappe.session.user
	if not _is_worker_only(user):
		return True
	employees = set(_employees_of(user))
	if not employees:
		return False
	if doc.is_new():
		# a worker's first log on a card: the card has no rows yet, so they cannot be matched.
		# Left open on purpose; how a worker's work is tagged is decided in the app project.
		return True
	rows = list(doc.get("time_logs") or []) + list(doc.get("employee") or [])
	if any(row.get("employee") in employees for row in rows):
		return True
	return bool(
		frappe.db.exists(
			"Job Card Time Log",
			{"parent": doc.name, "parenttype": "Job Card", "employee": ["in", list(employees)]},
		)
	)
