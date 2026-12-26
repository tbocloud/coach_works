"""Log in to the phone page by sending one WhatsApp message.

1. `start`: the phone page gives a mobile number and gets a secret `request` and a WhatsApp link
   whose message holds a one-time code.
2. The person sends that message from their own WhatsApp. Meta delivers it to `webhook`, signed.
3. `finish`: the page asks with its `request`. When the message came from the number typed in
   step 1, that person is logged in.

Meta does not charge for messages people send to a business. Nothing is ever sent back, so that
this stays free.
"""

import hashlib
import hmac
import json
import re
import secrets
import time
from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import cint
from frappe.utils.password import get_decrypted_password
from werkzeug.wrappers import Response

from coach_works.worker_app.auth import (
	FAIL_WINDOW_SECONDS,
	_bump,
	_delete,
	_find_employee,
	last10,
	log_in_employee,
)

SETTINGS = "Coach Works WhatsApp Settings"
REQUEST_SECONDS = 300
IP_STARTS_PER_15_MIN = 40
PHONE_STARTS_PER_15_MIN = 10
MAX_BODY_BYTES = 1024 * 1024
# no 0/O, 1/I/L: the code may be read aloud when something goes wrong
CODE_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 12
CODE = re.compile(rf"\bCW-([{CODE_LETTERS}]{{{CODE_LENGTH}}})\b")


def is_enabled() -> bool:
	return bool(cint(frappe.db.get_single_value(SETTINGS, "enabled")))


def full_number(phone: str | None) -> str:
	"""Digits with the country code: "98470 12345" and "+91 98470 12345" are the same person.

	The whole number is compared, not the last 10 digits: a number of another country can end in
	the same 10 digits.
	"""
	digits = re.sub(r"\D", "", phone or "").lstrip("0")
	if len(digits) == 10:
		digits = (frappe.db.get_single_value(SETTINGS, "country_code") or "91") + digits
	return digits


def _request_key(request: str) -> str:
	return f"cw:wa:request:{request}"


def _code_key(code: str) -> str:
	return f"cw:wa:code:{code}"


def _start_ip_key(ip: str) -> str:
	return f"cw:wa:start:ip:{ip}"


def _start_phone_key(phone: str) -> str:
	return f"cw:wa:start:phone:{phone}"


def _read(request: str) -> dict | None:
	return frappe.cache.get_value(_request_key(request), expires=True, use_local_cache=False)


def _write(request: str, data: dict) -> None:
	left = int(data["until"] - time.time())
	if left > 0:
		frappe.cache.set_value(_request_key(request), data, expires_in_sec=left)


def _take(key: str) -> bool:
	"""Delete the key; True for the one caller that removed it."""
	made = frappe.cache.make_key(key)
	frappe.local.cache.pop(made, None)
	return bool(frappe.cache.delete(made))


# Guest access is the point: this is the login itself.
@frappe.whitelist(  # nosemgrep: frappe-semgrep-rules.rules.security.guest-whitelisted-method
	allow_guest=True, methods=["POST"]
)
def start(phone: str) -> dict:
	"""A new login request for this mobile number. The answer is the same for an unknown number."""
	if not is_enabled():
		frappe.throw(_("WhatsApp login is not set up. Use the PIN."), frappe.AuthenticationError)
	number = full_number(phone)
	ip = getattr(frappe.local, "request_ip", None) or "unknown"
	by_ip = _bump(_start_ip_key(ip), FAIL_WINDOW_SECONDS)
	by_phone = _bump(_start_phone_key(number), FAIL_WINDOW_SECONDS)
	if by_ip > IP_STARTS_PER_15_MIN or by_phone > PHONE_STARTS_PER_15_MIN:
		frappe.throw(_("Too many tries. Try again after 15 minutes."), frappe.AuthenticationError)

	request = secrets.token_urlsafe(32)
	code = "".join(secrets.choice(CODE_LETTERS) for _i in range(CODE_LENGTH))
	_write(request, {"phone": number, "status": "waiting", "until": time.time() + REQUEST_SECONDS})
	frappe.cache.set_value(_code_key(code), request, expires_in_sec=REQUEST_SECONDS)

	message = (
		"Coach Works login. Send this only if you are logging in on your own phone now. "
		f"Never send it for another person. CW-{code}"
	)
	business = frappe.db.get_single_value(SETTINGS, "business_number")
	return {
		"request": request,
		"url": f"https://wa.me/{business}?text={quote(message)}",
		"expires_in": REQUEST_SECONDS,
	}


# Guest access is the point: this is the login itself.
@frappe.whitelist(  # nosemgrep: frappe-semgrep-rules.rules.security.guest-whitelisted-method
	allow_guest=True, methods=["POST"]
)
def finish(request: str) -> dict:
	"""Log in when the message has arrived, else say what the request is waiting for."""
	data = _read(request) if is_enabled() else None
	if not data:
		return {"ok": False, "status": "expired"}
	if data["status"] != "verified":
		return {"ok": False, "status": data["status"]}
	# a request logs in once, also when two answers are asked at the same moment
	if not _take(_request_key(request)):
		return {"ok": False, "status": "expired"}

	employee = _find_employee(last10(data["phone"]))
	if not employee or full_number(employee.cell_number) != data["phone"]:
		# the person has proved this is their number, so saying it is not known tells them nothing new
		frappe.throw(_("This number is not in the staff list. Ask the office."), frappe.AuthenticationError)
	answer = log_in_employee(employee)
	_delete(_start_phone_key(data["phone"]))
	_delete(_start_ip_key(getattr(frappe.local, "request_ip", None) or "unknown"))
	return answer


# Meta cannot log in: a GET must carry the verify token and a POST the app secret's signature.
@frappe.whitelist(  # nosemgrep: frappe-semgrep-rules.rules.security.guest-whitelisted-method
	allow_guest=True, methods=["GET", "POST"]
)
def webhook() -> Response:
	"""Meta's webhook: the address check (GET) and the messages people send (POST)."""
	request = frappe.request
	if request.method == "GET":
		return _answer_address_check(request.args)
	if (request.content_length or 0) > MAX_BODY_BYTES:
		return Response("", status=413, mimetype="text/plain")
	raw = request.get_data()
	if not is_enabled() or not _is_signed(raw, request.headers.get("X-Hub-Signature-256")):
		return Response("", status=403, mimetype="text/plain")
	try:
		body = json.loads(raw)
	except ValueError:
		return Response("", status=400, mimetype="text/plain")
	for message in _messages(body):
		_receive(message)
	return Response("ok", status=200, mimetype="text/plain")


def _answer_address_check(query) -> Response:
	# works before Enabled is ticked, so the webhook can be set up first
	token = frappe.db.get_single_value(SETTINGS, "verify_token") or ""
	given = query.get("hub.verify_token") or ""
	if query.get("hub.mode") != "subscribe" or not token:
		return Response("", status=403, mimetype="text/plain")
	if not hmac.compare_digest(token.encode(), given.encode()):
		return Response("", status=403, mimetype="text/plain")
	return Response(query.get("hub.challenge") or "", status=200, mimetype="text/plain")


def _is_signed(raw: bytes, header: str | None) -> bool:
	secret = get_decrypted_password(SETTINGS, SETTINGS, "app_secret", raise_exception=False)
	if not secret:
		return False
	wanted = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
	return hmac.compare_digest(wanted.encode(), (header or "").encode())


def _messages(body) -> list[dict]:
	"""The text messages sent to our own number; anything else in the delivery is left alone."""
	own = frappe.db.get_single_value(SETTINGS, "phone_number_id")
	found = []
	for entry in (body.get("entry") if isinstance(body, dict) else None) or []:
		for change in entry.get("changes") or []:
			value = change.get("value") or {}
			if (value.get("metadata") or {}).get("phone_number_id") != own:
				continue
			found += [m for m in value.get("messages") or [] if m.get("type") == "text"]
	return found


def _receive(message: dict) -> None:
	found = CODE.search((message.get("text") or {}).get("body") or "")
	if not found:
		return
	code = found.group(1)
	request = frappe.cache.get_value(_code_key(code), expires=True, use_local_cache=False)
	data = _read(request) if request else None
	if not data or data["status"] == "verified":
		return
	sender = re.sub(r"\D", "", message.get("from") or "")
	if not sender:
		# people with a WhatsApp username can hide their number from businesses
		data["status"] = "no_number"
	elif sender != data["phone"]:
		data["status"] = "wrong_number"
	elif _take(_code_key(code)):
		data["status"] = "verified"
	else:
		return
	_write(request, data)
