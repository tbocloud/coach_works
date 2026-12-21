import frappe


def execute():
	"""Every Coach Job and Build Estimate gets a company; the old single-company stores become a row.

	A job takes its Sales Order's company, else the Default Company of Coach Works Settings, else
	the Global Defaults company. With none of those, the job is left alone.
	"""
	settings = frappe.get_single("Coach Works Settings")
	fallback = settings.get("company") or frappe.db.get_single_value("Global Defaults", "default_company")

	for job in frappe.get_all(
		"Coach Job", filters={"company": ("is", "not set")}, fields=["name", "sales_order"]
	):
		company = None
		if job.sales_order:
			company = frappe.db.get_value("Sales Order", job.sales_order, "company")
		company = company or fallback
		if company:
			frappe.db.set_value("Coach Job", job.name, "company", company, update_modified=False)

	for estimate in frappe.get_all(
		"Build Estimate", filters={"company": ("is", "not set")}, fields=["name", "coach_job"]
	):
		company = (
			frappe.db.get_value("Coach Job", estimate.coach_job, "company") if estimate.coach_job else None
		)
		if company:
			frappe.db.set_value("Build Estimate", estimate.name, "company", company, update_modified=False)

	add_company_row(settings)


def add_company_row(settings) -> None:
	"""One Company Stores row from the old single fields, when there are no rows yet."""
	if settings.get("company_stores") or not settings.get("company"):
		return
	row = settings.append(
		"company_stores",
		{
			"company": settings.company,
			"default_store": settings.get("default_store"),
			"fg_warehouse": settings.get("fg_warehouse"),
			"warranty_expense_account": settings.get("warranty_expense_account"),
		},
	)
	# inserted directly: an old value that no longer validates must not stop migrate
	row.name = frappe.generate_hash(length=10)
	row.db_insert()
	frappe.clear_cache(doctype="Coach Works Settings")
