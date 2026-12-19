import frappe

from coach_works.setup.roles import sync_roles

# children first, so no child row is left without its parent's DocType
V1_DOCTYPES = [
	"Job Work Charge",
	"Job Work Stage Log",
	"Coach Work Order",
	"Coach Work Vehicle",
	"Coach Work Settings",
]
V1_REPORTS = ["Jobs In Progress", "Jobs Ready for Delivery", "Vehicle Job History"]
# old role -> the role its holders get now
V1_ROLES = {"Job Work Manager": "Coach Manager", "Job Work User": "Coach Office"}


def execute():
	"""Remove the v1 DocTypes, reports, custom fields and roles. Safe to run twice."""
	remove_reports()
	remove_doctypes()
	remove_custom_fields()
	move_roles()
	migrate_stages()
	# the dashboard Page kept v1's "modified" date on some sites, so migrate may skip its JSON:
	# load it again so its roles are the Coach roles
	frappe.reload_doc("job_work", "page", "coach_works_dashboard", force=True)


def remove_reports():
	for report in V1_REPORTS:
		# v2 has its own "Jobs In Progress" (on Coach Job), synced before this patch runs: keep it
		if frappe.db.get_value("Report", report, "ref_doctype") in V1_DOCTYPES:
			frappe.delete_doc("Report", report, force=True, ignore_permissions=True)


def remove_doctypes():
	for doctype in V1_DOCTYPES:
		if not frappe.db.exists("DocType", doctype):
			continue
		# the controllers are gone from disk, so rows are deleted directly, not through the documents
		if frappe.db.table_exists(doctype):
			frappe.db.delete(doctype)
		frappe.db.delete("Singles", {"doctype": doctype})
		frappe.db.delete("Version", {"ref_doctype": doctype})
		frappe.db.delete("Comment", {"reference_doctype": doctype})
		frappe.db.delete("DocShare", {"share_doctype": doctype})
		frappe.delete_doc("DocType", doctype, force=True, ignore_permissions=True)


def remove_custom_fields():
	for name in frappe.get_all("Custom Field", filters={"fieldname": "coach_work_order"}, pluck="name"):
		frappe.delete_doc("Custom Field", name, force=True, ignore_permissions=True)


def move_roles():
	sync_roles()
	for old, new in V1_ROLES.items():
		if not frappe.db.exists("Role", old):
			continue
		# users and role profiles keep their access under the new role
		for parenttype in ("User", "Role Profile"):
			for parent in frappe.get_all(
				"Has Role", filters={"role": old, "parenttype": parenttype}, pluck="parent"
			):
				if frappe.db.exists("Has Role", {"parent": parent, "parenttype": parenttype, "role": new}):
					continue
				frappe.get_doc(
					{
						"doctype": "Has Role",
						"parent": parent,
						"parenttype": parenttype,
						"parentfield": "roles",
						"role": new,
					}
				).insert(ignore_permissions=True)
			frappe.db.delete("Has Role", {"role": old, "parenttype": parenttype})
		move_page_roles(old, new)
		frappe.db.delete("Custom DocPerm", {"role": old})
		frappe.delete_doc("Role", old, force=True, ignore_permissions=True)


def move_page_roles(old, new):
	"""A page's row (or its Custom Role's row) for the old role moves to the new role, or goes if it has both."""
	for row in frappe.get_all(
		"Has Role",
		filters={"role": old, "parenttype": ["in", ("Page", "Custom Role")]},
		fields=["name", "parent", "parenttype"],
	):
		if frappe.db.exists("Has Role", {"parent": row.parent, "parenttype": row.parenttype, "role": new}):
			frappe.db.delete("Has Role", {"name": row.name})
		else:
			frappe.db.set_value("Has Role", row.name, "role", new, update_modified=False)


# v1 stage -> v2 stage
V1_STAGE_RENAMES = {"Approved": "Ordered", "Build": "In Work"}
V1_STAGES_DROPPED = ["Paint / Finishing"]


def migrate_stages():
	"""Give an existing site's v1 stages their v2 names. `sync_work_stages` then sets the order."""
	for old, new in V1_STAGE_RENAMES.items():
		if frappe.db.exists("Work Stage", old) and not frappe.db.exists("Work Stage", new):
			frappe.rename_doc("Work Stage", old, new, force=True, show_alert=False)
			frappe.db.set_value("Work Stage", new, "stage_name", new)
	for stage in V1_STAGES_DROPPED:
		# the v1 jobs are gone, so nothing refers to it
		if frappe.db.exists("Work Stage", stage):
			frappe.delete_doc("Work Stage", stage, force=True, ignore_permissions=True)
	from coach_works.install import sync_work_stages

	sync_work_stages()
