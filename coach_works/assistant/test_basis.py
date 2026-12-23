import json
from unittest.mock import patch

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

	def test_no_open_link_for_equals_none(self):
		rows = [["Sales Invoice", "status", "=", None]]
		self.assertIsNone(basis.list_url("Sales Invoice", rows))
		self.assertIsNone(basis.answer_basis("Sales Invoice", rows, shown=1, total=1)["open"])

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

	def test_docstatus_wording_follows_operator(self):
		def words(op, value):
			return basis.answer_basis(
				"Sales Invoice", [["Sales Invoice", "docstatus", op, value]], shown=0, total=0
			)["filters"][0]

		self.assertEqual(words("=", 1), "submitted only")
		self.assertNotIn("submitted only", words("!=", 1))
		self.assertTrue(words("in", [0, 1]))

	def test_shown_matches_rows_kept_when_trimmed(self):
		for _ in range(5):
			make_coach_job()
		tools.start_basis()
		with patch.object(tools, "MAX_RESULT_CHARS", 400):
			out = json.loads(tools.run("find_records", {"doctype": "Coach Job", "limit": 10}))
		self.assertTrue(out["truncated"])
		entry = tools.collect_basis()[0]
		self.assertEqual(entry["shown"], len(out["rows"]))
		self.assertGreater(entry["total"], entry["shown"])

	def test_count_by_has_no_counts(self):
		make_coach_job()
		tools.start_basis()
		tools.run("count_by", {"doctype": "Coach Job", "group_by": "status"})
		entry = tools.collect_basis()[0]
		self.assertIsNone(entry["shown"])
		self.assertIsNone(entry["total"])

	def test_money_hidden_basis_has_no_money(self):
		make_coach_job()
		user = make_user("ai.basissup@example.com", ["Coach Supervisor"])
		original = frappe.session.user
		frappe.set_user(user)
		self.addCleanup(frappe.set_user, original)
		tools.start_basis()
		refused = json.loads(
			tools.run("find_records", {"doctype": "Coach Job", "filters": {"balance_due": [">", 100]}})
		)
		self.assertIn("error", refused)
		self.assertEqual(tools.collect_basis(), [])
		tools.run("find_records", {"doctype": "Coach Job", "filters": {"status": "Open"}})
		dump = json.dumps(tools.collect_basis())
		for name in ("balance_due", "advance_received", "Balance Due"):
			self.assertNotIn(name, dump)
