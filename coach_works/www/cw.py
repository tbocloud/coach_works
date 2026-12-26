"""The worker and supervisor phone page at /cw: one HTML shell; the bundle does the rest."""

from datetime import UTC, datetime

import frappe
import frappe.sessions
from frappe.utils import get_system_timezone, now_datetime

from coach_works.worker_app.auth import app_role, employee_of
from coach_works.worker_app.whatsapp import is_enabled as whatsapp_login_enabled

no_cache = 1
sitemap = 0


def get_context(context):
	user = frappe.session.user
	boot = {
		"user": user,
		"role": "guest",
		"csrf_token": None,
		"employee_name": None,
		"whatsapp_login": whatsapp_login_enabled(),
		# times a supervisor types are sent on the site's clock, whatever the phone's zone
		"time_zone": get_system_timezone(),
		"utc_offset_minutes": round(
			(now_datetime() - datetime.now(UTC).replace(tzinfo=None)).total_seconds() / 60
		),
	}
	if user != "Guest":
		role = app_role(user)
		boot["role"] = role or "none"
		had_token = bool(frappe.local.session.data.csrf_token)
		boot["csrf_token"] = frappe.sessions.get_csrf_token()
		if role and (employee := employee_of(user)):
			boot["employee_name"] = frappe.db.get_value("Employee", employee, "employee_name")
		if not had_token:
			# the new token is saved in the session record; a GET request is committed only when asked
			frappe.local.flags.commit = True

	context.no_cache = 1
	context.app_role = boot["role"]
	context.csrf_token = boot["csrf_token"]
	context.boot = boot
	return context
