import json
from unittest.mock import patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.assistant import tools
from coach_works.tests.factory import (
	make_build_rows,
	make_coach_job,
	make_company,
	make_customer,
	make_customer_vehicle,
	make_user,
)


class TestTools(ERPNextTestSuite):
	def as_user(self, user):
		original = frappe.session.user
		frappe.set_user(user)
		self.addCleanup(frappe.set_user, original)

	def call(self, tool, **kwargs):
		return json.loads(tools.run(tool, kwargs))

	def test_find_records_respects_permissions(self):
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		self.assertEqual(
			self.call("find_records", doctype="Sales Invoice"),
			{"error": "You cannot see Sales Invoice records."},
		)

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

	def test_money_hidden_ignores_coach_worker(self):
		both = make_user("ai.supworker@example.com", ["Coach Supervisor", "Coach Worker"])
		self.assertTrue(tools.money_hidden(both))
		for role in ("Coach Manager", "Coach Office", "System Manager", "Accounts User", "Accounts Manager"):
			user = make_user("ai.supmoney@example.com", ["Coach Supervisor", role])
			self.assertFalse(tools.money_hidden(user), role)

	def test_supervisor_gets_no_money_named_numbers(self):
		self.as_user(
			make_user("ai.supstock@example.com", ["Coach Supervisor", "Stock User", "Projects User"])
		)
		item = {f["fieldname"] for f in self.call("describe_doctype", doctype="Item")["fields"]}
		self.assertIn("item_name", item)
		self.assertNotIn("last_purchase_rate", item)
		project = {f["fieldname"] for f in self.call("describe_doctype", doctype="Project")["fields"]}
		self.assertIn("project_name", project)
		self.assertNotIn("per_gross_margin", project)
		out = self.call("count_by", doctype="Item", group_by="item_group", sum_field="last_purchase_rate")
		self.assertIn("error", out)

	def test_stock_user_sees_money_named_numbers(self):
		self.as_user(make_user("ai.stock@example.com", ["Stock User"]))
		item = {f["fieldname"] for f in self.call("describe_doctype", doctype="Item")["fields"]}
		self.assertIn("last_purchase_rate", item)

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

	def test_refusal_no_read(self):
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		out = self.call("find_records", doctype="Sales Invoice")
		self.assertEqual(out, {"error": "You cannot see Sales Invoice records."})

	def test_refusal_no_record(self):
		job = make_coach_job()
		other = make_company("_Test AI Other Co", "_TAO")
		user = make_user("ai.office@example.com", ["Coach Office"])
		frappe.get_doc(
			{"doctype": "User Permission", "user": user, "allow": "Company", "for_value": other}
		).insert(ignore_permissions=True)
		self.as_user(user)
		out = self.call("get_record", doctype="Coach Job", name=job.name)
		self.assertEqual(out, {"error": "You cannot open this Coach Job."})

	def test_refusal_blocked(self):
		out = self.call("find_records", doctype="AI Assistant Provider")
		self.assertEqual(out, {"error": "AI Assistant Provider is not available to the assistant."})
		out = self.call("get_record", doctype="User", name="Administrator")
		self.assertEqual(out, {"error": "User is not available to the assistant."})

	def test_refused_sentences(self):
		self.assertEqual(tools.Refused("no_read", "X").sentence(), "You cannot see X records.")
		self.assertIsInstance(tools.Refused("blocked", "X"), frappe.PermissionError)

	def test_unknown_field_did_you_mean(self):
		out = self.call("find_records", doctype="Coach Job", filters={"custmer": "X"})
		self.assertTrue(out["error"].startswith("No field custmer on Coach Job. Did you mean customer"), out)
		out = self.call("find_records", doctype="Coach Job", filters={"zzzzzzzz": "X"})
		self.assertEqual(out, {"error": "No field zzzzzzzz on Coach Job."})

	def test_left_out_fields(self):
		make_coach_job()
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		out = self.call("find_records", doctype="Coach Job", fields=["name", "balance_due"])
		self.assertEqual(out["left_out"], ["balance_due — not allowed"])
		self.assertTrue(out["rows"])
		self.assertTrue(all("balance_due" not in r for r in out["rows"]))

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

	def make_template(self, name, material_rows=1, price=250000):
		operations, materials = make_build_rows()
		if material_rows > 1:
			materials = [dict(materials[0]) for _ in range(material_rows)]
		return (
			frappe.get_doc(
				{
					"doctype": "Build Template",
					"template_name": name,
					"standard_price": price,
					"operations": operations,
					"materials": materials,
				}
			)
			.insert()
			.name
		)

	def test_supervisor_currency_hidden_at_permlevel_zero(self):
		name = self.make_template("_Test AI Tpl A")
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		fields = {f["fieldname"] for f in self.call("describe_doctype", doctype="Build Template")["fields"]}
		self.assertIn("template_name", fields)
		self.assertNotIn("standard_price", fields)
		self.assertNotIn("standard_price", self.call("get_record", doctype="Build Template", name=name))
		rows = self.call("find_records", doctype="Build Template", fields=["name", "standard_price"])
		self.assertTrue(rows)
		self.assertTrue(all("standard_price" not in r for r in rows))
		out = self.call(
			"count_by", doctype="Build Template", group_by="template_name", sum_field="standard_price"
		)
		self.assertIn("error", out)

	def test_office_sees_permlevel_zero_currency(self):
		name = self.make_template("_Test AI Tpl A")
		self.as_user(make_user("ai.office@example.com", ["Coach Office"]))
		self.assertEqual(
			self.call("get_record", doctype="Build Template", name=name)["standard_price"], 250000
		)

	def test_filter_on_hidden_fields_rejected(self):
		make_coach_job()
		self.make_template("_Test AI Tpl A")
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		for doctype, filters in (
			("Coach Job", {"balance_due": [">", 1]}),
			("Build Template", {"standard_price": [">", 100]}),
			("Build Template", [["standard_price", ">", 100]]),
			("Build Template", [["Build Estimate Material", "rate", ">", 0]]),
		):
			out = self.call("find_records", doctype=doctype, filters=filters)
			self.assertIn("error", out, filters)
			self.assertTrue(out["error"].startswith("You cannot filter on"), out)
		out = self.call(
			"count_by", doctype="Coach Job", group_by="job_type", filters={"balance_due": [">", 1]}
		)
		self.assertIn("error", out)

	def test_filter_on_readable_fields_allowed(self):
		self.make_template("_Test AI Tpl A")
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		rows = self.call(
			"find_records", doctype="Build Template", filters={"template_name": "_Test AI Tpl A"}
		)
		self.assertEqual(len(rows), 1)
		rows = self.call(
			"find_records",
			doctype="Build Template",
			filters=[["Build Estimate Material", "qty", ">", 0]],
		)
		self.assertIsInstance(rows, list)

	def test_bad_order_by_rejected(self):
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		for order_by in ("balance_due desc", "name; drop table x", "name sideways"):
			self.assertIn("error", self.call("find_records", doctype="Coach Job", order_by=order_by))
		self.assertIsInstance(self.call("find_records", doctype="Coach Job", order_by="modified desc"), list)

	def test_child_rows_kept_with_readable_fields(self):
		name = self.make_template("_Test AI Tpl A")
		self.as_user(make_user("ai.office@example.com", ["Coach Office"]))
		data = self.call("get_record", doctype="Build Template", name=name)
		self.assertTrue(data["materials"])
		self.assertIn("item_code", data["materials"][0])
		self.assertIn("rate", data["materials"][0])
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		data = self.call("get_record", doctype="Build Template", name=name)
		self.assertIn("item_code", data["materials"][0])
		self.assertNotIn("rate", data["materials"][0])

	def test_child_table_over_50_rows_dropped(self):
		name = self.make_template("_Test AI Tpl Big", material_rows=51)
		self.as_user(make_user("ai.sup@example.com", ["Coach Supervisor"]))
		data = self.call("get_record", doctype="Build Template", name=name)
		self.assertNotIn("materials", data)
		self.assertIn("operations", data)

	def test_truncated_marker(self):
		rows = [{"name": f"row-{i}", "pad": "x" * 200} for i in range(200)]
		self.addCleanup(tools.TOOLS.pop, "_big", None)
		tools.register(tools.Tool("_big", "big", {"type": "object", "properties": {}}, lambda: rows))
		text = tools.run("_big", {})
		self.assertLessEqual(len(text), tools.MAX_RESULT_CHARS)
		out = json.loads(text)
		self.assertTrue(out["truncated"])
		self.assertTrue(0 < len(out["rows"]) < 200)

	def test_describe_label(self):
		self.assertEqual(self.call("describe_doctype", doctype="Coach Job")["label"], "Coach Job")


class TestGlobalSearch(ERPNextTestSuite):
	def as_user(self, user):
		original = frappe.session.user
		frappe.set_user(user)
		self.addCleanup(frappe.set_user, original)

	def call(self, **kwargs):
		return json.loads(tools.run("global_search", kwargs))

	def test_global_search_finds_vehicle_by_registration(self):
		from frappe.utils.global_search import rebuild_for_doctype

		make_customer_vehicle(registration_no="KL07AB1234")
		rebuild_for_doctype("Customer Vehicle")
		data = self.call(text="KL07AB1234")
		self.assertIn("Customer Vehicle", [r["doctype"] for r in data["results"]])

	def test_global_search_drops_unreadable_hits(self):
		from frappe.utils.global_search import rebuild_for_doctype

		make_customer_vehicle(registration_no="KL07UR4321")
		rebuild_for_doctype("Customer Vehicle")
		self.as_user(make_user("ai.canveh@example.com", ["Coach Office"]))
		seen = self.call(text="KL07UR4321")
		self.assertIn("Customer Vehicle", [r["doctype"] for r in seen["results"]])
		self.as_user(make_user("ai.noveh@example.com", ["Desk User"]))
		data = self.call(text="KL07UR4321")
		self.assertNotIn("Customer Vehicle", [r["doctype"] for r in data["results"]])

	def test_snippet_dropped_when_money_hidden(self):
		from frappe.utils.global_search import rebuild_for_doctype

		make_customer_vehicle(registration_no="KL07ZZ9999")
		rebuild_for_doctype("Customer Vehicle")
		self.as_user(make_user("ai.supsearch@example.com", ["Coach Supervisor"]))
		data = self.call(text="KL07ZZ9999")
		for row in data["results"]:
			self.assertNotIn("snippet", row)
		self.as_user(make_user("ai.officesearch@example.com", ["Coach Office"]))
		rows = self.call(text="KL07ZZ9999")["results"]
		self.assertTrue(rows)
		self.assertIn("snippet", rows[0])

	def test_global_search_short_text(self):
		self.assertEqual(self.call(text=" a "), {"error": "Type at least 2 characters."})

	def test_global_search_refuses_skipped_and_blocked_doctypes(self):
		for dt in ("File", "User"):
			self.assertEqual(
				self.call(text="anything", doctype=dt),
				{"error": f"{dt} is not available to the assistant."},
			)

	def test_title_and_snippet_follow_field_access(self):
		from frappe.utils.global_search import rebuild_for_doctype

		make_customer_vehicle(registration_no="KL07TT5555")
		rebuild_for_doctype("Customer Vehicle")
		self.as_user(make_user("ai.titleoffice@example.com", ["Coach Office"]))
		row = self.call(text="KL07TT5555")["results"][0]
		self.assertIn("snippet", row)
		self.assertTrue(row["title"])
		with patch.object(tools, "_readable_fields", return_value={"name": frappe._dict(fieldname="name")}):
			row = self.call(text="KL07TT5555")["results"][0]
		self.assertNotIn("snippet", row)
		self.assertEqual(row["title"], row["name"])

	def test_global_search_doctype_needs_read(self):
		self.as_user(make_user("ai.nodoc@example.com", ["Desk User"]))
		self.assertEqual(
			self.call(text="anything", doctype="Customer Vehicle"),
			{"error": "You cannot see Customer Vehicle records."},
		)

	def test_nothing_found_note_mentions_index_delay(self):
		with patch("frappe.utils.global_search.search", return_value=[]):
			note = self.call(text="zzzz")["note"]
		self.assertIn("Nothing found.", note)
		self.assertIn("few minutes", note)

	def test_snippet_needs_child_search_fields_readable(self):
		parent = frappe._dict(
			fields=[frappe._dict(fieldname="a", in_global_search=1)],
			get_table_fields=lambda: [frappe._dict(fieldname="items", options="Child")],
		)
		child = frappe._dict(fields=[frappe._dict(fieldname="secret", in_global_search=1)])
		metas = {"Parent": parent, "Child": child}
		readable = {"a": 1}
		with (
			patch.object(frappe, "get_meta", side_effect=lambda dt: metas[dt]),
			patch.object(tools, "_readable_fields", return_value={"secret": 1}) as child_read,
		):
			self.assertTrue(tools._snippet_allowed("Parent", readable))
			child_read.return_value = {"name": 1}
			self.assertFalse(tools._snippet_allowed("Parent", readable))
			child_read.assert_called_with("Child", parenttype="Parent")

	def test_masters_are_promoted_before_cut(self):
		hits = [
			{"doctype": "Item", "name": "I-1", "content": "x"},
			{"doctype": "Customer", "name": "C-1", "content": "x"},
		]
		with (
			patch("frappe.utils.global_search.search", return_value=hits),
			patch.object(tools, "_search_readable", return_value=True),
		):
			rows = self.call(text="xx", limit=1)["results"]
		self.assertEqual([r["name"] for r in rows], ["C-1"])


class TestGlobalSearchIndex(ERPNextTestSuite):
	def rows(self):
		settings = frappe.get_single("Global Search Settings")
		return [r.document_type for r in settings.allowed_in_global_search]

	def test_sync_keeps_existing_rows_and_adds_once(self):
		from coach_works import install

		settings = frappe.get_single("Global Search Settings")
		settings.allowed_in_global_search = [
			r for r in settings.allowed_in_global_search if r.document_type not in install.SEARCH_DOCTYPES
		]
		if "Customer" not in self.rows():
			settings.append("allowed_in_global_search", {"document_type": "Customer"})
		settings.save()
		install.rebuild_global_search()
		install.rebuild_global_search()
		rows = self.rows()
		self.assertIn("Customer", rows)
		for dt in install.SEARCH_DOCTYPES:
			self.assertEqual(rows.count(dt), 1, dt)

	def test_rebuild_survives_a_row_naming_a_deleted_doctype(self):
		from coach_works import install

		settings = frappe.get_single("Global Search Settings")
		settings.allowed_in_global_search = [
			r for r in settings.allowed_in_global_search if r.document_type not in install.SEARCH_DOCTYPES
		]
		settings.save()
		bogus = frappe.get_doc(
			{
				"doctype": "Global Search DocType",
				"parent": "Global Search Settings",
				"parenttype": "Global Search Settings",
				"parentfield": "allowed_in_global_search",
				"document_type": "Coach Works Gone DocType",
				"idx": 99,
			}
		)
		bogus.db_insert()
		frappe.clear_document_cache("Global Search Settings")
		install.rebuild_global_search()
