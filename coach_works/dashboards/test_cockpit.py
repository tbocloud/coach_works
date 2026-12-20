import json

import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.dashboards import cockpit


class TestCockpit(ERPNextTestSuite):
	def setUp(self):
		frappe.set_user("Administrator")
		cockpit.sync_blocks()

	def test_every_block_is_synced_and_patched(self):
		blocks = cockpit.load_blocks()
		names = {b["name"] for b in blocks}
		self.assertIn(cockpit.COACH_WORKS_BLOCK, names)
		self.assertTrue(set(cockpit.WORKSPACE_BLOCKS.values()) <= names)
		for block in blocks:
			script = frappe.db.get_value("Custom HTML Block", block["name"], "script")
			self.assertIn("coach_works.dashboards.cockpit.get_list", script, block["name"])
			self.assertIn("coach_works.dashboards.cockpit.get_companies", script, block["name"])
			self.assertNotIn("frappe.client.get_list", script, block["name"])
			self.assertNotIn("'SAR '", script, block["name"])
		self.assertFalse(
			frappe.db.exists("Error Log", {"method": ["like", "Cockpit%"]}),
			"an engine patch did not match",
		)

	def test_sync_is_idempotent(self):
		before = frappe.db.get_value("Custom HTML Block", "Sales Cockpit", "modified")
		cockpit.sync_blocks()
		self.assertEqual(frappe.db.get_value("Custom HTML Block", "Sales Cockpit", "modified"), before)

	def test_block_goes_on_top_of_its_workspace_once(self):
		content = json.dumps([{"id": "x", "type": "header", "data": {}}])
		once = cockpit._with_block(content, "Sales Cockpit")
		blocks = json.loads(once)
		self.assertEqual(blocks[0]["data"]["custom_block_name"], "Sales Cockpit")
		self.assertEqual(len(blocks), 2)
		self.assertEqual(cockpit._with_block(once, "Sales Cockpit"), once)

	def test_bootinfo_adds_block_to_public_workspace_only(self):
		bootinfo = frappe._dict(
			workspaces={
				"pages": [
					{"name": "Selling", "public": 1, "content": "[]"},
					{"name": "Selling", "public": 0, "content": "[]"},
					{"name": "Not A Cockpit Workspace", "public": 1, "content": "[]"},
				]
			}
		)
		cockpit.extend_bootinfo(bootinfo)
		pages = bootinfo.workspaces["pages"]
		self.assertEqual(json.loads(pages[0]["content"])[0]["data"]["custom_block_name"], "Sales Cockpit")
		self.assertEqual(pages[1]["content"], "[]")
		self.assertEqual(pages[2]["content"], "[]")

	def test_get_list_is_scoped_to_the_company(self):
		company = frappe.get_all("Company", filters={"is_group": 0}, pluck="name", limit=1)[0]
		rows = cockpit.get_list("Warehouse", fields=["name", "company"], company=company)
		self.assertTrue(all(r.company == company for r in rows))

	def test_get_list_refuses_an_unknown_company(self):
		with self.assertRaises(frappe.PermissionError):
			cockpit.get_list("Warehouse", fields=["name"], company="No Such Company")

	def test_get_list_without_company_field_is_unfiltered(self):
		rows = cockpit.get_list("Work Stage", fields=["name"], company="No Such Company")
		self.assertEqual(len(rows), frappe.db.count("Work Stage"))

	def test_companies_for_the_selector(self):
		result = cockpit.get_companies()
		self.assertTrue(result["companies"])
		self.assertEqual(result["default"], result["companies"][0].name)
