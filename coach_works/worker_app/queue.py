"""Idempotency and phone-clock correction for the worker app.

Every write from the phone carries a client_id; `once` makes a replay return the first result.
Every time from the phone is moved by the gap between the server clock and the phone clock.
"""

import json
from collections.abc import Callable
from datetime import datetime

import frappe
from frappe import _
from frappe.utils import add_days, get_datetime, now_datetime

MAX_FUTURE_SECONDS = 120
MAX_PAST_HOURS = 48
KEEP_DAYS = 30
SAVEPOINT = "cw_worker_action"


def corrected(at: str, phone_now: str) -> datetime:
	"""A time taken on the phone, moved to the server clock: at + (server now - phone now)."""
	server_now = now_datetime()
	result = get_datetime(at) + (server_now - get_datetime(phone_now))
	seconds_ahead = (result - server_now).total_seconds()
	if seconds_ahead > MAX_FUTURE_SECONDS or seconds_ahead < -MAX_PAST_HOURS * 3600:
		frappe.throw(_("The phone time is wrong. Ask your supervisor."))
	return result


def once(client_id: str, action: str, job_card: str | None, fn: Callable[[], dict]) -> dict:
	"""Run fn once for this client_id; a replay returns the stored result and does nothing."""
	stored = frappe.db.get_value("Worker App Action", client_id, ["user", "result"], as_dict=True)
	if stored:
		if stored.user != frappe.session.user:
			frappe.throw(_("This action belongs to another user."), frappe.PermissionError)
		return json.loads(stored.result or "{}")

	frappe.db.savepoint(SAVEPOINT)
	try:
		result = {"ok": True, **fn()}
		status, reason = "done", None
	except frappe.ValidationError as error:
		frappe.db.rollback(save_point=SAVEPOINT)
		reason = str(error)
		result = {"ok": False, "refused": True, "reason": reason}
		status = "refused"

	from coach_works.worker_app.auth import employee_of

	frappe.get_doc(
		{
			"doctype": "Worker App Action",
			"client_id": client_id,
			"user": frappe.session.user,
			"employee": employee_of(frappe.session.user),
			"action": action,
			"job_card": job_card,
			"status": status,
			"reason": reason,
			"result": json.dumps(result, default=str),
		}
	).insert(ignore_permissions=True)
	return result


def delete_old_actions() -> None:
	"""Daily: remove the action log rows older than 30 days."""
	cutoff = add_days(now_datetime(), -KEEP_DAYS)
	frappe.db.delete("Worker App Action", {"creation": ["<", cutoff]})
