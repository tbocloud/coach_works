"""Roles used by Coach Works. `sync_roles` creates any that are missing."""

import frappe

ROLES = ["Coach Manager", "Coach Office", "Coach Supervisor", "Coach Worker"]


def sync_roles():
	for role in ROLES:
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(
				ignore_permissions=True, ignore_if_duplicate=True
			)


def sync_permissions():
	"""Hourly cost is permlevel 1: Coach Manager and Coach Office may read it (and so the Employee)."""
	from frappe.permissions import add_permission

	for role in ("Coach Manager", "Coach Office"):
		for level in (0, 1):
			if not frappe.db.exists(
				"Custom DocPerm", {"parent": "Employee", "role": role, "permlevel": level, "if_owner": 0}
			):
				add_permission("Employee", role, level)
	sync_role_permissions()


FULL = ("read", "write", "create", "submit", "cancel", "delete")
WORK = ("read", "write", "create", "submit")
READ = ("read",)

MANAGER_FULL = [
	"Quotation", "Sales Order", "Delivery Note", "Sales Invoice", "Payment Entry", "Work Order",
	"Job Card", "Stock Entry", "Quality Inspection", "Project", "Customer", "Lead", "Purchase Order",
	"Subcontracting Order", "Subcontracting Receipt",
]  # fmt: skip
OFFICE_WORK = [
	"Quotation", "Sales Order", "Delivery Note", "Sales Invoice", "Payment Entry", "Customer", "Lead",
	"Work Order", "Job Card", "Stock Entry", "Purchase Order", "Subcontracting Order",
	"Subcontracting Receipt",
]  # fmt: skip
LOOKUPS = ["Item", "Warehouse", "Workstation", "Operation", "BOM"]
# the checklist a Quality Inspection is made from, and its points and sections
QC_LOOKUPS = [
	"Quality Inspection Template",
	"Quality Inspection Parameter",
	"Quality Inspection Parameter Group",
]

# role -> {doctype: ptypes}; permlevel 0 only, so cost fields (permlevel 1) stay hidden
PERMISSIONS = {
	"Coach Manager": {
		**dict.fromkeys(MANAGER_FULL, FULL),
		**dict.fromkeys([*LOOKUPS, *QC_LOOKUPS, "Supplier", "Account"], READ),
	},
	"Coach Office": {
		**dict.fromkeys(OFFICE_WORK, WORK),
		**dict.fromkeys([*LOOKUPS, "Project", "Quality Inspection", "Supplier"], READ),
	},
	"Coach Supervisor": {
		**dict.fromkeys(["Work Order", "Job Card", "Stock Entry", "Quality Inspection"], WORK),
		**dict.fromkeys(
			[*LOOKUPS, *QC_LOOKUPS, "Employee", "Project", "Customer"],
			READ,
		),
	},
	"Coach Worker": {
		"Job Card": ("read", "write"),
		"Operation": READ,
		"Workstation": READ,
	},
}


# rights an earlier version granted and that are taken back: a supervisor sees no prices
# (Sales Order, Subcontracting Order); the subcontract buttons work without the read right
REVOKED = {"Coach Supervisor": ["Sales Order", "Subcontracting Order"]}


def sync_role_permissions():
	"""Grant each Coach role its permlevel 0 rights, and take back REVOKED ones; safe to run again."""
	from frappe.permissions import add_permission, update_permission_property

	for role, doctypes in REVOKED.items():
		for doctype in doctypes:
			if frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": role}):
				frappe.db.delete("Custom DocPerm", {"parent": doctype, "role": role})
				frappe.clear_cache(doctype=doctype)

	for role, grants in PERMISSIONS.items():
		for doctype, ptypes in grants.items():
			if not frappe.get_meta(doctype).is_submittable:
				ptypes = tuple(p for p in ptypes if p not in ("submit", "cancel"))
			# the first add_permission for a doctype copies its standard perms into Custom DocPerm
			# (setup_custom_perms), so standard roles keep their access
			if not frappe.db.exists(
				"Custom DocPerm", {"parent": doctype, "role": role, "permlevel": 0, "if_owner": 0}
			):
				add_permission(doctype, role, 0)
			current = frappe.db.get_value(
				"Custom DocPerm",
				{"parent": doctype, "role": role, "permlevel": 0, "if_owner": 0},
				list(ptypes),
				as_dict=True,
			)
			for ptype in ptypes:
				if not current[ptype]:
					update_permission_property(doctype, role, 0, ptype, 1, validate=False)
