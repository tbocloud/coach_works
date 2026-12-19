import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.tests.factory import COMPANY, make_ordered_job, setup_coach_settings

ACCOUNT_NO = "50200012345678"


def make_company_bank_account() -> str:
	"""The company's default Bank Account, on a new Bank ledger."""
	if not frappe.db.exists("Bank", "_Test Coach Bank"):
		frappe.get_doc({"doctype": "Bank", "bank_name": "_Test Coach Bank"}).insert()
	ledger = frappe.db.get_value("Account", {"account_name": "_Test Coach Bank Ledger", "company": COMPANY})
	if not ledger:
		parent = frappe.db.get_value(
			"Account", {"company": COMPANY, "account_type": "Bank", "is_group": 1}, "name"
		) or frappe.db.get_value("Account", {"company": COMPANY, "root_type": "Asset", "is_group": 1})
		ledger = (
			frappe.get_doc(
				{
					"doctype": "Account",
					"account_name": "_Test Coach Bank Ledger",
					"company": COMPANY,
					"parent_account": parent,
					"account_type": "Bank",
				}
			)
			.insert()
			.name
		)
	return (
		frappe.get_doc(
			{
				"doctype": "Bank Account",
				"account_name": "_Test Coach Current Account",
				"bank": "_Test Coach Bank",
				"is_company_account": 1,
				"is_default": 1,
				"company": COMPANY,
				"account": ledger,
				"bank_account_no": ACCOUNT_NO,
				"branch_code": "TEST0001234",
			}
		)
		.insert()
		.name
	)


class TestPrintFormats(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		self.job, _estimate, self.sales_order = make_ordered_job()
		self.quotation = frappe.db.get_value("Quotation", {"coach_job": self.job.name, "docstatus": 1})

	def render(self):
		return {
			"Unicorn Quotation": frappe.get_print(
				"Quotation", self.quotation, print_format="Unicorn Quotation"
			),
			"Proforma Invoice": frappe.get_print(
				"Sales Order", self.sales_order, print_format="Proforma Invoice"
			),
		}

	def test_formats_render_without_a_bank_account(self):
		frappe.db.set_value("Bank Account", {"company": COMPANY}, "is_default", 0)
		for name, html in self.render().items():
			self.assertIn(self.job.customer, html, name)

	def test_formats_show_the_default_bank_account(self):
		make_company_bank_account()
		for name, html in self.render().items():
			self.assertIn(ACCOUNT_NO, html, name)
