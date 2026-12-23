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
	IP = "10.9.8.7"

	def setUp(self):
		setup_coach_settings()
		sync_roles()
		sync_permissions()
		self.addCleanup(frappe.set_user, "Administrator")
		# login_as needs a real request and session; stand in for it, and put the old one back
		self.addCleanup(setattr, frappe.local, "login_manager", getattr(frappe.local, "login_manager", None))
		frappe.local.login_manager = SimpleNamespace(login_as=frappe.set_user)
		frappe.local.request_ip = self.IP
		self.user, self.employee = self.make_staff("Coach Test Login", ["Coach Worker"], self.PHONE, "4321")
		self.addCleanup(self.clear_counters, self.DIGITS)
		self.clear_counters(self.DIGITS)

	def make_staff(self, first_name, roles, phone, pin):
		user, employee = make_worker(first_name, roles)
		frappe.db.set_value(
			"Employee", employee, {"cell_number": phone, "status": "Active", "app_pin_locked": 0}
		)
		doc = frappe.get_doc("Employee", employee)
		doc.app_pin = pin
		doc.save()
		digits = auth.last10(phone)
		self.addCleanup(self.clear_counters, digits)
		self.clear_counters(digits)
		return user, employee

	def clear_counters(self, digits: str):
		auth._delete(auth._phone_key(digits))
		auth._delete(auth._day_key(digits))
		auth._delete(auth._ip_key(self.IP))

	def set_pin(self, pin: str):
		employee = frappe.get_doc("Employee", self.employee)
		employee.app_pin = pin
		employee.save()

	def fail(self, pin: str = "0000", phone: str | None = None) -> str:
		with self.assertRaises(frappe.AuthenticationError) as caught:
			auth.login(phone or self.DIGITS, pin)
		return str(caught.exception)

	def test_login_ok(self):
		result = auth.login(self.DIGITS, "4321")
		self.assertEqual(result["ok"], True)
		self.assertEqual(result["role"], "worker")
		self.assertEqual(frappe.session.user, self.user)

	def test_phone_with_spaces_and_prefix_matches(self):
		self.assertTrue(auth.login("+91 98470-12345", "4321")["ok"])

	def test_phone_is_saved_as_digits(self):
		doc = frappe.get_doc("Employee", self.employee)
		doc.cell_number = "+91-98470-12345"
		doc.save()
		self.assertEqual(frappe.db.get_value("Employee", self.employee, "cell_number"), "919847012345")
		self.assertTrue(auth.login(self.DIGITS, "4321")["ok"])

	def test_phone_saved_with_spaces_or_dashes_before_matches(self):
		# numbers written before they were kept as digits
		for stored in ("98470 123 45", "+91-98470-12345"):
			frappe.db.set_value("Employee", self.employee, "cell_number", stored)
			self.clear_counters(self.DIGITS)
			self.assertTrue(auth.login(self.DIGITS, "4321")["ok"], stored)
			frappe.set_user("Administrator")

	def test_two_employees_with_one_phone_written_differently_are_refused(self):
		self.make_staff("Coach Test Login Twin", ["Coach Worker"], "09847012345", "4321")
		frappe.db.set_value("Employee", self.employee, "cell_number", "98470 123 45")
		self.clear_counters(self.DIGITS)
		with patch.object(frappe.db, "commit"):
			self.assertIn("Wrong phone number or PIN.", self.fail("4321"))

	def test_wrong_pin(self):
		self.assertIn("Wrong phone number or PIN.", self.fail())

	def test_unknown_phone(self):
		self.assertIn("Wrong phone number or PIN.", self.fail("4321", phone="9111111111"))
		auth._delete(auth._phone_key("9111111111"))

	def test_empty_pin_refused(self):
		self.assertIn("Wrong phone number or PIN.", self.fail(""))

	def test_inactive_employee_refused(self):
		frappe.db.set_value("Employee", self.employee, "status", "Left")
		self.assertIn("Wrong phone number or PIN.", self.fail("4321"))

	def test_five_failures_block(self):
		for _i in range(5):
			self.fail()
		self.assertIn("Too many wrong tries.", self.fail("4321"))

	def test_ip_limit_is_twenty(self):
		for i in range(auth.IP_TRIES_PER_15_MIN):
			phone = f"98000000{i:02d}"
			self.fail("0000", phone=phone)
			auth._delete(auth._phone_key(phone))
		self.assertIn("Too many wrong tries.", self.fail("4321"))

	def test_ten_failures_lock(self):
		with patch.object(frappe.db, "commit") as commit:
			for _i in range(10):
				self.fail()
				auth._delete(auth._phone_key(self.DIGITS))
				auth._delete(auth._ip_key(self.IP))
			commit.assert_called()
		self.assertEqual(frappe.db.get_value("Employee", self.employee, "app_pin_locked"), 1)
		self.assertIn("This PIN is locked.", self.fail("4321"))

	def test_new_pin_unlocks(self):
		frappe.db.set_value("Employee", self.employee, "app_pin_locked", 1)
		self.set_pin("8765")
		self.assertEqual(frappe.db.get_value("Employee", self.employee, "app_pin_locked"), 0)
		self.assertTrue(auth.login(self.DIGITS, "8765")["ok"])

	def test_saving_without_a_new_pin_keeps_the_lock(self):
		frappe.db.set_value("Employee", self.employee, "app_pin_locked", 1)
		frappe.get_doc("Employee", self.employee).save()
		self.assertEqual(frappe.db.get_value("Employee", self.employee, "app_pin_locked"), 1)

	def test_pin_must_be_four_digits(self):
		for bad in ("123", "12345", "12a4"):
			with self.assertRaises(frappe.ValidationError):
				self.set_pin(bad)

	def test_no_coach_role(self):
		self.make_staff("Coach Test Plain", ["Employee"], "9000000001", "1111")
		with self.assertRaises(frappe.AuthenticationError) as caught:
			auth.login("9000000001", "1111")
		self.assertIn("This app is for workshop staff.", str(caught.exception))

	def test_supervisor_only_user_logs_in_as_supervisor(self):
		_, _employee = self.make_staff("Coach Test Sup", ["Coach Supervisor"], "9000000002", "2222")
		self.assertEqual(auth.login("9000000002", "2222")["role"], "supervisor")

	def test_manager_and_system_manager_use_normal_login(self):
		for i, role in enumerate(("Coach Manager", "System Manager")):
			phone = f"900000010{i}"
			self.make_staff(f"Coach Test {role}", [role], phone, "3333")
			with self.assertRaises(frappe.AuthenticationError) as caught:
				auth.login(phone, "3333")
			self.assertIn("Use your normal login for this account.", str(caught.exception))

	def test_administrator_is_refused(self):
		frappe.db.set_value("Employee", self.employee, "user_id", "Administrator")
		with self.assertRaises(frappe.AuthenticationError) as caught:
			auth.login(self.DIGITS, "4321")
		self.assertIn("Use your normal login for this account.", str(caught.exception))

	def test_disabled_user_refused_without_naming_them(self):
		frappe.db.set_value("User", self.user, "enabled", 0)
		with self.assertRaises(frappe.AuthenticationError) as caught:
			auth.login(self.DIGITS, "4321")
		self.assertIn("This app is for workshop staff.", str(caught.exception))
		self.assertNotIn(self.user, str(caught.exception))
