"""Per-company settings of Coach Works: stores, accounts and WIP warehouses."""

import frappe
from frappe import _
from frappe.model.document import Document


def get_company_settings(company: str) -> frappe._dict:
	"""The stores and accounts of `company`: its Company Stores row, else the old single fields
	when `company` is the Default Company."""
	settings = frappe.get_cached_doc("Coach Works Settings")
	row = next((r for r in settings.company_stores if r.company == company), None)
	if row:
		return frappe._dict(
			company=company,
			default_store=row.default_store,
			fg_warehouse=row.fg_warehouse,
			warranty_expense_account=row.warranty_expense_account,
			stores=[row.default_store] if row.default_store else [],
		)
	if company and company == settings.company:
		stores = [r.warehouse for r in settings.store_warehouses]
		if settings.default_store and settings.default_store not in stores:
			stores.append(settings.default_store)
		return frappe._dict(
			company=company,
			default_store=settings.default_store,
			fg_warehouse=settings.fg_warehouse,
			warranty_expense_account=settings.warranty_expense_account,
			stores=stores,
		)
	frappe.throw(_("Set the stores for {0} in Coach Works Settings.").format(company))


def wip_for(company: str, workstation: str | None) -> str | None:
	"""The WIP warehouse of `workstation` for `company`: its Work Stores row, else the
	workstation's own warehouse when that belongs to `company`."""
	if not workstation:
		return None
	settings = frappe.get_cached_doc("Coach Works Settings")
	for row in settings.work_stores:
		if row.company == company and row.workstation == workstation:
			return row.wip_warehouse
	warehouse = frappe.db.get_value("Workstation", workstation, "warehouse")
	if warehouse and frappe.db.get_value("Warehouse", warehouse, "company") == company:
		return warehouse
	frappe.throw(_("Set the work store of {0} for {1} in Coach Works Settings.").format(workstation, company))


def job_company(job: str | Document) -> str:
	"""The company of a Coach Job, given by name or as a document."""
	if isinstance(job, Document):
		return job.company
	return frappe.db.get_value("Coach Job", job, "company")
