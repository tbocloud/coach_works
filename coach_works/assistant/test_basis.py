import json

import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.assistant import basis, tools
from coach_works.tests.factory import make_coach_job, make_company, make_user

UNPAID = [["Sales Invoice", "status", "=", "Unpaid"]]


class TestBasis(ERPNextTestSuite):
	def test_basis_words(self):
		out = basis.answer_basis("Sales Invoice", UNPAID, shown=1, total=1)
		self.assertEqual(out["filters"], ["Status is Unpaid"])

	def test_open_link_equals(self):
		out = basis.answer_basis("Sales Invoice", UNPAID, shown=1, total=1)
		self.assertEqual(out["open"], "/app/sales-invoice?status=Unpaid")

	def test_open_link_other_operator(self):
		url = basis.list_url("Sales Invoice", [["Sales Invoice", "grand_total", ">", 5]])
		self.assertEqual(url, "/app/sales-invoice?grand_total=%5B%22%3E%22%2C+5%5D")

	def test_no_open_link_when_filter_cannot_be_put_in_url(self):
		child = [["Sales Invoice Item", "item_code", "=", "X"]]
		out = basis.answer_basis("Sales Invoice", child, shown=1, total=1)
		self.assertIsNone(out["open"])
		self.assertIsNone(basis.list_url("Sales Invoice", [["Sales Invoice", "status", "weird", "X"]]))

	def test_total_counted_as_user_when_list_is_cut(self):
		other = make_company("_Test AI Basis Co", "_TAB")
		for _ in range(2):
			make_coach_job()
		make_coach_job(company=other)
		user = make_user("ai.basis@example.com", ["Coach Office"])
		frappe.get_doc(
			{"doctype": "User Permission", "user": user, "allow": "Company", "for_value": other}
		).insert(ignore_permissions=True)
		original = frappe.session.user
		frappe.set_user(user)
		self.addCleanup(frappe.set_user, original)
		visible = len(frappe.get_list("Coach Job", pluck="name", limit_page_length=0))
		tools.start_basis()
		rows = tools._find_records("Coach Job", limit=1)
		entry = tools.collect_basis()[0]
		self.assertEqual(len(rows), 1)
		self.assertEqual(entry["shown"], 1)
		self.assertEqual(entry["total"], visible)

	def test_basis_not_in_tool_result(self):
		make_coach_job()
		tools.start_basis()
		out = json.loads(tools.run("find_records", {"doctype": "Coach Job"}))
		self.assertNotIn("basis", json.dumps(out))
		self.assertEqual(len(tools.collect_basis()), 1)

	def test_collect_dedupes_and_caps(self):
		make_coach_job()
		tools.start_basis()
		for _ in range(2):
			tools.run("find_records", {"doctype": "Coach Job"})
		self.assertEqual(len(tools.collect_basis()), 1)
		for dt in ("Customer", "Item", "Company", "Account"):
			tools.run("find_records", {"doctype": dt})
		self.assertEqual(len(tools.collect_basis()), 3)
