import frappe
from frappe import _
from erpnext.tests.utils import ERPNextTestSuite
from frappe.utils import add_days, add_to_date, now_datetime

from coach_works.tests.factory import make_worker, setup_coach_settings
from coach_works.worker_app import queue


class TestQueue(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		self.addCleanup(frappe.set_user, "Administrator")
		self.user, self.employee = make_worker("Coach Test Queue", ["Coach Worker"])
		self.other_user, __ = make_worker("Coach Test Queue Two", ["Coach Worker"])

	def test_corrected_shifts_by_offset(self):
		now = now_datetime()
		phone_now = add_to_date(now, hours=-5)
		at = add_to_date(phone_now, minutes=-10)
		got = queue.corrected(str(at), str(phone_now))
		self.assertLess(abs((got - add_to_date(now, minutes=-10)).total_seconds()), 2)

	def test_corrected_refuses_future(self):
		now = now_datetime()
		with self.assertRaises(frappe.ValidationError):
			queue.corrected(str(add_to_date(now, minutes=10)), str(now))

	def test_corrected_refuses_too_old(self):
		now = now_datetime()
		with self.assertRaises(frappe.ValidationError):
			queue.corrected(str(add_to_date(now, hours=-49)), str(now))

	def test_once_runs_once(self):
		frappe.set_user(self.user)
		calls = []

		def fn():
			calls.append(1)
			return {"value": 7}

		first = queue.once("cw-test-once-1", "start", None, fn)
		second = queue.once("cw-test-once-1", "start", None, fn)
		self.assertEqual(len(calls), 1)
		self.assertEqual(first, second)
		self.assertEqual(first, {"ok": True, "value": 7})

	def test_once_refusal_is_stored_and_rolled_back(self):
		frappe.set_user(self.user)

		def fn():
			frappe.get_doc({"doctype": "ToDo", "description": "cw-test-rollback"}).insert(
				ignore_permissions=True
			)
			frappe.throw(_("No good"))

		result = queue.once("cw-test-once-2", "stop", None, fn)
		self.assertTrue(result["refused"])
		self.assertFalse(result["ok"])
		self.assertEqual(result["reason"], "No good")
		self.assertFalse(frappe.db.exists("ToDo", {"description": "cw-test-rollback"}))
		self.assertEqual(frappe.db.get_value("Worker App Action", "cw-test-once-2", "status"), "refused")

	def test_once_other_users_id_refused(self):
		frappe.set_user(self.user)
		queue.once("cw-test-once-3", "start", None, lambda: {})
		frappe.set_user(self.other_user)
		with self.assertRaises(frappe.PermissionError):
			queue.once("cw-test-once-3", "start", None, lambda: {})

	def test_delete_old_actions(self):
		frappe.set_user(self.user)
		queue.once("cw-test-old", "start", None, lambda: {})
		queue.once("cw-test-new", "start", None, lambda: {})
		frappe.db.set_value(
			"Worker App Action",
			"cw-test-old",
			"creation",
			add_days(now_datetime(), -31),
			update_modified=False,
		)
		queue.delete_old_actions()
		self.assertFalse(frappe.db.exists("Worker App Action", "cw-test-old"))
		self.assertTrue(frappe.db.exists("Worker App Action", "cw-test-new"))
