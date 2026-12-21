import frappe
from frappe import _
from frappe.model.document import Document


class CoachWorksSettings(Document):
	def validate(self):
		self.check_company_rows()
		self.check_work_store_rows()

	def check_company_rows(self):
		seen = set()
		for row in self.company_stores:
			if row.company in seen:
				frappe.throw(_("Row {0}: {1} is already in Company Stores.").format(row.idx, row.company))
			seen.add(row.company)
			for field in ("default_store", "fg_warehouse"):
				self.check_belongs("Warehouse", row.get(field), row.company)
			self.check_belongs("Account", row.warranty_expense_account, row.company)

	def check_work_store_rows(self):
		seen = set()
		for row in self.work_stores:
			key = (row.company, row.workstation)
			if key in seen:
				frappe.throw(
					_("Row {0}: {1} is already set for {2}.").format(row.idx, row.workstation, row.company)
				)
			seen.add(key)
			self.check_belongs("Warehouse", row.wip_warehouse, row.company)

	@staticmethod
	def check_belongs(doctype: str, name: str | None, company: str):
		if not name:
			return
		owner = frappe.db.get_value(doctype, name, "company")
		if owner != company:
			frappe.throw(_("{0} belongs to {1}, not {2}.").format(name, owner, company))
