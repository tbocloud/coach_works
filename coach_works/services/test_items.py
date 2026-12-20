from unittest.mock import patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.services import items
from coach_works.tests.factory import setup_coach_settings


class TestBuildItems(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		frappe.db.set_single_value("Coach Works Settings", "default_hsn_code", "87079000")

	def test_build_item_without_gst_fields(self):
		# CI has no india_compliance: Item has no gst_hsn_code, and the build item is still made
		with patch.object(items, "_item_has_hsn_field", return_value=False):
			self.assertIsNone(items.build_hsn_code())
			code = items.ensure_job_item("CJ-HSN-TEST")
		self.assertEqual(code, "BW-CJ-HSN-TEST")
		self.assertTrue(frappe.db.exists("Item", code))

	def test_hsn_code_from_settings(self):
		with patch.object(items, "_item_has_hsn_field", return_value=True):
			if frappe.db.exists("DocType", "GST HSN Code"):
				expected = "87079000" if frappe.db.exists("GST HSN Code", "87079000") else None
			else:
				expected = "87079000"
			self.assertEqual(items.build_hsn_code(), expected)

			frappe.db.set_single_value("Coach Works Settings", "default_hsn_code", "  ")
			self.assertIsNone(items.build_hsn_code())
