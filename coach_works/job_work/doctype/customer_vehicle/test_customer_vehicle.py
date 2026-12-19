import frappe

from erpnext.tests.utils import ERPNextTestSuite

from coach_works.tests.factory import make_customer


def make_vehicle(**kwargs):
	doc = frappe.get_doc({"doctype": "Customer Vehicle", "customer": make_customer(), **kwargs})
	return doc.insert()


class TestCustomerVehicle(ERPNextTestSuite):
	def test_update_registration_logs_each_change(self):
		cv = make_vehicle()
		cv.update_registration("Temporary", "KL-TEMP-1")
		cv.update_registration("Permanent", "KL-07-AB-1234", "2026-12-01")
		cv.reload()
		self.assertEqual(len(cv.registration_log), 2)
		self.assertEqual(cv.registration_status, "Permanent")
		self.assertEqual(cv.registration_no, "KL-07-AB-1234")
		self.assertEqual(cv.title, "KL-07-AB-1234")

	def test_permanent_needs_number(self):
		cv = make_vehicle()
		self.assertRaises(frappe.ValidationError, cv.update_registration, "Permanent", None)

	def test_status_none_clears_number(self):
		cv = make_vehicle()
		cv.update_registration("Temporary", "KL-TEMP-1")
		cv.update_registration("None", "KL-TEMP-1")
		cv.reload()
		self.assertFalse(cv.registration_no)

	def test_title_falls_back_to_chassis(self):
		cv = make_vehicle(chassis_no="CH123")
		self.assertEqual(cv.title, "CH123")

	def test_title_falls_back_to_name(self):
		cv = make_vehicle()
		self.assertEqual(cv.title, cv.name)

	def test_chassis_unique_when_set(self):
		make_vehicle(chassis_no="CH-U-1")
		self.assertRaises(frappe.ValidationError, make_vehicle, chassis_no="CH-U-1")
		make_vehicle()
		make_vehicle()
