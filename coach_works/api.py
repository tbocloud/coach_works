"""Numbers for the Coach Works dashboard page."""

import frappe


@frappe.whitelist()
def get_dashboard_data():
	"""Stub until the v2 dashboard is built (Task 18)."""
	return {}
