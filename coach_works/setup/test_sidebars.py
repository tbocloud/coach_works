import json
import os
from unittest.mock import patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.setup import sidebars

NAME = "Coach Works Test Sidebar"


def sample(label: str = "Jobs") -> dict:
	return {
		"doctype": "Sidebar",
		"name": NAME,
		"title": NAME,
		"module": "Job Work",
		"app": "coach_works",
		"header_icon": "truck",
		"standard": 1,
		"items": [
			{"type": "Link", "label": label, "link_type": "DocType", "link_to": "Coach Job", "icon": "truck"}
		],
	}


class TestSidebars(ERPNextTestSuite):
	def tearDown(self):
		frappe.delete_doc("Sidebar", NAME, force=True, ignore_missing=True)

	def test_shipped_files_are_valid(self):
		for fname in sidebars.SIDEBARS:
			with open(os.path.join(sidebars.DATA_DIR, fname)) as f:
				doc = json.load(f)
			self.assertEqual(doc["doctype"], "Sidebar")
			self.assertTrue(doc["items"])

	def test_write_creates_a_site_sidebar_then_updates_it(self):
		sidebars.write(sample())
		self.assertEqual(frappe.db.get_value("Sidebar", NAME, "standard"), 0)
		sidebars.write(sample("Coach Jobs"))
		labels = frappe.get_all(
			"Sidebar Item", filters={"parent": NAME, "parenttype": "Sidebar"}, pluck="label"
		)
		self.assertEqual(labels, ["Coach Jobs"])

	def test_not_needed_without_the_app(self):
		with patch.object(frappe, "get_installed_apps", return_value=["frappe", "erpnext"]):
			self.assertFalse(sidebars.needed(sample(), "india_compliance", "gst_india"))

	def test_not_needed_once_standard(self):
		sidebars.write(sample())
		frappe.db.set_value("Sidebar", NAME, "standard", 1)
		with patch.object(frappe, "get_installed_apps", return_value=["coach_works"]):
			self.assertFalse(sidebars.needed(sample(), "coach_works", "job_work"))
