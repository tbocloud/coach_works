"""Idempotency and phone-clock correction for the worker app.

Every write from the phone carries a client_id; `once` makes a replay return the first result.
A time the phone measured is moved by the gap between the server clock and the phone clock; a time
a person typed is read on the site's clock as it is.
"""

import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

import frappe
from dateutil import parser
from frappe import _
from frappe.utils import add_days, convert_utc_to_system_timezone, now_datetime

MAX_FUTURE_SECONDS = 120
MAX_PAST_HOURS = 48
KEEP_DAYS = 30


def _wrong_clock():
	frappe.throw(_("The phone time is wrong. Ask your supervisor."))


def _utc(value: str) -> datetime:
	"""A phone time string as an aware UTC datetime; a string without an offset counts as UTC."""
	try:
		parsed = parser.parse(value)
	except (ValueError, OverflowError, TypeError, AttributeError):
		_wrong_clock()
	if parsed.tzinfo is None:
		return parsed.replace(tzinfo=UTC)
	return parsed.astimezone(UTC)


def corrected(at: str, phone_now: str) -> datetime:
	"""A time taken on the phone, moved to the server clock: at + (server now - phone now).

	Returns a naive datetime in the site time zone.
	"""
	if not at or not phone_now:
		_wrong_clock()
	offset = datetime.now(UTC) - _utc(phone_now)
	result_utc = _utc(at) + offset
	result = convert_utc_to_system_timezone(result_utc.replace(tzinfo=None)).replace(tzinfo=None)
	return _in_window(result)


def site_time(value: str) -> datetime:
	"""A time a person typed, "YYYY-MM-DD HH:MM:SS" on the site's clock, as a naive datetime.

	The phone's clock and time zone play no part. A time with an offset is moved to the site's
	time zone. Returns a naive datetime in the site time zone.
	"""
	if not value:
		_wrong_clock()
	try:
		parsed = parser.parse(value)
	except (ValueError, OverflowError, TypeError, AttributeError):
		_wrong_clock()
	if parsed.tzinfo is not None:
		utc = parsed.astimezone(UTC).replace(tzinfo=None)
		parsed = convert_utc_to_system_timezone(utc).replace(tzinfo=None)
	return _in_window(parsed)


def _in_window(result: datetime) -> datetime:
	"""Refuse a time more than 120 s ahead of the server or more than 48 hours old."""
	seconds_ahead = (result - now_datetime()).total_seconds()
	if seconds_ahead > MAX_FUTURE_SECONDS or seconds_ahead < -MAX_PAST_HOURS * 3600:
		_wrong_clock()
	return result


PHOTO_SUFFIX = ":photo"


def canonical_id(client_id: str) -> str:
	"""The id in one written form: the UUID as `str(uuid.UUID(...))`, with ':photo' kept when given.

	The same UUID written in capitals or without dashes is the same action, so it cannot run twice.
	"""
	try:
		base, suffix = client_id, ""
		if client_id.endswith(PHOTO_SUFFIX):
			base, suffix = client_id[: -len(PHOTO_SUFFIX)], PHOTO_SUFFIX
		return str(uuid.UUID(base)) + suffix
	except (ValueError, AttributeError, TypeError):
		frappe.throw(_("The action id is not valid."))


def lock_row(doctype: str, name: str) -> None:
	"""Hold this row until the transaction ends, so requests that change it take turns.

	Call it before any other read. Under REPEATABLE READ the first plain read fixes what the request
	sees; a read before this wait would hide what the request ahead of us has just committed.
	"""
	frappe.db.get_value(doctype, name, "name", for_update=True)


def _stored_result(client_id: str) -> dict:
	"""The result of an earlier call with this id; refused for another user's id."""
	# for_update reads the latest committed row, not this transaction's older snapshot
	stored = frappe.db.get_value(
		"Worker App Action", client_id, ["user", "status", "result"], as_dict=True, for_update=True
	)
	if not stored:
		frappe.throw(_("This action could not be found."))
	if stored.user != frappe.session.user:
		frappe.throw(_("This action belongs to another user."), frappe.PermissionError)
	if stored.status == "pending" or not stored.result:
		return {"ok": False, "pending": True}
	return json.loads(stored.result)


def once(client_id: str, action: str, job_card: str | None, fn: Callable[[], dict]) -> dict:
	"""Run fn once for this client_id; a replay returns the stored result and does nothing.

	When another request changed the same document while fn ran, nothing is done or stored and the
	answer is `pending`: the phone sends the same id again, and that send runs fn."""
	from coach_works.worker_app.auth import employee_of

	client_id = canonical_id(client_id)
	key = client_id.replace("-", "").replace(":", "_")
	# savepoint names are per id, so two calls in one transaction never share one
	insert_point, run_point = f"cw_ins_{key}", f"cw_run_{key}"

	# the row goes in first: its unique name makes two requests with one id take turns
	frappe.db.savepoint(insert_point)
	try:
		frappe.get_doc(
			{
				"doctype": "Worker App Action",
				"client_id": client_id,
				"user": frappe.session.user,
				"employee": employee_of(frappe.session.user),
				"action": action,
				"job_card": job_card,
				"status": "pending",
			}
		).insert(ignore_permissions=True)
	except frappe.DuplicateEntryError:
		frappe.db.rollback(save_point=insert_point)
		return _stored_result(client_id)

	frappe.db.savepoint(run_point)
	try:
		result = {"ok": True, **fn()}
		status, reason = "done", None
	except frappe.TimestampMismatchError:
		# caught before ValidationError, which it is one of. The action row is undone as well, or the
		# resend would find it and never run.
		frappe.db.rollback(save_point=insert_point)
		frappe.clear_messages()
		return {"ok": False, "pending": True}
	except (frappe.ValidationError, frappe.PermissionError) as error:
		frappe.db.rollback(save_point=run_point)
		frappe.clear_messages()
		reason = str(error)
		result = {"ok": False, "refused": True, "reason": reason}
		status = "refused"

	# the same JSON shape on the first run and on a replay
	result = json.loads(frappe.as_json(result))
	frappe.db.set_value(
		"Worker App Action",
		client_id,
		{"status": status, "reason": reason, "result": json.dumps(result)},
		update_modified=False,
	)
	return result


def delete_old_actions() -> None:
	"""Daily: remove the action log rows older than 30 days."""
	cutoff = add_days(now_datetime(), -KEEP_DAYS)
	frappe.db.delete("Worker App Action", {"creation": ["<", cutoff]})
