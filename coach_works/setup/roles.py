"""Roles used by Coach Works. `sync_roles` creates any that are missing."""

import frappe

ROLES = ["Coach Manager", "Coach Office", "Coach Supervisor", "Coach Worker"]


def sync_roles():
	for role in ROLES:
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(
				ignore_permissions=True, ignore_if_duplicate=True
			)
