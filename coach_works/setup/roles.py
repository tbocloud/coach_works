"""Roles used by Coach Works. `sync_roles` creates any that are missing."""

import frappe

ROLES = ["Coach Manager", "Coach Office", "Coach Supervisor", "Coach Worker"]


def sync_roles():
	for role in ROLES:
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(
				ignore_permissions=True, ignore_if_duplicate=True
			)


def sync_permissions():
	"""Hourly cost is permlevel 1: Coach Manager and Coach Office may read it (and so the Employee)."""
	from frappe.permissions import add_permission

	for role in ("Coach Manager", "Coach Office"):
		for level in (0, 1):
			if not frappe.db.exists(
				"Custom DocPerm", {"parent": "Employee", "role": role, "permlevel": level, "if_owner": 0}
			):
				add_permission("Employee", role, level)
