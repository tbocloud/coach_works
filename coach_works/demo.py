"""Demo data for Unicorn Coach Works: masters, stock and one job at each stage.

`load_demo_data` runs on the company in Coach Works Settings (else the default company). Every
job is driven through the same service functions the form buttons call, so its estimate,
quotation, order, Work Order, Job Cards, stock, Quality Inspection, delivery and invoice are
the real thing.

It is safe to run again: masters are made only when missing, the stock is received once, and a
job is made only when its customer has no job of that type yet. An existing record is never
changed, and Coach Works Settings only get their blank fields filled.

All customers end in "(Demo)" and every vehicle number has "DEMO" in it.
"""

from datetime import timedelta

import erpnext
import frappe
from frappe import _
from frappe.utils import add_days, get_datetime, nowdate

from coach_works.install import BUILD_ITEM_GROUP, DEFAULT_HSN_CODE, OLD_DEFAULT_HSN_CODE, sync_item_group
from coach_works.services.company import get_company_settings

MATERIAL_ITEM_GROUP = "Coach Works Materials"
STOCK_REMARK = "Coach Works demo stock"
WAGES = "Wages"

MAIN_STORE = "Main Store"
ELECTRICAL_STORE = "Electrical Store"
PAINT_STORE = "Paint Store"
STORES = (MAIN_STORE, ELECTRICAL_STORE, PAINT_STORE)
FINISHED_STORE = "Finished Builds"

# workstation -> its work-in-progress warehouse
WORKSTATIONS = {
	"Fabrication Shed": "Fabrication Shed WIP",
	"Paint Shed": "Paint Shed WIP",
	"Electrical Bay": "Electrical Bay WIP",
}
# workstation -> hourly running cost (Wages)
WORKSTATION_RATES = {"Fabrication Shed": 300, "Paint Shed": 350, "Electrical Bay": 280}

# the operations of the Quality Check sections (setup/qc_templates.SECTION_OPERATIONS) -> workstation
OPERATIONS = {
	"Fabrication": "Fabrication Shed",
	"Doors & Locks": "Fabrication Shed",
	"Plumbing": "Fabrication Shed",
	"Gas": "Fabrication Shed",
	"Interior": "Fabrication Shed",
	"Electrical": "Electrical Bay",
	"Paint": "Paint Shed",
}
WORK_DONE_OPTIONS = {
	"Fabrication": ["Frame welding", "Body panelling", "Grinding and finishing"],
	"Doors & Locks": ["Door fitting", "Hinge welding", "Lock fitting"],
	"Plumbing": ["Water tank fitting", "Pipe laying", "Leak test"],
	"Gas": ["Stove fitting", "Gas line fitting", "Gas leak test"],
	"Interior": ["Counter fitting", "Plywood work", "Table top fitting"],
	"Electrical": ["Wiring", "Light fitting", "Testing"],
	"Paint": ["Primer coat", "Final coat", "Touch-up"],
}
# the store an operation takes its materials from; the rest come from the Main Store
OPERATION_STORE = {"Electrical": ELECTRICAL_STORE, "Paint": PAINT_STORE}

# item code -> (item name, rate)
MATERIALS = {
	"CWM-MS-TUBE": ("MS Square Tube 25x25 mm (6 m)", 950),
	"CWM-MS-SHEET": ("MS Sheet 1.2 mm (8x4 ft)", 2800),
	"CWM-ACP-SHEET": ("ACP Sheet 3 mm (8x4 ft)", 2400),
	"CWM-HINGE": ("SS Door Hinge", 180),
	"CWM-T-LOCK": ("T-Handle Door Lock", 650),
	"CWM-AIR-SHOCK": ("Door Air Shock", 450),
	"CWM-PVC-PIPE": ("PVC Pipe 1/2 inch (3 m)", 220),
	"CWM-WATER-TANK": ("Water Tank 100 L", 3200),
	"CWM-WASH-BASIN": ("SS Wash Basin", 2100),
	"CWM-STOVE": ("Two Burner Commercial Stove", 5400),
	"CWM-GAS-HOSE": ("LPG Hose with Regulator", 850),
	"CWM-WIRE": ("Copper Wire 2.5 sq mm (90 m coil)", 2600),
	"CWM-LED-STRIP": ("LED Strip Light (5 m)", 550),
	"CWM-SWITCH-BOARD": ("Switch Board with Sockets", 900),
	"CWM-LED-PANEL": ("Outdoor LED Display Panel", 4800),
	"CWM-PLYWOOD": ("Marine Plywood 12 mm (8x4 ft)", 3400),
	"CWM-SS-TABLE": ("SS Table Top Sheet", 4200),
	"CWM-PRIMER": ("Red Oxide Primer (4 L)", 1100),
	"CWM-PU-PAINT": ("PU Paint (4 L)", 2900),
}
# received stock per item: enough for this many of the largest use in any template
STOCK_MULTIPLE = 8

SUPERVISOR = "Biju Mathew (Demo)"
EMPLOYEES = [
	{
		"name": "Rajesh Kumar (Demo)",
		"first_name": "Rajesh",
		"last_name": "Kumar (Demo)",
		"hourly_cost": 250,
		"worker": 1,
	},
	{
		"name": "Anil Joseph (Demo)",
		"first_name": "Anil",
		"last_name": "Joseph (Demo)",
		"hourly_cost": 275,
		"worker": 1,
	},
	{
		"name": "Suresh Nair (Demo)",
		"first_name": "Suresh",
		"last_name": "Nair (Demo)",
		"hourly_cost": 225,
		"worker": 1,
	},
	{"name": SUPERVISOR, "first_name": "Biju", "last_name": "Mathew (Demo)", "hourly_cost": 350, "worker": 0},
]
# operation -> the worker who logs its time
OPERATION_WORKER = {
	"Fabrication": "Rajesh Kumar (Demo)",
	"Doors & Locks": "Rajesh Kumar (Demo)",
	"Interior": "Rajesh Kumar (Demo)",
	"Plumbing": "Anil Joseph (Demo)",
	"Gas": "Anil Joseph (Demo)",
	"Electrical": "Anil Joseph (Demo)",
	"Paint": "Suresh Nair (Demo)",
}

FOOD_TRUCK = "Food Truck – Tata Ace"  # noqa: RUF001
LED_TRUCK = "LED Truck – Veero 10 ft"  # noqa: RUF001
FOOD_CART = "Food Cart 6 ft"
LED_TRUCK_TYPE = "LED Truck"

# template -> details; operations are in work order: (operation, planned hours, [(item, qty)])
TEMPLATES = {
	FOOD_TRUCK: {
		"vehicle_type": "Food Truck",
		"chassis_model": "Tata Ace Gold",
		"qc_template": "Coach Works Food Truck QC",
		"price": 595000,
		"description": "Food truck body on Tata Ace Gold, with kitchen, water, gas and lights",
		"operations": [
			("Fabrication", 40, [("CWM-MS-TUBE", 12), ("CWM-MS-SHEET", 6), ("CWM-ACP-SHEET", 6)]),
			("Doors & Locks", 8, [("CWM-HINGE", 8), ("CWM-T-LOCK", 4), ("CWM-AIR-SHOCK", 4)]),
			("Plumbing", 6, [("CWM-PVC-PIPE", 6), ("CWM-WATER-TANK", 1), ("CWM-WASH-BASIN", 1)]),
			("Gas", 4, [("CWM-STOVE", 1), ("CWM-GAS-HOSE", 1)]),
			("Electrical", 10, [("CWM-WIRE", 2), ("CWM-LED-STRIP", 4), ("CWM-SWITCH-BOARD", 2)]),
			("Interior", 16, [("CWM-PLYWOOD", 4), ("CWM-SS-TABLE", 2)]),
			("Paint", 12, [("CWM-PRIMER", 3), ("CWM-PU-PAINT", 4)]),
		],
	},
	LED_TRUCK: {
		"vehicle_type": LED_TRUCK_TYPE,
		"chassis_model": "Mahindra Veero",
		"qc_template": "Coach Works Vehicle QC",
		"price": 425000,
		"description": "10 ft LED display body on Mahindra Veero",
		"operations": [
			("Fabrication", 30, [("CWM-MS-TUBE", 10), ("CWM-MS-SHEET", 4), ("CWM-ACP-SHEET", 4)]),
			("Doors & Locks", 6, [("CWM-HINGE", 4), ("CWM-T-LOCK", 2), ("CWM-AIR-SHOCK", 2)]),
			("Electrical", 16, [("CWM-WIRE", 3), ("CWM-LED-PANEL", 12), ("CWM-SWITCH-BOARD", 1)]),
			("Paint", 10, [("CWM-PRIMER", 2), ("CWM-PU-PAINT", 3)]),
		],
	},
	FOOD_CART: {
		"vehicle_type": None,
		"chassis_model": None,
		"qc_template": "Coach Works Food Cart QC",
		"price": 185000,
		"description": "6 ft food cart with sink, stove and lights",
		"operations": [
			("Fabrication", 16, [("CWM-MS-TUBE", 6), ("CWM-MS-SHEET", 3), ("CWM-ACP-SHEET", 3)]),
			("Plumbing", 4, [("CWM-PVC-PIPE", 3), ("CWM-WATER-TANK", 1), ("CWM-WASH-BASIN", 1)]),
			("Gas", 3, [("CWM-STOVE", 1), ("CWM-GAS-HOSE", 1)]),
			("Electrical", 4, [("CWM-WIRE", 1), ("CWM-LED-STRIP", 2), ("CWM-SWITCH-BOARD", 1)]),
			("Paint", 6, [("CWM-PRIMER", 1), ("CWM-PU-PAINT", 2)]),
		],
	},
}

# one job per stage, in the order they are made. Vehicle numbers are Kerala style with DEMO in them.
JOBS = [
	{
		"customer": "Malabar Bites (Demo)",
		"stage": "Enquiry",
		"job_type": "New Build",
		"template": FOOD_TRUCK,
		"vehicle": "KL-11-DEMO-1001",
		"lead": {
			"first_name": "Arun",
			"last_name": "Menon (Demo)",
			"email_id": "malabar.bites.demo@example.com",
		},
	},
	{
		"customer": "Kochi Street Eats (Demo)",
		"stage": "Estimating",
		"job_type": "New Build",
		"template": FOOD_TRUCK,
		"vehicle": "KL-07-DEMO-1002",
	},
	{
		"customer": "Thrissur Tiffin House (Demo)",
		"stage": "Quoted",
		"job_type": "Job Work",
		"template": FOOD_CART,
		"what_is_built": "Food Cart 6 ft",
	},
	{
		"customer": "Calicut Chai Point (Demo)",
		"stage": "Ordered",
		"job_type": "New Build",
		"template": FOOD_TRUCK,
		"vehicle": "KL-11-DEMO-1004",
	},
	{
		"customer": "Vembanad Events (Demo)",
		"stage": "In Work",
		"job_type": "New Build",
		"template": LED_TRUCK,
		"vehicle": "KL-04-DEMO-1005",
		"additional_work": {
			"description": "Two extra LED panels on the rear door",
			"price": 45000,
			"operation": "Electrical",
			"planned_hours": 4,
			"materials": [("CWM-LED-PANEL", 2), ("CWM-WIRE", 1)],
		},
	},
	{
		"customer": "Alleppey Snack Shack (Demo)",
		"stage": "Quality Check",
		"job_type": "Job Work",
		"template": FOOD_CART,
		"what_is_built": "Food Cart 6 ft",
	},
	{
		"customer": "Munnar Momos (Demo)",
		"stage": "Ready",
		"job_type": "New Build",
		"template": FOOD_TRUCK,
		"vehicle": "KL-06-DEMO-1007",
	},
	{
		"customer": "Kannur Kitchen Co (Demo)",
		"stage": "Delivered",
		"job_type": "New Build",
		"template": FOOD_TRUCK,
		"vehicle": "KL-13-DEMO-1008",
	},
	{
		"customer": "Palakkad Pickles (Demo)",
		"stage": "Cancelled",
		"job_type": "New Build",
		"template": LED_TRUCK,
		"vehicle": "KL-09-DEMO-1009",
		"reject_reason": "Customer postponed the purchase to next year",
	},
]
# free warranty work on the delivered food truck (needs perpetual inventory for the write-off)
WARRANTY_JOB = {
	"customer": "Kannur Kitchen Co (Demo)",
	"job_type": "Warranty Service",
	"original_stage": "Delivered",
	"issue": ("Doors & Locks", "Rear door lock jams when closing"),
	"operations": [
		("Doors & Locks", 3, [("CWM-T-LOCK", 1), ("CWM-HINGE", 2)]),
		("Paint", 2, [("CWM-PU-PAINT", 1)]),
	],
}
# the job flow, in order; Cancelled is reached from Quoted
FLOW = ["Enquiry", "Estimating", "Quoted", "Ordered", "In Work", "Quality Check", "Ready", "Delivered"]
# what the demo user needs to make every record of the demo
NEEDED_RIGHTS = (
	"Coach Job",
	"Build Template",
	"Build Estimate",
	"Customer",
	"Customer Vehicle",
	"Lead",
	"Item",
	"Warehouse",
	"Workstation",
	"Operation",
	"Employee",
	"Quotation",
	"Sales Order",
	"Work Order",
	"Job Card",
	"Stock Entry",
	"Quality Inspection",
	"Delivery Note",
	"Sales Invoice",
)


@frappe.whitelist()
def load_demo_data() -> dict:
	"""Make the demo masters, stock and jobs that are missing. Returns what was made and any notes."""
	frappe.only_for("System Manager")
	_refuse_missing_rights()

	run = frappe._dict(created=[], notes=[])
	run.company = _company(run)
	run.abbr = frappe.get_cached_value("Company", run.company, "abbr")

	_make_masters(run)
	_receive_stock(run)
	for slot, row in enumerate(JOBS):
		if find_job(row):
			continue
		_make_job(run, row, slot)
	_make_warranty_job(run, slot=len(JOBS))

	for note in run.notes:
		print(note)
	return {"company": run.company, "created": run.created, "notes": run.notes}


def find_job(row: dict) -> str | None:
	"""The demo job of a JOBS (or WARRANTY_JOB) row, found by its customer and job type."""
	customer = _customer_id(row["customer"])
	if not customer:
		return None
	return frappe.db.get_value(
		"Coach Job", {"customer": customer, "job_type": row["job_type"]}, "name", order_by="creation asc"
	)


# ---------------------------------------------------------------- checks and settings


def _refuse_missing_rights() -> None:
	"""A plain message before anything is made, rather than a permission error half way."""
	if frappe.session.user == "Administrator":
		return
	missing = [doctype for doctype in NEEDED_RIGHTS if not frappe.has_permission(doctype, "create")]
	if missing:
		frappe.throw(
			_("Run the demo as Administrator, or give your user the right to create: {0}").format(
				", ".join(missing)
			),
			frappe.PermissionError,
			title=_("Not allowed"),
		)


def _company(run) -> str:
	settings = frappe.get_single("Coach Works Settings")
	company = settings.company or frappe.defaults.get_global_default("company")
	if not company:
		frappe.throw(_("Set the company in Coach Works Settings first"), title=_("Settings missing"))
	return company


def _fill_settings(run) -> None:
	"""Fill only the blank settings the demo needs, and add the demo stores to the store list."""
	settings = frappe.get_single("Coach Works Settings")
	changed = []
	if not settings.company:
		settings.company = run.company
		changed.append("company")
	if not settings.body_work_item_group:
		sync_item_group()
		settings.body_work_item_group = BUILD_ITEM_GROUP
		changed.append("item group for builds")
	if not settings.default_hsn_code or settings.default_hsn_code == OLD_DEFAULT_HSN_CODE:
		settings.default_hsn_code = DEFAULT_HSN_CODE
		changed.append("HSN code for build items")
	# the company's Company Stores row when it has one, else the old single fields
	stores = next((row for row in settings.company_stores if row.company == run.company), settings)
	if not stores.default_store:
		stores.default_store = run.main_store
		changed.append("default store")
	if not stores.fg_warehouse:
		finished = f"Finished Goods - {run.abbr}"
		if not frappe.db.exists("Warehouse", finished):
			finished = _warehouse(run, FINISHED_STORE)
		stores.fg_warehouse = finished
		changed.append("finished goods store")
	listed = {row.warehouse for row in settings.get("store_warehouses") or []}
	for store in STORES:
		warehouse = f"{store} - {run.abbr}"
		if warehouse not in listed and warehouse != stores.default_store:
			settings.append("store_warehouses", {"warehouse": warehouse})
			changed.append(store)
	if changed:
		settings.flags.ignore_permissions = True
		settings.save()
		run.notes.append(_("Coach Works Settings filled in: {0}").format(", ".join(changed)))
	run.fg_warehouse = stores.fg_warehouse


# ---------------------------------------------------------------- masters


def _make_masters(run) -> None:
	from coach_works.setup import qc_templates

	run.main_store = _warehouse(run, MAIN_STORE)
	run.stores = {store: _warehouse(run, store) for store in STORES}
	_fill_settings(run)

	if not frappe.db.exists("Workstation Operating Component", WAGES):
		frappe.get_doc({"doctype": "Workstation Operating Component", "component_name": WAGES}).insert()
	for workstation, wip in WORKSTATIONS.items():
		_workstation(run, workstation, _warehouse(run, wip))
	for operation, workstation in OPERATIONS.items():
		_operation(run, operation, workstation)
	# the checklist sections get their operation now that the operations exist
	qc_templates.sync()

	if not frappe.db.exists("Vehicle Type", LED_TRUCK_TYPE):
		frappe.get_doc({"doctype": "Vehicle Type", "vehicle_type": LED_TRUCK_TYPE}).insert()
	_material_items(run)
	run.employees = {row["name"]: _employee(run, row) for row in EMPLOYEES}
	for template, details in TEMPLATES.items():
		_build_template(run, template, details)


def _warehouse(run, name: str) -> str:
	full_name = f"{name} - {run.abbr}"
	if frappe.db.exists("Warehouse", full_name):
		return full_name
	parent = frappe.db.get_value(
		"Warehouse", {"company": run.company, "is_group": 1}, "name", order_by="lft asc"
	)
	frappe.get_doc(
		{
			"doctype": "Warehouse",
			"warehouse_name": name,
			"company": run.company,
			"parent_warehouse": parent,
		}
	).insert()
	run.created.append(f"Warehouse {full_name}")
	return full_name


def _workstation(run, name: str, wip: str) -> None:
	if frappe.db.exists("Workstation", name):
		return
	doc = frappe.get_doc(
		{
			"doctype": "Workstation",
			"workstation_name": name,
			"warehouse": wip,
			# a shed holds more than one vehicle at a time
			"production_capacity": 3,
		}
	)
	doc.append("workstation_costs", {"operating_component": WAGES, "operating_cost": WORKSTATION_RATES[name]})
	doc.insert()
	run.created.append(f"Workstation {name}")


def _operation(run, name: str, workstation: str) -> None:
	options = "\n".join(WORK_DONE_OPTIONS[name])
	if frappe.db.exists("Operation", name):
		if not frappe.db.get_value("Operation", name, "work_done_options"):
			frappe.db.set_value("Operation", name, "work_done_options", options)
		return
	frappe.get_doc(
		{
			"doctype": "Operation",
			"name": name,
			"workstation": workstation,
			"description": name,
			"work_done_options": options,
		}
	).insert()
	run.created.append(f"Operation {name}")


def _material_items(run) -> None:
	if not frappe.db.exists("Item Group", MATERIAL_ITEM_GROUP):
		frappe.get_doc(
			{
				"doctype": "Item Group",
				"item_group_name": MATERIAL_ITEM_GROUP,
				"parent_item_group": "All Item Groups",
				"is_group": 0,
			}
		).insert()
	for code, (item_name, rate) in MATERIALS.items():
		if frappe.db.exists("Item", code):
			continue
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": item_name,
				"description": item_name,
				"item_group": MATERIAL_ITEM_GROUP,
				"stock_uom": "Nos",
				"is_stock_item": 1,
				"is_purchase_item": 1,
				# bought and used in builds, never sold on its own (so no HSN code is needed)
				"is_sales_item": 0,
				"include_item_in_manufacturing": 1,
				"valuation_rate": rate,
				"standard_rate": rate,
			}
		).insert()
		run.created.append(f"Item {code}")


def _employee(run, row: dict) -> str:
	name = frappe.db.get_value("Employee", {"employee_name": row["name"], "company": run.company})
	if name:
		return name
	doc = frappe.get_doc(
		{
			"doctype": "Employee",
			"first_name": row["first_name"],
			"last_name": row["last_name"],
			"company": run.company,
			"gender": "Male",
			"date_of_birth": "1990-01-01",
			"date_of_joining": "2022-06-01",
			"status": "Active",
		}
	).insert()
	# custom fields (setup/custom_fields.py); hourly_cost is permlevel 1
	frappe.db.set_value(
		"Employee", doc.name, {"is_coach_worker": row["worker"], "hourly_cost": row["hourly_cost"]}
	)
	run.created.append(f"Employee {row['name']}")
	return doc.name


def _operation_rows(operations) -> tuple[list, list]:
	rows, materials = [], []
	for operation, hours, items in operations:
		workstation = OPERATIONS[operation]
		rows.append(
			{
				"operation": operation,
				"workstation": workstation,
				"planned_hours": hours,
				"labour_rate": WORKSTATION_RATES[workstation],
				"execution": "In-house",
			}
		)
		for code, qty in items:
			materials.append(
				{"operation": operation, "item_code": code, "qty": qty, "rate": MATERIALS[code][1]}
			)
	return rows, materials


def _build_template(run, name: str, details: dict) -> None:
	if frappe.db.exists("Build Template", name):
		return
	operations, materials = _operation_rows(details["operations"])
	qc_template = details["qc_template"]
	frappe.get_doc(
		{
			"doctype": "Build Template",
			"template_name": name,
			"vehicle_type": details["vehicle_type"],
			"chassis_model": details["chassis_model"],
			"standard_price": details["price"],
			"qc_template": qc_template
			if frappe.db.exists("Quality Inspection Template", qc_template)
			else None,
			"operations": operations,
			"materials": materials,
			"quote_lines": [
				{
					"description": details["description"],
					"qty": 1,
					"rate": details["price"],
					"price_includes_gst": 1,
					"price_display": "Priced",
					"is_body_work": 1,
				}
			],
		}
	).insert()
	run.created.append(f"Build Template {name}")


# ---------------------------------------------------------------- stock


def _store_of(operation: str) -> str:
	return OPERATION_STORE.get(operation, MAIN_STORE)


def _receive_stock(run) -> None:
	"""One Material Receipt of every material into the store its operation takes it from."""
	if frappe.db.exists(
		"Stock Entry",
		{"company": run.company, "purpose": "Material Receipt", "remarks": STOCK_REMARK, "docstatus": 1},
	):
		return
	largest, store_of = {}, {}
	for details in [*TEMPLATES.values(), WARRANTY_JOB]:
		for operation, _hours, items in details["operations"]:
			for code, qty in items:
				largest[code] = max(largest.get(code, 0), qty)
				store_of.setdefault(code, _store_of(operation))

	company = frappe.get_cached_value(
		"Company", run.company, ["cost_center", "stock_adjustment_account"], as_dict=True
	)
	entry = frappe.new_doc("Stock Entry")
	entry.update(
		{
			"purpose": "Material Receipt",
			"company": run.company,
			"posting_date": nowdate(),
			"remarks": STOCK_REMARK,
		}
	)
	entry.set_stock_entry_type()
	for code, qty in largest.items():
		received = qty * STOCK_MULTIPLE
		row = {
			"item_code": code,
			"qty": received,
			"t_warehouse": run.stores[store_of[code]],
			"basic_rate": MATERIALS[code][1],
			"uom": "Nos",
			"stock_uom": "Nos",
			"conversion_factor": 1,
			"transfer_qty": received,
			"cost_center": company.cost_center,
			"expense_account": company.stock_adjustment_account,
		}
		# ERPNext fills what the company does not have
		entry.append("items", {key: value for key, value in row.items() if value is not None})
	entry.insert()
	entry.submit()
	run.created.append(f"Stock Entry {entry.name} (materials received)")


# ---------------------------------------------------------------- jobs


def _customer_id(customer_name: str) -> str | None:
	return frappe.db.get_value("Customer", {"customer_name": customer_name}, "name")


def _customer(run, customer_name: str) -> str:
	name = _customer_id(customer_name)
	if name:
		return name
	doc = frappe.get_doc(
		{
			"doctype": "Customer",
			"customer_name": customer_name,
			"customer_type": "Company",
			"customer_group": frappe.db.get_default("Customer Group")
			or frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
			"territory": frappe.db.get_default("Territory")
			or frappe.db.get_value("Territory", {"is_group": 0}, "name"),
		}
	).insert()
	run.created.append(f"Customer {customer_name}")
	return doc.name


def _vehicle(customer: str, row: dict, template: dict) -> str:
	name = frappe.db.get_value("Customer Vehicle", {"registration_no": row["vehicle"]})
	if name:
		return name
	return (
		frappe.get_doc(
			{
				"doctype": "Customer Vehicle",
				"customer": customer,
				"vehicle_type": template["vehicle_type"],
				"make_model": template["chassis_model"],
				"registration_status": "Permanent",
				"registration_no": row["vehicle"],
			}
		)
		.insert()
		.name
	)


def _job_from_lead(run, row: dict, template: dict) -> str:
	"""Enquiry: a Lead with Start Job pressed (make_job_from_lead), as the office does it."""
	from coach_works.job_work.doctype.coach_job.coach_job import make_job_from_lead

	lead = frappe.db.get_value("Lead", {"email_id": row["lead"]["email_id"]})
	if not lead:
		lead = (
			frappe.get_doc(
				{
					"doctype": "Lead",
					**row["lead"],
					"company_name": row["customer"],
					"vehicle_type": template["vehicle_type"],
					"chassis_model": template["chassis_model"],
				}
			)
			.insert()
			.name
		)
	job = frappe.get_doc("Coach Job", make_job_from_lead(lead))
	vehicle = frappe.get_doc("Customer Vehicle", job.customer_vehicle)
	if not vehicle.registration_no:
		vehicle.registration_status = "Permanent"
		vehicle.registration_no = row["vehicle"]
		vehicle.save()
	return job.name


def _make_job(run, row: dict, slot: int) -> None:
	from coach_works.job_work.doctype.coach_job.coach_job import make_estimate
	from coach_works.services.delivery import deliver, make_invoice
	from coach_works.services.production import get_start_plan, start_work
	from coach_works.services.selling import accept_quotation, make_quotation, reject_quotation
	from coach_works.services.stage import change_stage

	template = TEMPLATES[row["template"]]
	target = row["stage"]
	if row.get("lead"):
		job = _job_from_lead(run, row, template)
	else:
		customer = _customer(run, row["customer"])
		values = {"doctype": "Coach Job", "job_type": row["job_type"], "customer": customer}
		if row.get("vehicle"):
			values["customer_vehicle"] = _vehicle(customer, row, template)
		else:
			values["what_is_built"] = row["what_is_built"]
		job = frappe.get_doc(values).insert().name
	job_doc = frappe.get_doc("Coach Job", job)
	job_doc.update(
		{
			"build_template": row["template"],
			"priority": "Normal",
			"promised_date": add_days(nowdate(), 10 + 5 * slot),
			"supervisor": run.employees[SUPERVISOR],
		}
	)
	job_doc.save()
	run.created.append(f"Coach Job {job} ({row['customer']}, {target})")
	if target == "Enquiry":
		return

	estimate = make_estimate(job)  # the job moves to Estimating
	if target == "Estimating":
		return

	quotation = frappe.get_doc("Quotation", make_quotation(estimate))  # Quoted
	quotation.submit()
	if target == "Cancelled":
		reject_quotation(quotation.name, row["reject_reason"])
		change_stage(job, "Cancelled")
		return
	if target == "Quoted":
		return

	accept_quotation(quotation.name)  # the Sales Order moves the job to Ordered
	if target == "Ordered":
		return

	work_order = start_work(job, get_start_plan(job), run.main_store)  # In Work
	start = _start_time(slot)
	if target == "In Work":
		# the first job is done and the second one has its materials
		_work(run, work_order, start, finish=1)
		if row.get("additional_work"):
			_additional_work(run, job, row["additional_work"])
		return

	_work(run, work_order, start)  # the last job done moves the job to Quality Check
	if target == "Quality Check":
		_start_checklist(job)
		return

	_pass_quality_check(job)  # Ready
	if target == "Ready":
		return

	deliver(job)  # Delivered
	make_invoice(job)  # a draft for the office to check and submit


def _start_time(slot: int):
	"""Each job's time is logged on its own days in the past, so no worker is in two places at once."""
	return get_datetime(f"{add_days(nowdate(), -30 + 3 * slot)} 08:00:00")


def _work(run, work_order: str, start, finish: int | None = None) -> None:
	"""Log time on each job of the Work Order and finish it, in order; `finish` stops after that many.

	Start Work has issued the first job's materials; each next job gets its materials here.
	"""
	from coach_works.services.production import finish_operation, issue_materials

	operations = frappe.get_all(
		"Work Order Operation",
		filters={"parent": work_order, "parenttype": "Work Order"},
		fields=["name", "operation", "time_in_mins"],
		order_by="idx asc",
	)
	from_time = start
	for position, operation in enumerate(operations):
		card = frappe.db.get_value(
			"Job Card", {"work_order": work_order, "operation_id": operation.name, "docstatus": 0}, "name"
		)
		if not card:
			continue
		if position:
			issue_materials(card, run.stores[_store_of(operation.operation)])
		if finish is not None and position >= finish:
			return
		hours = min(max((operation.time_in_mins or 60) / 60, 1), 6)
		to_time = from_time + timedelta(hours=hours)
		doc = frappe.get_doc("Job Card", card)
		worker = OPERATION_WORKER.get(operation.operation)
		options = frappe.db.get_value("Operation", operation.operation, "work_done_options") or ""
		doc.append(
			"time_logs",
			{
				"from_time": from_time.strftime("%Y-%m-%d %H:%M:%S"),
				"to_time": to_time.strftime("%Y-%m-%d %H:%M:%S"),
				"employee": run.employees.get(worker),
				"work_done": next((line.strip() for line in options.splitlines() if line.strip()), None),
			},
		)
		doc.save()
		finish_operation(card)
		from_time = to_time + timedelta(minutes=1)


def _start_checklist(job: str) -> None:
	"""Quality Check: the draft checklist, ready for the supervisor to fill."""
	from coach_works.services.quality import start_qc

	start_qc(job)


def _pass_quality_check(job: str) -> None:
	from coach_works.services.quality import start_qc

	qi = frappe.get_doc("Quality Inspection", start_qc(job))
	for reading in qi.readings:
		reading.status = "Accepted"
	qi.overall_result = "PASS"
	qi.submit()  # a submitted PASS moves the job to Ready


def _additional_work(run, job: str, extra: dict) -> None:
	"""Additional Work quoted to the customer during the build; the office presses Accept."""
	from coach_works.job_work.doctype.coach_job.coach_job import make_estimate
	from coach_works.services.selling import make_quotation

	estimate = frappe.get_doc("Build Estimate", make_estimate(job, "Additional"))
	# the job's template filled the new estimate: additional work has its own rows
	operations, materials = _operation_rows(
		[(extra["operation"], extra["planned_hours"], extra["materials"])]
	)
	estimate.set("operations", operations)
	estimate.set("materials", materials)
	estimate.set(
		"quote_lines",
		[
			{
				"description": extra["description"],
				"qty": 1,
				"rate": extra["price"],
				"price_includes_gst": 1,
				"price_display": "Priced",
				"is_body_work": 1,
			}
		],
	)
	estimate.save()
	frappe.get_doc("Quotation", make_quotation(estimate.name)).submit()
	run.created.append(f"Additional Work quoted on {job}")


def _make_warranty_job(run, slot: int) -> None:
	"""Warranty Service on the delivered truck, closed with its cost written off."""
	from coach_works.job_work.doctype.coach_job.coach_job import make_estimate
	from coach_works.services.production import get_start_plan, start_work
	from coach_works.services.warranty import close_warranty_job

	row = WARRANTY_JOB
	if find_job(row):
		return
	if not erpnext.is_perpetual_inventory_enabled(run.company):
		run.notes.append(
			_(
				"The warranty demo job was skipped: perpetual inventory is off for {0}, so its cost cannot be written off."
			).format(run.company)
		)
		return
	if not get_company_settings(run.company).warranty_expense_account:
		run.notes.append(
			_("The warranty demo job was skipped: set the Warranty Expense Account in Coach Works Settings.")
		)
		return
	original = find_job({"customer": row["customer"], "job_type": "New Build"})
	if not original or frappe.db.get_value("Coach Job", original, "stage") != row["original_stage"]:
		run.notes.append(_("The warranty demo job was skipped: the delivered demo job is not there."))
		return

	original_doc = frappe.get_doc("Coach Job", original)
	problem_area, description = row["issue"]
	job = (
		frappe.get_doc(
			{
				"doctype": "Coach Job",
				"job_type": row["job_type"],
				"customer": original_doc.customer,
				"customer_vehicle": original_doc.customer_vehicle,
				"original_job": original,
				"supervisor": run.employees[SUPERVISOR],
				"issues": [{"problem_area": problem_area, "description": description}],
			}
		)
		.insert()
		.name
	)
	estimate = frappe.get_doc("Build Estimate", make_estimate(job))
	operations, materials = _operation_rows(row["operations"])
	estimate.set("operations", operations)
	estimate.set("materials", materials)
	estimate.save()

	work_order = start_work(job, get_start_plan(job), run.main_store)
	_work(run, work_order, _start_time(slot))
	_pass_quality_check(job)
	close_warranty_job(job)
	run.created.append(f"Coach Job {job} (warranty on {original}, Delivered)")
