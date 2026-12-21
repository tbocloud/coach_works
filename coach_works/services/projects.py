"""One ERPNext Project per vehicle: every job on the same vehicle (and its warranty or rework jobs) in the same company shares it."""

import frappe


def ensure_project(job: str) -> str:
	"""The Project of a job, made if no earlier job of the same vehicle has one."""
	doc = frappe.get_doc("Coach Job", job)
	if doc.project:
		return doc.project

	if doc.original_job:
		original = frappe.db.get_value("Coach Job", doc.original_job, ["project", "company"], as_dict=True)
		if original and original.project and original.company == doc.company:
			return original.project

	if doc.customer_vehicle:
		project = frappe.db.get_value(
			"Coach Job",
			{
				"customer_vehicle": doc.customer_vehicle,
				"company": doc.company,
				"project": ["is", "set"],
				"name": ["!=", doc.name],
			},
			"project",
			order_by="creation asc",
		)
		if project:
			return project

	project_name = doc.title or doc.name
	if frappe.db.exists("Project", {"project_name": project_name}):
		# project names are unique: the same vehicle in another company gets the company in its name
		project_name = f"{project_name} - {doc.company}"
	project = frappe.get_doc(
		{
			"doctype": "Project",
			"project_name": project_name,
			"company": doc.company,
			"customer": doc.customer,
			"coach_job": doc.name,
		}
	)
	# the person submitting an order may not be allowed to create Projects
	project.insert(ignore_permissions=True)
	return project.name
