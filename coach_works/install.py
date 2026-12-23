"""Defaults a fresh site needs: roles, custom fields, work stages, vehicle types, settings and QC templates.

Most of it only fills what is missing. The exceptions: the built-in work stages always get the
app's order, job status and colour back (`sync_work_stages`), and the Coach roles' permissions
are granted again, with the rights listed in `roles.REVOKED` taken away.
"""

import os

import frappe
from frappe.query_builder.functions import IfNull

from coach_works.dashboards import cockpit
from coach_works.setup import custom_fields, hidden_fields, qc_templates, sidebars
from coach_works.setup.roles import sync_permissions, sync_roles

# (stage, colour, job status)
STAGES = [
	("Enquiry", "#868e96", "Open"),
	("Estimating", "#adb5bd", "Open"),
	("Quoted", "#7c3aed", "Open"),
	("Ordered", "#2490ef", "Open"),
	("In Work", "#f59f00", "Open"),
	("Quality Check", "#e8590c", "Open"),
	("Ready", "#0ca678", "Open"),
	("Delivered", "#495057", "Closed"),
	("Cancelled", "#c92a2a", "Cancelled"),
]

PAYMENT_TERMS_TEMPLATE = "Coach Works 60-20-20"
# (term, share of the total, days after the invoice date). Delivery is due at the end of the build.
PAYMENT_TERMS = [
	("Coach Works Advance", 60, 0),
	("Coach Works Equipment", 20, 20),
	("Coach Works Delivery", 20, 60),
]
BUILD_ITEM_GROUP = "Coach Works Build"
# workers who may log time at one Workstation at the same moment (see sync_workstation_capacity)
WORKSTATION_CAPACITY = 50
QUOTATION_PRINT_FORMAT = "Unicorn Quotation"
# bodies (including cabs) for motor vehicles, 8 digits: GST Settings may ask for at least 6
DEFAULT_HSN_CODE = "87079000"
# the first default, refused where GST Settings asks for 6 digits or more
OLD_DEFAULT_HSN_CODE = "8707"

VEHICLE_TYPES = [
	"Food Truck",
	"Mini Food Truck",
	"Hearse Van",
	"Mobile ATM",
	"Car Customization",
	"Side Wheel Fixing",
]


def after_install():
	after_migrate()


def after_migrate():
	sync_module_def()
	sync_roles()
	custom_fields.apply()
	hidden_fields.apply()
	sync_permissions()
	sync_work_stages()
	sync_vehicle_types()
	sync_item_group()
	sync_payment_terms()
	sync_settings()
	sync_workstation_capacity()
	# after custom_fields.apply: each parameter group carries its operation
	qc_templates.sync()
	cockpit.after_migrate()
	sidebars.apply()
	rebuild_global_search()


SEARCH_DOCTYPES = ["Coach Job", "Customer Vehicle", "Build Estimate", "Build Template"]


def rebuild_global_search():
	"""Index existing records of the searchable DocTypes once: only where __global_search has no row for it."""
	from frappe.utils.global_search import rebuild_for_doctype

	try:
		sync_global_search_settings()
	except Exception:
		# a stale row naming a deleted DocType must not stop bench migrate
		frappe.log_error(title="Coach Works global search settings")
	table = frappe.qb.Table("__global_search")
	for doctype in SEARCH_DOCTYPES:
		try:
			if not frappe.db.exists("DocType", doctype):
				continue
			indexed = frappe.qb.from_(table).select(table.name).where(table.doctype == doctype).limit(1).run()
			if not indexed:
				rebuild_for_doctype(doctype)
		except Exception:
			frappe.log_error(title="Coach Works global search settings")


def sync_global_search_settings():
	"""Frappe searches only the DocTypes listed in Global Search Settings, so add ours when missing."""
	settings = frappe.get_single("Global Search Settings")
	listed = {row.document_type for row in settings.allowed_in_global_search}
	missing = [dt for dt in SEARCH_DOCTYPES if dt not in listed and frappe.db.exists("DocType", dt)]
	if not missing:
		return
	for doctype in missing:
		settings.append("allowed_in_global_search", {"document_type": doctype})
	settings.save()


def sync_workstation_capacity():
	"""Several workers log time at one place at the same moment.

	ERPNext checks Job Card time logs for overlap per Workstation against its Production Capacity
	(default 1), for every employee together, and has no setting to turn that off. A capacity of 1
	would refuse the second worker's log, so a place with 0 or 1 gets WORKSTATION_CAPACITY.
	A capacity set above 1 is kept.
	"""
	workstation = frappe.qb.DocType("Workstation")
	(
		frappe.qb.update(workstation)
		.set(workstation.production_capacity, WORKSTATION_CAPACITY)
		.where(IfNull(workstation.production_capacity, 0) <= 1)
	).run()
	# ERPNext reads the capacity through the document cache
	frappe.clear_document_cache("Workstation")


def sync_module_def():
	"""A module first created over the API was marked custom; once the app is installed it is not."""
	module_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "job_work")
	if os.path.isdir(module_path) and frappe.db.exists("Module Def", "Job Work"):
		frappe.db.set_value("Module Def", "Job Work", "custom", 0)


def sync_work_stages():
	"""Create missing stages; bring existing ones in line with STAGES (order, status, colour)."""
	for idx, (stage, color, status) in enumerate(STAGES, start=1):
		if frappe.db.exists("Work Stage", stage):
			frappe.db.set_value(
				"Work Stage",
				stage,
				{"sequence": idx * 10, "job_status": status, "color": color},
				update_modified=False,
			)
			continue
		frappe.get_doc(
			{
				"doctype": "Work Stage",
				"stage_name": stage,
				"color": color,
				"job_status": status,
				"sequence": idx * 10,
			}
		).insert(ignore_permissions=True, ignore_if_duplicate=True)


def sync_vehicle_types():
	for vehicle_type in VEHICLE_TYPES:
		if not frappe.db.exists("Vehicle Type", vehicle_type):
			frappe.get_doc({"doctype": "Vehicle Type", "vehicle_type": vehicle_type}).insert(
				ignore_permissions=True, ignore_if_duplicate=True
			)


def sync_item_group():
	"""Needs the root "All Item Groups", which the setup wizard creates; skipped on a bare install."""
	if frappe.db.exists("Item Group", "All Item Groups") and not frappe.db.exists(
		"Item Group", BUILD_ITEM_GROUP
	):
		frappe.get_doc(
			{
				"doctype": "Item Group",
				"item_group_name": BUILD_ITEM_GROUP,
				"parent_item_group": "All Item Groups",
				"is_group": 0,
			}
		).insert(ignore_permissions=True, ignore_if_duplicate=True)


def sync_payment_terms():
	for term, portion, days in PAYMENT_TERMS:
		if not frappe.db.exists("Payment Term", term):
			frappe.get_doc(
				{
					"doctype": "Payment Term",
					"payment_term_name": term,
					"invoice_portion": portion,
					"due_date_based_on": "Day(s) after invoice date",
					"credit_days": days,
				}
			).insert(ignore_permissions=True, ignore_if_duplicate=True)
	if frappe.db.exists("Payment Terms Template", PAYMENT_TERMS_TEMPLATE):
		return
	template = frappe.get_doc({"doctype": "Payment Terms Template", "template_name": PAYMENT_TERMS_TEMPLATE})
	for term, portion, days in PAYMENT_TERMS:
		template.append(
			"terms",
			{
				"payment_term": term,
				"invoice_portion": portion,
				"due_date_based_on": "Day(s) after invoice date",
				"credit_days": days,
			},
		)
	template.insert(ignore_permissions=True, ignore_if_duplicate=True)


def sync_settings():
	"""The item group has no default in the DocType: singles are saved before it exists."""
	settings = frappe.get_single("Coach Works Settings")
	changed = False
	if not settings.company:
		settings.company = frappe.defaults.get_global_default("company") or frappe.db.get_value(
			"Company", {}, "name"
		)
		changed = bool(settings.company)
	if not settings.body_work_item_group and frappe.db.exists("Item Group", BUILD_ITEM_GROUP):
		settings.body_work_item_group = BUILD_ITEM_GROUP
		changed = True
	if not settings.default_hsn_code or settings.default_hsn_code == OLD_DEFAULT_HSN_CODE:
		# a site saved before the field existed has no value stored, so the field default never applies
		settings.default_hsn_code = DEFAULT_HSN_CODE
		changed = True
	if not settings.quotation_print_format and frappe.db.exists("Print Format", QUOTATION_PRINT_FORMAT):
		settings.quotation_print_format = QUOTATION_PRINT_FORMAT
		changed = True
	if changed:
		settings.flags.ignore_permissions = True
		settings.save()
