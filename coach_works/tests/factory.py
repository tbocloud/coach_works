"""Shared builders for Coach Works tests.

The make_* builders for masters (workstation, operation, customer, item) reuse a record that
exists. `make_stock_item` posts a new stock receipt on every call when `qty` is given.
"""

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import get_datetime, nowdate

from coach_works.install import BUILD_ITEM_GROUP, sync_item_group

COMPANY = "_Test Company"


def make_company(name: str, abbr: str) -> str:
	"""An Indian company with the standard chart of accounts and default accounts; found again by name."""
	if not frappe.db.exists("Company", name):
		frappe.get_doc(
			{
				"doctype": "Company",
				"company_name": name,
				"abbr": abbr,
				"country": "India",
				"default_currency": "INR",
				"create_chart_of_accounts_based_on": "Standard Template",
				"chart_of_accounts": "Standard",
			}
		).insert()
	return name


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
	# pass company=None to let the job pick its own default
	values.setdefault("company", COMPANY)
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


def make_warehouse(name: str, company: str = COMPANY) -> str:
	"""A stock (non-group) warehouse `<name> - <abbr>` under All Warehouses, made if missing."""
	abbr = frappe.get_cached_value("Company", company, "abbr")
	full_name = f"{name} - {abbr}"
	if not frappe.db.exists("Warehouse", full_name):
		frappe.get_doc(
			{
				"doctype": "Warehouse",
				"warehouse_name": name,
				"company": company,
				"parent_warehouse": f"All Warehouses - {abbr}",
			}
		).insert()
	return full_name


# Fabrication and Paint share WS-A (the standard WIP); Electrical works in WS-B with its own WIP
BUILD_OPERATIONS = (
	("Fabrication", "_Test Coach WS-A"),
	("Electrical", "_Test Coach WS-B"),
	("Paint", "_Test Coach WS-A"),
)


def make_build_rows(material_qty: float = 2, stock_qty: float = 10) -> tuple[list, list]:
	"""Estimate operation and material rows for BUILD_OPERATIONS, with every material in Stores - _TC."""
	make_workstation("_Test Coach WS-A", "Work In Progress - _TC")
	make_workstation("_Test Coach WS-B", make_warehouse("_Test Coach WIP B"))
	operations, materials = [], []
	for operation, workstation in BUILD_OPERATIONS:
		make_operation(operation, workstation)
		item = make_stock_item(f"_Test Coach {operation} Material", rate=100, qty=stock_qty)
		operations.append(
			{
				"operation": operation,
				"workstation": workstation,
				"planned_hours": 2,
				"labour_rate": 100,
				"execution": "In-house",
			}
		)
		materials.append({"operation": operation, "item_code": item, "qty": material_qty, "rate": 100})
	return operations, materials


def make_ordered_job(job=None, without_materials: tuple = (), extra_materials: tuple = (), **job_kwargs):
	"""The full chain to an order: job, estimate with BUILD_OPERATIONS, submitted Quotation, accepted.

	Operations named in `without_materials` get no material rows. `extra_materials` are more
	estimate material rows (dicts), added as given.

	Returns (job, estimate, sales_order name), all reloaded.
	"""
	from coach_works.services.selling import accept_quotation, make_quotation

	job = job or make_coach_job(**job_kwargs)
	operations, materials = make_build_rows()
	materials = [row for row in materials if row["operation"] not in without_materials]
	materials += [dict(row) for row in extra_materials]
	estimate = make_estimate(job.name, operations=operations, materials=materials)
	quotation = frappe.get_doc("Quotation", make_quotation(estimate.name))
	quotation.submit()
	sales_order = accept_quotation(quotation.name)
	return (
		frappe.get_doc("Coach Job", job.name),
		frappe.get_doc("Build Estimate", estimate.name),
		sales_order,
	)


def make_supplier(name: str = "_Test Coach Subcontractor") -> str:
	if not frappe.db.exists("Supplier", name):
		frappe.get_doc(
			{
				"doctype": "Supplier",
				"supplier_name": name,
				"supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
				or "All Supplier Groups",
			}
		).insert()
	return name


def make_user(email: str, roles: list[str]) -> str:
	"""A System User with exactly `roles`, found again by email."""
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": email.split("@")[0],
				"send_welcome_email": 0,
				"user_type": "System User",
			}
		).insert(ignore_permissions=True)
	user = frappe.get_doc("User", email)
	user.set("roles", [])
	for role in roles:
		user.append("roles", {"role": role})
	user.save(ignore_permissions=True)
	return email


def make_worker(first_name: str, roles: list[str], supervisor_may_log: int = 0) -> tuple[str, str]:
	"""A user with `roles` and an Employee linked to it; returns (user, employee)."""
	user = make_user(f"{first_name.lower().replace(' ', '.')}@example.com", roles)
	employee = make_employee(first_name)
	frappe.db.set_value(
		"Employee",
		employee,
		{"user_id": user, "is_coach_worker": 1, "supervisor_may_log": supervisor_may_log},
	)
	return user, employee


def make_additional_quotation(job, quote_lines: list | None = None):
	"""An Additional estimate (Fabrication and Electrical with their materials), quoted and submitted.

	Returns (estimate, quotation), both as documents.
	"""
	from coach_works.services.selling import make_quotation

	job_name = job if isinstance(job, str) else job.name
	operations, materials = make_build_rows()
	estimate = make_estimate(
		job_name,
		quote_lines=quote_lines,
		estimate_type="Additional",
		operations=operations[:2],
		materials=materials[:2],
	)
	quotation = frappe.get_doc("Quotation", make_quotation(estimate.name))
	quotation.submit()
	return frappe.get_doc("Build Estimate", estimate.name), quotation


def finish_job(
	job: str,
	workers: dict | None = None,
	store: str = "Stores - _TC",
	hours: dict | None = None,
	start: str = "2026-12-01 08:00:00",
) -> str:
	"""Start an ordered job's work and finish BUILD_OPERATIONS in order, one after the other.

	`workers` maps an operation to the Employee who logs its time. `hours` maps an operation to
	the hours logged on it (59 minutes when not given). The first log starts at `start`, each next
	one a minute after the last ended. The job ends in Quality Check. Returns the Work Order.
	"""
	from coach_works.services.production import finish_operation, get_start_plan, issue_materials, start_work

	workers = workers or {}
	work_order = start_work(job, get_start_plan(job), store)
	cards = {
		row.operation: row.name
		for row in frappe.get_all(
			"Job Card", filters={"work_order": work_order}, fields=["name", "operation"]
		)
	}
	hours = hours or {}
	from_time = get_datetime(start)
	for position, (operation, _workstation) in enumerate(BUILD_OPERATIONS):
		card = cards[operation]
		if position:  # Start Work issued the first operation's materials
			issue_materials(card, store)
		if operation in hours:
			to_time = from_time + timedelta(hours=hours[operation])
		else:
			to_time = from_time + timedelta(minutes=59)
		doc = frappe.get_doc("Job Card", card)
		doc.append(
			"time_logs",
			{
				"from_time": from_time.strftime("%Y-%m-%d %H:%M:%S"),
				"to_time": to_time.strftime("%Y-%m-%d %H:%M:%S"),
				"employee": workers.get(operation),
			},
		)
		doc.save()
		finish_operation(card)
		from_time = to_time + timedelta(minutes=1)
	return work_order


def mark_all_ok(qi):
	"""Every point of a checklist marked OK, as the inspector does by hand; not saved."""
	for reading in qi.readings:
		reading.status = "Accepted"
	return qi


def make_advance(sales_order, amount):
	"""A submitted Payment Entry of `amount` against the Sales Order (an advance)."""
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

	pe = get_payment_entry(
		"Sales Order", sales_order.name, party_amount=amount, bank_account="_Test Bank - _TC"
	)
	pe.reference_no = "ADV-1"
	pe.reference_date = nowdate()
	pe.insert()
	pe.submit()
	return pe


def make_expense_account(name: str, company: str = COMPANY) -> str:
	"""A leaf Expense account `<name> - <abbr>` beside the company's other expense accounts."""
	abbr = frappe.get_cached_value("Company", company, "abbr")
	full_name = f"{name} - {abbr}"
	if not frappe.db.exists("Account", full_name):
		parent = frappe.db.get_value(
			"Account",
			{"company": company, "root_type": "Expense", "is_group": 1},
			"name",
			order_by="lft desc",
		)
		frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": name,
				"company": company,
				"parent_account": parent,
				"account_type": "Expense Account",
			}
		).insert()
	return full_name


def make_warranty_job(original, with_estimate: bool = True):
	"""A Warranty Service job on the original job's vehicle, with an estimate of BUILD_OPERATIONS.

	The estimate stays a draft: a warranty job has no quotation. Returns the job.
	"""
	job = make_coach_job(
		job_type="Warranty Service",
		customer=original.customer,
		customer_vehicle=original.customer_vehicle,
		original_job=original.name,
	)
	if with_estimate:
		operations, materials = make_build_rows()
		make_estimate(job.name, operations=operations, materials=materials)
	return job


def enable_perpetual_inventory(testcase, company: str = COMPANY) -> None:
	"""Turn on perpetual inventory for `company` for one test (a warranty write-off needs its GL).

	Also sets the accounts it needs: stock in hand, stock adjustment and the default operating cost
	account (each Manufacture entry's operating cost row). Call before any stock is received. The
	company's cached values and ERPNext's per-request flag are cleared again after the test's rollback.
	"""
	accounts = {"enable_perpetual_inventory": 1}
	for field, account_name, account_type, root_type in (
		("default_inventory_account", "Stock In Hand", "Stock", "Asset"),
		("stock_adjustment_account", "Stock Adjustment", "Stock Adjustment", "Expense"),
	):
		if not frappe.db.get_value("Company", company, field):
			accounts[field] = _leaf_account_of_type(company, account_name, account_type, root_type)
	# each operation's Manufacture entry books its operating cost to this account
	if not frappe.db.get_value("Company", company, "default_operating_cost_account"):
		accounts["default_operating_cost_account"] = make_expense_account(
			"_Test Coach Operating Costs", company
		)
	frappe.db.set_value("Company", company, accounts)
	_clear_perpetual_inventory_cache(company)
	testcase.addCleanup(_clear_perpetual_inventory_cache, company)


def _leaf_account_of_type(company: str, account_name: str, account_type: str, root_type: str) -> str:
	"""A leaf account of `account_type` for the company: an existing one, else `<account_name> - <abbr>`.

	The test chart does not always carry one, so it is made under the company's last group of
	`root_type` when missing. Never returns None.
	"""
	found = frappe.db.get_value(
		"Account", {"company": company, "account_type": account_type, "is_group": 0}, "name"
	)
	if found:
		return found
	abbr = frappe.get_cached_value("Company", company, "abbr")
	full_name = f"{account_name} - {abbr}"
	if frappe.db.exists("Account", full_name):
		if frappe.db.get_value("Account", full_name, "is_group"):
			frappe.throw(f"{full_name} is a group, it cannot be the {account_type} account")
		frappe.db.set_value("Account", full_name, "account_type", account_type)
		return full_name
	parent = frappe.db.get_value(
		"Account",
		{"company": company, "root_type": root_type, "is_group": 1},
		"name",
		order_by="lft desc",
	)
	frappe.get_doc(
		{
			"doctype": "Account",
			"account_name": account_name,
			"company": company,
			"parent_account": parent,
			"account_type": account_type,
		}
	).insert()
	return full_name


def _clear_perpetual_inventory_cache(company: str) -> None:
	frappe.clear_document_cache("Company", company)
	(getattr(frappe.local, "enable_perpetual_inventory", None) or {}).pop(company, None)
	frappe.flags.pop("warehouse_account_map", None)
