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
	item = frappe.get_doc(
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
	)
	if hsn_code := build_hsn_code():
		item.gst_hsn_code = hsn_code
	item.insert(ignore_permissions=True)
	return code


def _item_has_hsn_field() -> bool:
	"""india_compliance adds Item.gst_hsn_code; a site without it (CI) has no such field."""
	return frappe.get_meta("Item").has_field("gst_hsn_code")


def build_hsn_code() -> str | None:
	"""The HSN code for a new build item, from Coach Works Settings, or None.

	None when the site has no GST fields, no code is set, or the code is not a GST HSN Code
	record: the field is then left blank and india_compliance says what is missing.
	"""
	if not _item_has_hsn_field():
		return None
	code = (frappe.db.get_single_value("Coach Works Settings", "default_hsn_code", cache=False) or "").strip()
	if not code:
		return None
	if frappe.db.exists("DocType", "GST HSN Code") and not frappe.db.exists("GST HSN Code", code):
		return None
	return code
