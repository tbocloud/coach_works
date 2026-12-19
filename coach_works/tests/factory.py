"""Shared builders for Coach Works tests. Every function is safe to call twice."""

import frappe
from frappe import _
from frappe.utils import nowdate

COMPANY = "_Test Company"


def make_workstation(name: str, warehouse: str, hour_rate: float = 100) -> str:
	if not frappe.db.exists("Workstation", name):
		doc = frappe.get_doc(
			{
				"doctype": "Workstation",
				"workstation_name": name,
				"warehouse": warehouse,
			}
		)
		# Workstation.hour_rate is computed from the cost rows
		doc.append("workstation_costs", {"operating_component": _("Wages"), "operating_cost": hour_rate})
		doc.insert()
	return name


def make_operation(name: str, workstation: str) -> str:
	if not frappe.db.exists("Operation", name):
		frappe.get_doc({"doctype": "Operation", "name": name, "workstation": workstation}).insert()
	return name


def make_stock_item(code: str, rate: float = 100, qty: float = 0, warehouse: str = "Stores - _TC") -> str:
	if not frappe.db.exists("Item", code):
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": code,
				"description": code,
				"item_group": "All Item Groups",
				"stock_uom": "Nos",
				"is_stock_item": 1,
				"valuation_rate": rate,
				"standard_rate": rate,
			}
		).insert()
	if qty > 0:
		from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry

		make_stock_entry(
			item_code=code,
			qty=qty,
			rate=rate,
			to_warehouse=warehouse,
			company=COMPANY,
			posting_date=nowdate(),
		)
	return code


def make_customer(name: str = "_Test Coach Customer") -> str:
	if not frappe.db.exists("Customer", name):
		frappe.get_doc(
			{
				"doctype": "Customer",
				"customer_name": name,
				"customer_type": "Company",
				"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
				"territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
			}
		).insert()
	return name


def setup_coach_settings():
	"""Fill Coach Works Settings for _Test Company. Implemented in Task 2."""
	raise NotImplementedError
