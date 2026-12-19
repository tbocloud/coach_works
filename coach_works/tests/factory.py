"""Shared builders for Coach Works tests.

The make_* builders for masters (workstation, operation, customer, item) reuse a record that
exists. `make_stock_item` posts a new stock receipt on every call when `qty` is given.
"""

import frappe
from frappe import _
from frappe.utils import nowdate

from coach_works.install import BUILD_ITEM_GROUP, sync_item_group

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
	"""Fill Coach Works Settings for _Test Company. Safe to call twice."""
	expense_account = frappe.db.get_value(
		"Account",
		{"company": COMPANY, "root_type": "Expense", "is_group": 0},
		"name",
		order_by="name asc",
	)
	# a bare CI install has no root item group when after_migrate runs, so make sure the group exists
	sync_item_group()
	settings = frappe.get_single("Coach Works Settings")
	settings.update(
		{
			"body_work_item_group": BUILD_ITEM_GROUP,
			"company": COMPANY,
			"default_store": "Stores - _TC",
			"fg_warehouse": "Finished Goods - _TC",
			"warranty_expense_account": expense_account,
		}
	)
	settings.save(ignore_permissions=True)
	return settings


def make_employee(first_name: str) -> str:
	"""An active Employee of _Test Company, found again by first name."""
	name = frappe.db.get_value("Employee", {"first_name": first_name, "company": COMPANY})
	if name:
		return name
	return (
		frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": first_name,
				"company": COMPANY,
				"gender": "Female",
				"date_of_birth": "1990-01-01",
				"date_of_joining": "2020-01-01",
				"status": "Active",
			}
		)
		.insert()
		.name
	)


def make_customer_vehicle(customer: str | None = None, **kwargs) -> str:
	"""A new Customer Vehicle on every call (chassis numbers must be unique when given)."""
	doc = frappe.get_doc({"doctype": "Customer Vehicle", "customer": customer or make_customer(), **kwargs})
	return doc.insert().name


def make_coach_job(do_not_save: bool = False, **kwargs):
	"""A New Build Coach Job for the test customer with a fresh vehicle, unless overridden."""
	customer = kwargs.pop("customer", None) or make_customer()
	values = {"doctype": "Coach Job", "job_type": "New Build", "customer": customer}
	job_type = kwargs.get("job_type", "New Build")
	if job_type != "Job Work" and "customer_vehicle" not in kwargs:
		values["customer_vehicle"] = make_customer_vehicle(customer)
	values.update(kwargs)
	doc = frappe.get_doc(values)
	return doc if do_not_save else doc.insert()


def make_estimate(job: str, quote_lines: list | None = None, **kwargs):
	"""A Build Estimate for `job`. Default: one body-work line of 59000 that includes GST."""
	if quote_lines is None:
		quote_lines = [
			{
				"description": "Food truck body",
				"qty": 1,
				"rate": 59000,
				"price_includes_gst": 1,
				"is_body_work": 1,
			}
		]
	values = {"doctype": "Build Estimate", "coach_job": job, "quote_lines": quote_lines}
	values.update(kwargs)
	return frappe.get_doc(values).insert()
