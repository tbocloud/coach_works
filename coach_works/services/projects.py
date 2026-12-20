"""One ERPNext Project per vehicle: every job on the same vehicle (and its warranty or rework jobs) shares it."""

import frappe


def ensure_project(job: str) -> str:
	"""The Project of a job, made if no earlier job of the same vehicle has one."""
	doc = frappe.get_doc("Coach Job", job)
	if doc.project:
		return doc.project

	if doc.original_job:
		project = frappe.db.get_value("Coach Job", doc.original_job, "project")
		if project:
			return project

	if doc.customer_vehicle:
		project = frappe.db.get_value(
			"Coach Job",
			{
				"customer_vehicle": doc.customer_vehicle,
				"project": ["is", "set"],
				"name": ["!=", doc.name],
			},
			"project",
			order_by="creation asc",
		)
		if project:
			return project

	project = frappe.get_doc(
		{
			"doctype": "Project",
			"project_name": doc.title or doc.name,
			"company": frappe.db.get_single_value("Coach Works Settings", "company"),
			"customer": doc.customer,
			"coach_job": doc.name,
		}
	)
	# the person submitting an order may not be allowed to create Projects
	project.insert(ignore_permissions=True)
	return project.name
