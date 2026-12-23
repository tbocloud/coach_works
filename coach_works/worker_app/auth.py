"""Login and keeping workers out of the desk."""

import hmac
import re

import frappe
from frappe import _
from frappe.utils import cint, nowdate
from frappe.utils.password import get_decrypted_password
from werkzeug.exceptions import HTTPException
from werkzeug.utils import redirect

from coach_works.services.access import _employees_of, _is_worker_only

WORKER_HOME = "/cw"
DESK_PREFIXES = ("/app", "/desk")

SHORT_LIMIT = 5
SHORT_WINDOW = 900
DAY_LIMIT = 10
DAY_WINDOW = 86400
SUPERVISOR_ROLES = {"Coach Supervisor", "Coach Manager", "System Manager"}


def keep_workers_out_of_desk() -> None:
	"""before_request: send a worker-only user who opens the desk to the worker page.

	Raising `frappe.Redirect` here would not redirect: Frappe's `handle_exception` only knows
	redirects raised while a web page renders, and answers this one with an error page. A werkzeug
	HTTPException that carries its own response is returned to the client as it is.
	"""
	request = getattr(frappe.local, "request", None)
	path = getattr(request, "path", "") or ""
	if not any(path == prefix or path.startswith(prefix + "/") for prefix in DESK_PREFIXES):
		return
	if not _is_worker_only(frappe.session.user):
		return
	raise HTTPException(response=redirect(WORKER_HOME, 302))


def last10(phone: str | None) -> str:
	"""The last 10 digits of a phone number, ignoring spaces, +, dashes."""
	return re.sub(r"\D", "", phone or "")[-10:]


def _phone_key(phone10: str) -> str:
	return f"cw:fail:phone:{phone10}"


def _ip_key(ip: str) -> str:
	return f"cw:fail:ip:{ip}"


def _day_key(phone10: str) -> str:
	return f"cw:faild:{phone10}:{nowdate()}"


def _count(key: str) -> int:
	return cint(frappe.cache.get_value(key))


def _bump(key: str, window: int) -> int:
	count = _count(key) + 1
	frappe.cache.set_value(key, count, expires_in_sec=window)
	return count


def _clear_counters(phone10: str) -> None:
	frappe.cache.delete_value(_phone_key(phone10))
	frappe.cache.delete_value(_day_key(phone10))


def employee_of(user: str) -> str | None:
	"""The user's Employee, or None."""
	employees = _employees_of(user)
	return employees[0] if employees else None


def app_role(user: str) -> str | None:
	"""'worker' for a worker-only user, 'supervisor' for a supervisor-level user with an Employee."""
	if _is_worker_only(user):
		return "worker"
	if set(frappe.get_roles(user)) & SUPERVISOR_ROLES and employee_of(user):
		return "supervisor"
	return None


def _find_employee(phone10: str) -> dict | None:
	if len(phone10) < 10:
		return None
	rows = frappe.get_all(
		"Employee",
		filters={"status": "Active", "cell_number": ["is", "set"], "user_id": ["is", "set"]},
		fields=["name", "employee_name", "user_id", "cell_number", "app_pin_locked"],
	)
	for row in rows:
		if last10(row.cell_number) == phone10:
			return row
	return None


# Guest access is the point: this is the login itself.
@frappe.whitelist(allow_guest=True, methods=["POST"])  # nosemgrep
def login(phone: str, pin: str) -> dict:
	"""Log a worker or supervisor in with phone number and 4-digit PIN."""
	phone10 = last10(phone)
	ip = getattr(frappe.local, "request_ip", None) or "unknown"
	if _count(_phone_key(phone10)) >= SHORT_LIMIT or _count(_ip_key(ip)) >= SHORT_LIMIT:
		frappe.throw(_("Too many wrong tries. Try again after 15 minutes."), frappe.AuthenticationError)

	employee = _find_employee(phone10)
	if employee and cint(employee.app_pin_locked):
		frappe.throw(_("This PIN is locked. Ask the office for a new PIN."), frappe.AuthenticationError)

	stored = (
		get_decrypted_password("Employee", employee.name, "app_pin", raise_exception=False)
		if employee
		else None
	)
	given = str(pin or "")
	if not stored or not hmac.compare_digest(stored.encode(), given.encode()):
		_bump(_phone_key(phone10), SHORT_WINDOW)
		_bump(_ip_key(ip), SHORT_WINDOW)
		if employee and _bump(_day_key(phone10), DAY_WINDOW) >= DAY_LIMIT:
			frappe.db.set_value("Employee", employee.name, "app_pin_locked", 1)
			# the throw below rolls the request back; the lock must survive it
			frappe.db.commit()  # nosemgrep
		frappe.throw(_("Wrong phone number or PIN."), frappe.AuthenticationError)

	role = app_role(employee.user_id)
	if not role:
		frappe.throw(_("This app is for workshop staff."), frappe.AuthenticationError)

	frappe.cache.delete_value(_phone_key(phone10))
	frappe.local.login_manager.login_as(employee.user_id)
	return {"ok": True, "role": role, "name": employee.employee_name}


def reset_lock_on_new_pin(doc, method=None) -> None:
	"""Employee validate: a newly typed PIN unlocks the app and clears that phone's fail counters."""
	pin = doc.get("app_pin")
	if not pin or set(pin) == {"*"}:
		return
	doc.app_pin_locked = 0
	phone10 = last10(doc.get("cell_number"))
	if phone10:
		_clear_counters(phone10)
