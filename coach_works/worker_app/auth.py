"""Login and keeping workers out of the desk."""

import hmac
import re

import frappe
from frappe import _
from frappe.utils import cint
from frappe.utils.password import get_decrypted_password
from werkzeug.exceptions import HTTPException
from werkzeug.utils import redirect

from coach_works.services.access import _employees_of, _is_worker_only

WORKER_HOME = "/cw"
DESK_PREFIXES = ("/app", "/desk")

PHONE_TRIES_PER_15_MIN = 5
IP_TRIES_PER_15_MIN = 20
FAIL_WINDOW_SECONDS = 900
FAILS_PER_DAY_BEFORE_LOCK = 10
DAY_WINDOW_SECONDS = 86400
SUPERVISOR_ROLES = {"Coach Supervisor", "Coach Manager", "System Manager"}
PIN_LOGIN_ROLES = {"Coach Worker", "Coach Supervisor"}
NORMAL_LOGIN_ROLES = {"Coach Manager", "Coach Office", "System Manager", "Accounts User", "Accounts Manager"}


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
	return f"cw:faild:{phone10}"


def _bump(key: str, window: int) -> int:
	"""Atomic counter in Redis; the expiry is set on the first try (and repaired if it is missing)."""
	made = frappe.cache.make_key(key)
	count = frappe.cache.incr(made)
	if count == 1 or frappe.cache.ttl(made) == -1:
		frappe.cache.expire(made, window)
	return count


def _delete(key: str) -> None:
	frappe.cache.delete(frappe.cache.make_key(key))


def _clear_counters(phone10: str) -> None:
	_delete(_phone_key(phone10))
	_delete(_day_key(phone10))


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
	"""The one Active Employee with this phone; None if none or if several match (logged).

	Numbers saved before they were stored as digits may hold spaces or dashes ("98470 123 45"),
	so only the last digit narrows the query and the last 10 digits are compared here.
	"""
	if len(phone10) < 10:
		return None
	rows = frappe.get_all(
		"Employee",
		filters={
			"status": "Active",
			"user_id": ["is", "set"],
			"cell_number": ["like", f"%{phone10[-1]}"],
		},
		fields=["name", "employee_name", "user_id", "cell_number", "app_pin_locked"],
	)
	found = [row for row in rows if last10(row.cell_number) == phone10]
	if len(found) > 1:
		frappe.log_error(
			title="Worker app: two Employees share a phone number",
			message=f"Phone ending {phone10[-4:]} matches: {', '.join(row.name for row in found)}",
		)
		frappe.db.commit()  # nosemgrep: frappe-semgrep-rules.rules.frappe-manual-commit
		return None
	return found[0] if found else None


def _refuse_wrong() -> None:
	frappe.throw(_("Wrong phone number or PIN."), frappe.AuthenticationError)


# Guest access is the point: this is the login itself.
@frappe.whitelist(  # nosemgrep: frappe-semgrep-rules.rules.security.guest-whitelisted-method
	allow_guest=True, methods=["POST"]
)
def login(phone: str, pin: str) -> dict:
	"""Log a worker or supervisor in with phone number and 4-digit PIN."""
	phone10 = last10(phone)
	ip = getattr(frappe.local, "request_ip", None) or "unknown"
	# count the try first so parallel requests cannot all see the same count
	by_phone = _bump(_phone_key(phone10), FAIL_WINDOW_SECONDS)
	by_ip = _bump(_ip_key(ip), FAIL_WINDOW_SECONDS)
	if by_phone > PHONE_TRIES_PER_15_MIN or by_ip > IP_TRIES_PER_15_MIN:
		frappe.throw(_("Too many wrong tries. Try again after 15 minutes."), frappe.AuthenticationError)

	employee = _find_employee(phone10)
	if employee and cint(employee.app_pin_locked):
		frappe.throw(_("This PIN is locked. Ask the office for a new PIN."), frappe.AuthenticationError)

	given = str(pin or "").encode()
	stored = None
	by_day = 0
	if employee:
		by_day = _bump(_day_key(phone10), DAY_WINDOW_SECONDS)
		stored = get_decrypted_password("Employee", employee.name, "app_pin", raise_exception=False)
	# unknown phone: compare against a dummy so the timing matches a known phone
	matches = hmac.compare_digest((stored or "0000").encode(), given) and bool(stored) and bool(given)
	if not matches:
		if employee and by_day >= FAILS_PER_DAY_BEFORE_LOCK:
			frappe.db.set_value("Employee", employee.name, "app_pin_locked", 1)
			# the throw below rolls the request back; the lock must survive it
			frappe.db.commit()  # nosemgrep: frappe-semgrep-rules.rules.frappe-manual-commit
		_refuse_wrong()

	answer = log_in_employee(employee)
	_delete(_phone_key(phone10))
	_delete(_ip_key(ip))
	_delete(_day_key(phone10))
	return answer


def log_in_employee(employee: dict) -> dict:
	"""Log in the User of an Employee who has proved who they are, if the phone app is for them."""
	user = employee.user_id
	if not frappe.db.get_value("User", user, "enabled"):
		frappe.throw(_("This app is for workshop staff."), frappe.AuthenticationError)
	roles = set(frappe.get_roles(user))
	if user == "Administrator" or roles & NORMAL_LOGIN_ROLES:
		frappe.throw(_("Use your normal login for this account."), frappe.AuthenticationError)
	if not roles & PIN_LOGIN_ROLES:
		if any(role.startswith("Coach ") for role in roles):
			frappe.throw(_("Use your normal login for this account."), frappe.AuthenticationError)
		frappe.throw(_("This app is for workshop staff."), frappe.AuthenticationError)
	role = app_role(user)
	if not role:
		frappe.throw(_("This app is for workshop staff."), frappe.AuthenticationError)

	frappe.local.login_manager.login_as(user)
	return {"ok": True, "role": role, "name": employee.employee_name}


def keep_phone_digits(doc, method=None) -> None:
	"""Employee validate: the mobile number is kept as digits only ("+91-98470-12345" -> "919847012345")."""
	phone = doc.get("cell_number")
	if phone:
		doc.cell_number = re.sub(r"\D", "", phone)


def reset_lock_on_new_pin(doc, method=None) -> None:
	"""Employee validate: a newly typed PIN unlocks the app and clears that phone's fail counters."""
	pin = doc.get("app_pin")
	if not pin or set(pin) == {"*"}:
		return
	if not re.fullmatch(r"\d{4}", pin):
		frappe.throw(_("The App PIN must be 4 digits."))
	doc.app_pin_locked = 0
	phone10 = last10(doc.get("cell_number"))
	if phone10:
		_clear_counters(phone10)
