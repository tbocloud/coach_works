"""Switch Frappe's Flow assistant off while the Coach Works assistant is enabled.

Flow shows its launcher to users who can read "Flow Session". Enabling removes read from every
Custom DocPerm of that doctype (copying the standard rows first when there were no custom ones).
Disabling puts back exactly what was there before.
"""

import json
import re

import frappe

FLOW_DOCTYPE = "Flow Session"
SETTINGS = "Coach Works AI Settings"
CACHE_KEY = "coach_works_assistant:flow_perms"
BACKUP_FIELD = "flow_perm_backup"
# Fields of a Custom DocPerm row that are not part of the permission itself
ROW_META = {"name", "owner", "creation", "modified", "modified_by", "docstatus", "idx", "doctype"}
LAUNCHER_TAG = re.compile(
	r"<script\b[^>]*\bsrc=[\"'][^\"']*flow_launcher[^\"']*[\"'][^>]*>\s*</script>", re.I
)


def _rows() -> list[dict]:
	return frappe.get_all(
		"Custom DocPerm", filters={"parent": FLOW_DOCTYPE}, fields=["*"], order_by="creation, name"
	)


def get_backup() -> dict | None:
	"""The saved state from before Flow was switched off, or None while Flow is on."""
	raw = frappe.db.get_single_value(SETTINGS, BACKUP_FIELD) or frappe.cache.get_value(CACHE_KEY)
	if not raw:
		return None
	try:
		return json.loads(raw)
	except ValueError:
		return None


def is_off() -> bool:
	return get_backup() is not None


def _save_backup(backup: dict | None):
	raw = json.dumps(backup, default=str) if backup is not None else None
	frappe.db.set_single_value(SETTINGS, BACKUP_FIELD, raw, update_modified=False)
	if raw:
		frappe.cache.set_value(CACHE_KEY, raw)
	else:
		frappe.cache.delete_value(CACHE_KEY)


def apply(enabled) -> None:
	"""Switch Flow off (enabled) or restore its permissions (not enabled). Safe to call again."""
	if not frappe.db.exists("DocType", FLOW_DOCTYPE):
		return
	if enabled:
		_switch_off()
	else:
		_restore()
	frappe.clear_cache(doctype=FLOW_DOCTYPE)


def _switch_off():
	if is_off():
		return
	rows = _rows()
	_save_backup({"had_custom": bool(rows), "rows": rows})

	from frappe.permissions import setup_custom_perms

	setup_custom_perms(FLOW_DOCTYPE)
	for row in _rows():
		if row.read:
			frappe.db.set_value("Custom DocPerm", row.name, "read", 0, update_modified=False)


def _restore():
	backup = get_backup()
	if backup is None:
		return
	saved = {row["name"]: row for row in backup.get("rows") or []} if backup.get("had_custom") else {}
	for row in _rows():
		if row.name not in saved:
			frappe.delete_doc("Custom DocPerm", row.name, ignore_permissions=True, force=True)
	for name, row in saved.items():
		values = {k: v for k, v in row.items() if k not in ROW_META}
		if frappe.db.exists("Custom DocPerm", name):
			frappe.db.set_value("Custom DocPerm", name, values, update_modified=False)
		else:
			frappe.get_doc({**values, "doctype": "Custom DocPerm", "name": name}).insert(
				ignore_permissions=True, set_name=name
			)
	_save_backup(None)


def extend_bootinfo(bootinfo):
	"""Hand the assistant status to the desk. A broken assistant must never break desk boot."""
	try:
		from coach_works.assistant.api import status

		bootinfo.coach_works_assistant = status()
	except Exception:
		frappe.logger().error("coach_works assistant bootinfo failed", exc_info=True)


def after_request(response, request):
	"""Take Flow's launcher script out of desk pages for Administrator, who bypasses permissions."""
	try:
		if (
			response.status_code != 200
			or response.mimetype != "text/html"
			or frappe.session.user != "Administrator"
			or not frappe.get_cached_doc(SETTINGS).enabled
		):
			return
		html = response.get_data(as_text=True)
		cleaned = LAUNCHER_TAG.sub("", html)
		if cleaned != html:
			response.set_data(cleaned)
	except Exception:
		frappe.logger().error("coach_works assistant after_request failed", exc_info=True)
