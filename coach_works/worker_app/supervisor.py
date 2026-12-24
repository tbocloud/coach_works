"""The supervisor API: the cards of a supervisor's jobs by place, and logging work for a worker.

Every call runs as the logged-in user: Job Cards are read with `frappe.get_list` and written with
`Job Card.save()`, so `job_card_validate` (events.py) decides which workers a supervisor may log for.
Nothing here returns a price, cost, rate or amount.
"""

import frappe
from erpnext.manufacturing.doctype.job_card.job_card import OverlapError
from frappe import _
from frappe.utils import add_days, get_datetime, getdate, now_datetime

from coach_works.events import _work_done_options
from coach_works.worker_app.api import (
	CARD_FIELDS,
	CLOSED_STATUSES,
	_open_card,
	_vehicles,
	blocked_by,
	card_view,
	lock_employee,
	running_logs,
)
from coach_works.worker_app.auth import app_role, employee_of
from coach_works.worker_app.queue import once, site_time

ALL_CARDS_ROLES = {"Coach Manager", "System Manager"}
REFUSED_DAYS = 7
# the actions the phone queues: their refusal comes later, when the person may have walked away.
# The others need the network and show their refusal on the screen at once.
QUEUED_ACTIONS = ("start", "stop", "log", "photo")


def _supervisor() -> tuple[str, str]:
	"""(user, employee) of a supervisor of the app; anyone else is refused."""
	user = frappe.session.user
	employee = employee_of(user)
	if app_role(user) != "supervisor" or not employee:
		frappe.throw(_("Only a supervisor can do this."), frappe.PermissionError)
	return user, employee


def scope_filters(employee: str) -> dict:
	"""The Job Card filters of this supervisor's scope: open (docstatus 0) cards of their company,
	and for anyone but a manager only the cards of their own jobs."""
	filters = {"docstatus": 0, "company": frappe.db.get_value("Employee", employee, "company")}
	if not set(frappe.get_roles(frappe.session.user)) & ALL_CARDS_ROLES:
		filters["coach_supervisor"] = employee
	return filters


def _names(employees) -> dict:
	"""employee -> employee_name."""
	employees = list({employee for employee in employees if employee})
	if not employees:
		return {}
	return dict(
		frappe.get_all(
			"Employee",
			filters={"name": ["in", employees]},
			fields=["name", "employee_name"],
			as_list=True,
		)
	)


def _card_logs(job_cards: list[str]) -> dict[str, list]:
	"""Every time-log row of these cards, by card, oldest first."""
	by_card: dict[str, list] = {name: [] for name in job_cards}
	if not job_cards:
		return by_card
	for row in frappe.get_all(
		"Job Card Time Log",
		filters={"parenttype": "Job Card", "parent": ["in", job_cards]},
		fields=["parent", "employee", "from_time", "to_time", "work_done", "logged_by"],
		order_by="from_time asc",
	):
		by_card[row.parent].append(row)
	return by_card


@frappe.whitelist(methods=["POST"])
def supervisor_cards() -> dict:
	"""The open cards of the supervisor's jobs by place, who is on them, the workers the supervisor
	may log for, and the refused actions the phone had queued (last 7 days) on these cards. Only the cards
	and workers of the supervisor's own company (their Employee's company) are listed."""
	_user, employee = _supervisor()
	company = frappe.db.get_value("Employee", employee, "company")
	filters = {**scope_filters(employee), "status": ["not in", CLOSED_STATUSES]}
	cards = frappe.get_list(
		"Job Card",
		filters=filters,
		fields=CARD_FIELDS,
		order_by="modified desc",
		limit_page_length=0,
	)
	names = [card.name for card in cards]
	logs = _card_logs(names)
	people = _names(row.employee for rows in logs.values() for row in rows)
	vehicles = _vehicles([card.coach_job for card in cards if card.coach_job])
	orders: dict = {}
	options: dict = {}
	day_start = get_datetime(getdate(now_datetime()))

	places: dict[str, list] = {}
	for card in cards:
		rows = logs[card.name]
		view = card_view(card, rows, vehicles, orders, options)
		view["running"] = [
			{
				"employee": row.employee,
				"employee_name": people.get(row.employee),
				"since": str(get_datetime(row.from_time)),
			}
			for row in rows
			if row.from_time and not row.to_time
		]
		view["today"] = [
			{
				"employee_name": people.get(row.employee),
				"from_time": str(get_datetime(row.from_time)),
				"to_time": str(get_datetime(row.to_time)),
				"work_done": row.work_done,
				"logged_by": row.logged_by,
			}
			for row in rows
			if row.from_time and row.to_time and get_datetime(row.to_time) > day_start
		]
		places.setdefault(card.workstation or "", []).append(view)

	workers = frappe.get_list(
		"Employee",
		filters={"status": "Active", "is_coach_worker": 1, "supervisor_may_log": 1, "company": company},
		fields=["name", "employee_name"],
		order_by="employee_name asc",
		limit_page_length=0,
	)

	refused = []
	if names:
		refused = frappe.get_list(
			"Worker App Action",
			filters={
				"status": "refused",
				"action": ["in", QUEUED_ACTIONS],
				"job_card": ["in", names],
				"creation": [">=", add_days(now_datetime(), -REFUSED_DAYS)],
			},
			fields=["client_id", "employee", "action", "job_card", "reason", "creation"],
			order_by="creation desc",
			limit_page_length=0,
		)
		action_people = _names(row.employee for row in refused)
		refused = [
			{
				"client_id": row.client_id,
				"employee_name": action_people.get(row.employee),
				"action": row.action,
				"job_card": row.job_card,
				"reason": row.reason,
				"creation": str(row.creation),
			}
			for row in refused
		]

	return {
		"places": [
			{"workstation": workstation, "cards": places[workstation]} for workstation in sorted(places)
		],
		"workers": [{"employee": row.name, "employee_name": row.employee_name} for row in workers],
		"refused": refused,
	}


@frappe.whitelist(methods=["POST"])
def log_for(
	job_card: str,
	employee: str,
	from_time: str,
	to_time: str,
	work_done: str,
	client_id: str,
	phone_now: str | None = None,
	remark: str | None = None,
) -> dict:
	"""Log a finished stretch of work for a worker. The save decides whether this supervisor may.

	`from_time` and `to_time` are what the supervisor typed, "YYYY-MM-DD HH:MM:SS" on the site's
	clock; `phone_now` is sent with every queued call and is not used here.
	"""
	_supervisor()

	def run() -> dict:
		# the same lock order as Start: the action row, then the Employee, then the Job Card
		lock_employee(employee)
		start = site_time(from_time)
		end = site_time(to_time)
		if start >= end:
			frappe.throw(_("End time must be after start time."))
		# a running log has no end yet, so ERPNext does not see it overlap; it is not closed here
		for running in running_logs(employee):
			if get_datetime(running.from_time) < end:
				frappe.throw(
					_("This worker has a job running since {0}. Stop it first.").format(running.from_time),
					OverlapError,
				)
		card = _open_card(job_card)
		if earlier := blocked_by(card):
			frappe.throw(_("First finish {0}.").format(earlier))
		if not (work_done or "").strip() and _work_done_options(card.operation):
			frappe.throw(_("Choose what you did."))
		row = card.append(
			"time_logs",
			{
				"employee": employee,
				"from_time": start,
				"to_time": end,
				"completed_qty": 0,
				"work_done": work_done,
				"remarks": remark,
			},
		)
		card.save()
		return {"log": row.name}

	return once(client_id, "log", job_card, run)
