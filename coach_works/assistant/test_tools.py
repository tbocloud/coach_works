import json

import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.assistant import tools
from coach_works.tests.factory import make_coach_job, make_user


class TestTools(ERPNextTestSuite):
	def as_user(self, user):
		original = frappe.session.user
		frappe.set_user(user)
		self.addCleanup(frappe.set_user, original)

	def call(self, tool, **kwargs):
		return json.loads(tools.run(tool, kwargs))

	def test_find_records_respects_permissions(self):
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		self.assertEqual(self.call("find_records", doctype="Sales Invoice"), {"error": "Not permitted"})

	def test_supervisor_gets_no_currency(self):
		job = make_coach_job()
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		data = self.call("get_record", doctype="Coach Job", name=job.name)
		self.assertEqual(data["name"], job.name)
		self.assertNotIn("balance_due", data)
		self.assertNotIn("advance_received", data)

	def test_office_gets_currency(self):
		job = make_coach_job()
		self.as_user(make_user("ai.office@example.com", ["Coach Office"]))
		data = self.call("get_record", doctype="Coach Job", name=job.name)
		self.assertIn("balance_due", data)

	def test_money_hidden(self):
		self.assertTrue(tools.money_hidden(make_user("ai.sup@example.com", ["Coach Supervisor"])))
		self.assertFalse(tools.money_hidden(make_user("ai.office@example.com", ["Coach Office"])))
		self.assertFalse(tools.money_hidden("Administrator"))

	def test_describe_hides_currency_from_supervisor(self):
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		fields = {f["fieldname"] for f in self.call("describe_doctype", doctype="Coach Job")["fields"]}
		self.assertIn("job_type", fields)
		self.assertNotIn("balance_due", fields)

	def test_limit_capped(self):
		make_coach_job()
		self.as_user(make_user("ai.office@example.com", ["Coach Office"]))
		rows = self.call("find_records", doctype="Coach Job", limit=1000)
		self.assertLessEqual(len(rows), 100)
		self.assertGreaterEqual(len(rows), 1)

	def test_find_records_drops_currency_for_supervisor(self):
		make_coach_job()
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		rows = self.call("find_records", doctype="Coach Job", fields=["name", "balance_due"])
		self.assertTrue(rows)
		self.assertTrue(all("balance_due" not in r for r in rows))

	def test_count_by(self):
		make_coach_job()
		self.as_user(make_user("ai.office@example.com", ["Coach Office"]))
		rows = self.call("count_by", doctype="Coach Job", group_by="job_type")
		self.assertIsInstance(rows, list, rows)
		self.assertTrue(any(r["job_type"] == "New Build" and r["count"] >= 1 for r in rows))
		rows = self.call("count_by", doctype="Coach Job", group_by="job_type", sum_field="balance_due")
		self.assertTrue(all("total" in r for r in rows))

	def test_count_by_sum_money_blocked_for_supervisor(self):
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		out = self.call("count_by", doctype="Coach Job", group_by="job_type", sum_field="balance_due")
		self.assertIn("error", out)

	def test_unknown_tool(self):
		self.assertIn("error", json.loads(tools.run("nope", {})))

	def test_bad_json_arguments(self):
		self.assertIn("error", json.loads(tools.run("find_records", "{not json")))

	def test_schemas_shape(self):
		names = {s["function"]["name"] for s in tools.schemas("Administrator")}
		self.assertLessEqual({"describe_doctype", "find_records", "get_record", "count_by"}, names)
