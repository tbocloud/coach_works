"""The supervisor's card actions in the phone app: materials, place and finish.

These wrap the desk services in `services/production.py`; nothing here copies their rules. Every
call runs as the logged-in user, is limited to the supervisor's own cards (`scope_filters`), and
returns no price, cost, rate or amount. The stock moves and state changes go through `once()`, so a
resend after a dropped connection does them one time.
"""

import frappe
from frappe import _

from coach_works.services import production
from coach_works.worker_app.queue import canonical_id, lock_row, once
from coach_works.worker_app.supervisor import _supervisor, scope_filters

MATERIAL_KEYS = ("item_code", "item_name", "qty", "uom")


def scoped_card(job_card: str):
	"""The Job Card, when it is within the supervisor's scope; otherwise "This job is not yours."."""
	_user, employee = _supervisor()
	card = frappe.get_doc("Job Card", job_card)
	card.check_permission("read")
	for field, wanted in scope_filters(employee).items():
		if card.get(field) != wanted:
			frappe.throw(_("This job is not yours."), frappe.PermissionError)
	return card


def replayable_once(client_id: str, action: str, job_card: str | None, before, fn) -> dict:
	"""`once`, with `before` (the scope check, and writes that must survive a refusal) run only on a
	first tap. A resend of this user's own tap gets the stored result without them: the first run may
	have taken the record out of scope or out of draft (finish and QC submit do).

	The caller calls `lock_row` on the record before anything else. A resend that comes while the first
	send still runs then waits for it here, and finds its stored result."""
	user, _employee = _supervisor()
	if not frappe.db.exists("Worker App Action", {"client_id": canonical_id(client_id), "user": user}):
		before()
	return once(client_id, action, job_card, fn)


def _scoped_once(client_id: str, action: str, job_card: str, fn) -> dict:
	"""`replayable_once` for a card within scope."""
	lock_row("Job Card", job_card)
	return replayable_once(client_id, action, job_card, lambda: scoped_card(job_card), fn)


def _lines(rows: list[dict]) -> list[dict]:
	return [{key: row[key] for key in MATERIAL_KEYS} for row in rows]


@frappe.whitelist(methods=["POST"])
def card_materials(job_card: str) -> dict:
	"""What can be issued to the card, and what is in its work store and can be returned."""
	card = scoped_card(job_card)
	return {
		"issue": _lines(production.issue_rows(card)),
		"return": _lines(production.wip_rows(card)),
	}


@frappe.whitelist(methods=["POST"])
def issue(job_card: str, rows: str | list, client_id: str, phone_now: str | None = None) -> dict:
	"""Issue the card's materials from the default store; `rows` is [{item_code, qty}]."""
	return _scoped_once(
		client_id,
		"issue",
		job_card,
		lambda: {"entry": production.issue_materials(job_card, rows=rows)},
	)


@frappe.whitelist(methods=["POST"])
def return_items(job_card: str, rows: str | list, client_id: str, phone_now: str | None = None) -> dict:
	"""Return unused materials from the card's work store; `rows` is [{item_code, qty}]."""
	return _scoped_once(
		client_id,
		"return",
		job_card,
		lambda: {"entry": production.return_materials(job_card, rows)},
	)


@frappe.whitelist(methods=["POST"])
def places(job_card: str) -> dict:
	"""The card's place, and the Workstations it can move to (the card's company when Workstation has one)."""
	card = scoped_card(job_card)
	filters = {}
	if frappe.get_meta("Workstation").has_field("company"):
		filters["company"] = card.company
	rows = frappe.get_list(
		"Workstation",
		filters=filters,
		fields=["name", "workstation_name"],
		order_by="name asc",
		limit_page_length=0,
	)
	return {
		"current": card.workstation,
		"places": [{"name": row.name, "workstation_name": row.workstation_name} for row in rows],
	}


@frappe.whitelist(methods=["POST"])
def move(job_card: str, workstation: str, client_id: str, phone_now: str | None = None) -> dict:
	"""Move the card to another place, with that place's work store."""

	def run() -> dict:
		card = frappe.get_doc("Job Card", job_card)
		wip = production.get_wip(card.company, workstation)
		if not wip:
			frappe.throw(_("This place has no work store. Ask the office."))
		production.change_wip(job_card, workstation, wip)
		return {"workstation": workstation}

	return _scoped_once(client_id, "place", job_card, run)


@frappe.whitelist(methods=["POST"])
def finish(job_card: str, client_id: str, phone_now: str | None = None) -> dict:
	"""Finish the card's operation: stop its timers, submit it and make its output."""
	return _scoped_once(
		client_id,
		"finish",
		job_card,
		lambda: {"entry": production.finish_operation(job_card)},
	)
