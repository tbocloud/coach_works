import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.services.selling import make_quotation
from coach_works.tests.factory import make_coach_job, make_estimate, make_stock_item, setup_coach_settings


class TestSelling(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		self.job = make_coach_job()

	def test_make_quotation_net_rate(self):
		estimate = make_estimate(self.job.name)
		name = make_quotation(estimate.name)
		quotation = frappe.get_doc("Quotation", name)
		self.assertEqual(quotation.docstatus, 0)
		self.assertEqual(quotation.party_name, self.job.customer)
		self.assertEqual(quotation.coach_job, self.job.name)
		self.assertEqual(quotation.items[0].item_code, f"BW-{self.job.name}")
		self.assertEqual(quotation.items[0].rate, 50000.0)
		self.assertEqual(frappe.db.get_value("Build Estimate", estimate.name, "status"), "Quoted")
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "stage"), "Quoted")
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "fg_item"), f"BW-{self.job.name}")

	def test_to_be_supplied_line_is_zero(self):
		make_stock_item("_Test Coach Gensets", rate=100)
		estimate = make_estimate(
			self.job.name,
			quote_lines=[
				{"description": "Body", "rate": 50000, "is_body_work": 1},
				{
					"item_code": "_Test Coach Gensets",
					"description": "Generator",
					"rate": 12000,
					"price_display": "To Be Supplied",
				},
			],
		)
		quotation = frappe.get_doc("Quotation", make_quotation(estimate.name))
		self.assertEqual(quotation.items[1].rate, 0)
		self.assertEqual(quotation.items[1].price_display, "To Be Supplied")
		self.assertEqual(quotation.items[0].rate, 50000)

	def test_second_quotation_reuses_item(self):
		estimate = make_estimate(self.job.name)
		first = frappe.get_doc("Quotation", make_quotation(estimate.name))
		second = frappe.get_doc("Quotation", make_quotation(estimate.name))
		self.assertNotEqual(first.name, second.name)
		self.assertEqual(first.items[0].item_code, f"BW-{self.job.name}")
		self.assertEqual(second.items[0].item_code, f"BW-{self.job.name}")
		self.assertEqual(frappe.db.count("Item", {"item_code": f"BW-{self.job.name}"}), 1)

	def test_additional_estimate_gets_A1(self):
		initial = make_estimate(self.job.name)
		make_quotation(initial.name)
		additional = make_estimate(self.job.name, estimate_type="Additional")
		quotation = frappe.get_doc("Quotation", make_quotation(additional.name))
		self.assertEqual(quotation.items[0].item_code, f"BW-{self.job.name}-A1")
		self.assertTrue(frappe.db.exists("Item", f"BW-{self.job.name}-A1"))
		self.assertTrue(
			frappe.db.get_value("Item", f"BW-{self.job.name}-A1", "item_name").endswith("Additional 1")
		)
		# the initial item stays the job's build item
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "fg_item"), f"BW-{self.job.name}")
		# the job is not moved back to Quoted by additional work
		second_additional = make_estimate(self.job.name, estimate_type="Additional")
		quotation = frappe.get_doc("Quotation", make_quotation(second_additional.name))
		self.assertEqual(quotation.items[0].item_code, f"BW-{self.job.name}-A2")

	def test_a_deleted_additional_estimate_never_reuses_its_item(self):
		first = make_estimate(self.job.name, estimate_type="Additional")
		make_quotation(first.name)
		frappe.delete_doc("Build Estimate", first.name, force=True)
		second = make_estimate(self.job.name, estimate_type="Additional")
		quotation = frappe.get_doc("Quotation", make_quotation(second.name))
		self.assertEqual(quotation.items[0].item_code, f"BW-{self.job.name}-A2")

	def test_no_body_work_line_is_refused(self):
		estimate = make_estimate(self.job.name, quote_lines=[{"description": "x", "rate": 1}])
		with self.assertRaises(frappe.ValidationError):
			make_quotation(estimate.name)
