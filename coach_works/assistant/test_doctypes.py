import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.tests.factory import make_user


class TestAssistantDoctypes(ERPNextTestSuite):
	def test_settings_key_is_password(self):
		meta = frappe.get_meta("AI Assistant Provider")
		self.assertEqual(meta.get_field("api_key").fieldtype, "Password")

	def test_conversation_owner_only(self):
		owner = make_user("ai.owner@example.com", ["Coach Office"])
		other = make_user("ai.other@example.com", ["Coach Office"])
		conversation = frappe.get_doc({"doctype": "AI Conversation", "title": "Jobs today"}).insert()
		frappe.db.set_value("AI Conversation", conversation.name, "owner", owner)
		conversation.reload()
		self.assertTrue(frappe.has_permission("AI Conversation", "read", conversation, user=owner))
		self.assertFalse(frappe.has_permission("AI Conversation", "read", conversation, user=other))

	def test_usage_log_not_readable_by_coach_roles(self):
		user = make_user("ai.office@example.com", ["Coach Office"])
		self.assertFalse(frappe.has_permission("AI Usage Log", "read", user=user))

	def test_settings_system_manager_only(self):
		user = make_user("ai.manager@example.com", ["Coach Manager"])
		self.assertFalse(frappe.has_permission("Coach Works AI Settings", "read", user=user))
