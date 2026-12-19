"""Demo data for Unicorn Coach Works. Being rebuilt for v2 (Task 19)."""

import frappe
from frappe import _


@frappe.whitelist()
def load_demo_data():
	frappe.only_for("System Manager")
	frappe.throw(_("Demo data is being rebuilt."))
