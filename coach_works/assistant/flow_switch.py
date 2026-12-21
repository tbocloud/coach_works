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
BACKUP_KEY = "coach_works_flow_perm_backup"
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
	"""The saved state from before Flow was switched off, or None while Flow is on.

	A stored value that cannot be read still counts as "off" (an empty dict), so enabling never
	snapshots our own read=0 rows as if they were the originals."""
	# Read the row itself, not the cached defaults, so a rolled-back write is never seen
	raw = frappe.db.get_value("DefaultValue", {"parent": "__global", "defkey": BACKUP_KEY}, "defvalue")
	if not raw:
		return None
	try:
		return json.loads(raw)
	except ValueError:
		frappe.logger().error("coach_works flow permission backup is not valid JSON")
		return {}


def is_off() -> bool:
	return get_backup() is not None


def _save_backup(backup: dict | None):
	# tabDefaultValue is transactional and no form posts it, unlike a field on the settings
	frappe.db.set_global(BACKUP_KEY, json.dumps(backup, default=str) if backup is not None else None)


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
			doc = frappe.get_doc("Custom DocPerm", row.name)
			doc.read = 0
			doc.save(ignore_permissions=True)


def _restore():
	backup = get_backup()
	if backup is None:
		return
	if not backup:
		# unreadable backup: changing permissions from it could only make things worse
		return
	saved = {row["name"]: row for row in backup.get("rows") or []} if backup.get("had_custom") else {}
	columns = {df.fieldname for df in frappe.get_meta("Custom DocPerm").fields} | {
		"parent",
		"parenttype",
		"parentfield",
	}
	for row in _rows():
		if row.name not in saved:
			frappe.delete_doc("Custom DocPerm", row.name, ignore_permissions=True, force=True)
	for name, row in saved.items():
		values = {k: v for k, v in row.items() if k not in ROW_META and k in columns}
		if frappe.db.exists("Custom DocPerm", name):
			doc = frappe.get_doc("Custom DocPerm", name)
			doc.update(values)
			doc.save(ignore_permissions=True)
		else:
			frappe.get_doc({**values, "doctype": "Custom DocPerm", "name": name}).insert(
				ignore_permissions=True, set_name=name
			)
	_save_backup(None)


def restore_all():
	"""before_uninstall: give Flow its permissions back. Never raises, so uninstall goes on."""
	try:
		apply(False)
	except Exception:
		frappe.logger().error("coach_works could not restore Flow permissions", exc_info=True)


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
			getattr(request, "method", "GET") != "GET"
			or response.status_code != 200
			or response.mimetype != "text/html"
			or response.direct_passthrough
			or response.is_streamed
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
