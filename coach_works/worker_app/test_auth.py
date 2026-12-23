from types import SimpleNamespace
from unittest.mock import patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite
from werkzeug.exceptions import HTTPException

from coach_works.setup.roles import sync_permissions, sync_roles
from coach_works.tests.factory import make_worker, setup_coach_settings
from coach_works.worker_app import auth
from coach_works.worker_app.auth import keep_workers_out_of_desk


class TestKeepWorkersOutOfDesk(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		sync_roles()
		sync_permissions()
		self.addCleanup(frappe.set_user, "Administrator")
		self.worker_user, _ = make_worker("Coach Test Labourer", ["Coach Worker"])
		self.supervisor_user, _ = make_worker("Coach Test Boss", ["Coach Supervisor"])

	def call(self, user: str, path: str):
		frappe.set_user(user)
		with patch.object(frappe.local, "request", SimpleNamespace(path=path), create=True):
			return keep_workers_out_of_desk()

	def test_worker_is_sent_from_the_desk_to_the_worker_page(self):
		for path in ("/app", "/app/job-card", "/desk/job-card"):
			with self.assertRaises(HTTPException) as caught:
				self.call(self.worker_user, path)
			response = caught.exception.get_response()
			self.assertEqual(response.status_code, 302)
			self.assertEqual(response.headers["Location"], "/cw")

	def test_supervisor_is_left_alone(self):
		self.assertIsNone(self.call(self.supervisor_user, "/app/job-card"))

	def test_worker_page_and_api_are_left_alone(self):
		for path in ("/cw", "/api/method/ping", "/application"):
			self.assertIsNone(self.call(self.worker_user, path), path)


class TestLogin(ERPNextTestSuite):
	PHONE = "+91 98470 12345"
	DIGITS = "9847012345"

	def setUp(self):
		setup_coach_settings()
		sync_roles()
		sync_permissions()
		self.addCleanup(frappe.set_user, "Administrator")
		self.user, self.employee = make_worker("Coach Test Login", ["Coach Worker"])
		frappe.db.set_value(
			"Employee",
			self.employee,
			{"cell_number": self.PHONE, "status": "Active", "app_pin_locked": 0},
		)
		self.set_pin("4321")
		frappe.local.request_ip = "10.9.8.7"
		frappe.local.login_manager = SimpleNamespace(login_as=frappe.set_user)
		self.clear_counters()
		self.addCleanup(self.clear_counters)

	def set_pin(self, pin: str):
		employee = frappe.get_doc("Employee", self.employee)
		employee.app_pin = pin
		employee.save()

	def clear_counters(self):
		frappe.cache.delete_value(auth._phone_key(self.DIGITS))
		frappe.cache.delete_value(auth._ip_key("10.9.8.7"))
		frappe.cache.delete_value(auth._day_key(self.DIGITS))

	def fail(self, pin: str = "0000") -> str:
		with self.assertRaises(frappe.AuthenticationError) as caught:
			auth.login(self.DIGITS, pin)
		return str(caught.exception)

	def test_login_ok(self):
		result = auth.login(self.DIGITS, "4321")
		self.assertEqual(result["ok"], True)
		self.assertEqual(result["role"], "worker")
		self.assertEqual(frappe.session.user, self.user)

	def test_phone_with_spaces_and_prefix_matches(self):
		self.assertTrue(auth.login("+91 98470-12345", "4321")["ok"])

	def test_wrong_pin(self):
		self.assertIn("Wrong phone number or PIN.", self.fail())

	def test_inactive_employee_refused(self):
		frappe.db.set_value("Employee", self.employee, "status", "Left")
		self.assertIn("Wrong phone number or PIN.", self.fail("4321"))

	def test_five_failures_block(self):
		for _i in range(5):
			self.fail()
		self.assertIn("Too many wrong tries.", self.fail("4321"))

	def test_ten_failures_lock(self):
		for _i in range(10):
			self.fail()
			frappe.cache.delete_value(auth._phone_key(self.DIGITS))
			frappe.cache.delete_value(auth._ip_key("10.9.8.7"))
		self.assertEqual(frappe.db.get_value("Employee", self.employee, "app_pin_locked"), 1)
		self.assertIn("This PIN is locked.", self.fail("4321"))

	def test_new_pin_unlocks(self):
		frappe.db.set_value("Employee", self.employee, "app_pin_locked", 1)
		self.set_pin("8765")
		self.assertEqual(frappe.db.get_value("Employee", self.employee, "app_pin_locked"), 0)
		self.assertTrue(auth.login(self.DIGITS, "8765")["ok"])

	def test_no_coach_role(self):
		user, employee = make_worker("Coach Test Plain", ["Employee"])
		frappe.db.set_value("Employee", employee, {"cell_number": "9000000001", "status": "Active"})
		doc = frappe.get_doc("Employee", employee)
		doc.app_pin = "1111"
		doc.save()
		self.addCleanup(frappe.cache.delete_value, auth._phone_key("9000000001"))
		with self.assertRaises(frappe.AuthenticationError) as caught:
			auth.login("9000000001", "1111")
		self.assertIn("This app is for workshop staff.", str(caught.exception))
