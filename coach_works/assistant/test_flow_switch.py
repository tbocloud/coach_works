import frappe
from erpnext.tests.utils import ERPNextTestSuite
from werkzeug.wrappers import Response

from coach_works.assistant import flow_switch
from coach_works.tests.factory import make_user

DOCTYPE = "Flow Session"
FIELDS = ["role", "permlevel", "read", "write", "create", "delete", "if_owner", "share", "report", "print"]
LAUNCHER = (
	'<script src="/assets/frappe/dist/js/flow_launcher.bundle.ABC123.js" defer data-island="x"></script>'
)
PAGE = f'<html><head><script src="/assets/app.js"></script></head><body><p>Hi</p>{LAUNCHER}</body></html>'


def snapshot():
	rows = frappe.get_all("Custom DocPerm", {"parent": DOCTYPE}, FIELDS)
	return sorted(rows, key=lambda r: (r.role, r.permlevel, r.if_owner, r.read, r.write))


class TestFlowSwitch(ERPNextTestSuite):
	def setUp(self):
		if not frappe.db.exists("DocType", DOCTYPE):
			self.skipTest("Flow Session doctype is not in this Frappe version")
		frappe.set_user("Administrator")
		self.settings = frappe.get_doc("Coach Works AI Settings")
		# Start from Flow on, whatever earlier tests left behind
		flow_switch.apply(False)
		self.user = make_user("flow.manager@example.com", ["System Manager"])

	def tearDown(self):
		frappe.set_user("Administrator")
		if frappe.db.exists("DocType", DOCTYPE):
			flow_switch.apply(False)

	def can_read(self):
		frappe.clear_cache(user=self.user)
		return frappe.has_permission(DOCTYPE, "read", user=self.user)

	def test_enable_removes_read(self):
		self.assertTrue(self.can_read())
		flow_switch.apply(True)
		self.assertFalse(self.can_read())

	def test_disable_restores(self):
		before = snapshot()
		flow_switch.apply(True)
		flow_switch.apply(False)
		self.assertEqual(snapshot(), before)
		self.assertTrue(self.can_read())

	def test_enable_twice_then_disable_restores(self):
		before = snapshot()
		flow_switch.apply(True)
		flow_switch.apply(True)
		self.assertFalse(self.can_read())
		flow_switch.apply(False)
		self.assertEqual(snapshot(), before)

	def test_restores_existing_custom_perms(self):
		from frappe.permissions import setup_custom_perms

		setup_custom_perms(DOCTYPE)
		before = snapshot()
		self.assertTrue(before)
		flow_switch.apply(True)
		self.assertFalse(self.can_read())
		flow_switch.apply(False)
		self.assertEqual(snapshot(), before)

	def test_after_request_strips_launcher(self):
		self.settings.enabled = 1
		self.settings.save()
		frappe.set_user("Administrator")
		response = Response(PAGE, status=200, mimetype="text/html")
		flow_switch.after_request(response, None)
		self.assertEqual(response.get_data(as_text=True), PAGE.replace(LAUNCHER, ""))

	def test_after_request_leaves_other_users_alone(self):
		self.settings.enabled = 1
		self.settings.save()
		frappe.set_user(self.user)
		response = Response(PAGE, status=200, mimetype="text/html")
		flow_switch.after_request(response, None)
		self.assertEqual(response.get_data(as_text=True), PAGE)

	def test_settings_save_switches_flow(self):
		self.settings.enabled = 1
		self.settings.save()
		self.assertFalse(self.can_read())
		self.settings.enabled = 0
		self.settings.save()
		self.assertTrue(self.can_read())

	def test_stale_settings_save_keeps_backup(self):
		before = snapshot()
		self.settings.enabled = 1
		self.settings.save()
		frappe.clear_cache()
		stale = frappe.get_doc("Coach Works AI Settings")
		stale.daily_limit = 40
		stale.save()
		again = frappe.get_doc("Coach Works AI Settings")
		again.enabled = 1
		again.save()
		self.assertFalse(self.can_read())
		again.reload()
		again.enabled = 0
		again.save()
		self.assertEqual(snapshot(), before)
		self.assertTrue(self.can_read())

	def test_before_uninstall_restores(self):
		before = snapshot()
		flow_switch.apply(True)
		self.assertFalse(self.can_read())
		flow_switch.restore_all()
		self.assertEqual(snapshot(), before)
		self.assertTrue(self.can_read())

	def test_malformed_backup_is_not_snapshotted_again(self):
		flow_switch.apply(True)
		good = frappe.db.get_value(
			"DefaultValue", {"parent": "__global", "defkey": flow_switch.BACKUP_KEY}, "defvalue"
		)
		frappe.db.set_global(flow_switch.BACKUP_KEY, "{not json")
		flow_switch.apply(True)
		self.assertEqual(flow_switch.get_backup(), {})
		self.assertFalse(self.can_read())
		# put the real backup back so later tests (and tearDown) can restore Flow
		frappe.db.set_global(flow_switch.BACKUP_KEY, good)

	def test_after_request_skips_streamed_and_non_get(self):
		self.settings.enabled = 1
		self.settings.save()
		response = Response(PAGE, status=200, mimetype="text/html")
		flow_switch.after_request(response, type("Req", (), {"method": "POST"})())
		self.assertEqual(response.get_data(as_text=True), PAGE)
		streamed = Response(iter([PAGE]), status=200, mimetype="text/html")
		flow_switch.after_request(streamed, None)
		self.assertTrue(streamed.is_streamed)
