"""Stock items of a job: the finished good and the additional-work item."""

import frappe
from frappe import _


def ensure_job_item(job: str, suffix: str = "", item_name: str | None = None) -> str:
	"""Create the stock item `BW-<job><suffix>` if it is missing, and return its code."""
	code = f"BW-{job}{suffix}"
	if frappe.db.exists("Item", code):
		return code

	group = frappe.db.get_single_value("Coach Works Settings", "body_work_item_group")
	if not group:
		frappe.throw(
			_("Set Item Group For Builds in Coach Works Settings first"), title=_("Settings missing")
		)

	if suffix.startswith("-A") and suffix[2:].isdigit():
		item_name = f"{item_name or job} \u2013 Additional {suffix[2:]}"
	name = (item_name or code)[:140]
	frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": code,
			"item_name": name,
			"description": item_name or code,
			"item_group": group,
			"stock_uom": "Nos",
			"is_stock_item": 1,
			"include_item_in_manufacturing": 1,
			"valuation_rate": 0,
		}
	).insert(ignore_permissions=True)
	return code
