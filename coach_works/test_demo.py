import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works import demo
from coach_works.tests.factory import COMPANY, setup_coach_settings

# the stages a demo job is left at (Warranty is extra, and only with perpetual inventory)
STAGES = (
	"Enquiry",
	"Estimating",
	"Quoted",
	"Ordered",
	"In Work",
	"Quality Check",
	"Ready",
	"Delivered",
	"Cancelled",
)
COUNTED = (
	"Coach Job",
	"Customer",
	"Customer Vehicle",
	"Lead",
	"Item",
	"Warehouse",
	"Workstation",
	"Operation",
	"Employee",
	"Build Template",
	"Build Estimate",
	"Quotation",
	"Sales Order",
	"Work Order",
	"Job Card",
	"Stock Entry",
	"Quality Inspection",
	"Delivery Note",
	"Sales Invoice",
)


class TestDemo(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()  # the demo runs on the company in Coach Works Settings: _Test Company

	def demo_jobs(self):
		names = [demo.find_job(row) for row in [*demo.JOBS, demo.WARRANTY_JOB]]
		return frappe.get_all(
			"Coach Job",
			filters={"name": ["in", [name for name in names if name]]},
			fields=["name", "customer", "stage", "job_type"],
		)

	def counts(self):
		return {doctype: frappe.db.count(doctype) for doctype in COUNTED}

	def test_masters(self):
		demo.load_demo_data()
		abbr = frappe.get_cached_value("Company", COMPANY, "abbr")

		for name, wip in demo.WORKSTATIONS.items():
			self.assertEqual(frappe.db.get_value("Workstation", name, "warehouse"), f"{wip} - {abbr}")
		for store in demo.STORES:
			self.assertEqual(frappe.db.get_value("Warehouse", f"{store} - {abbr}", "company"), COMPANY)
		for operation in demo.OPERATIONS:
			self.assertTrue(frappe.db.exists("Operation", operation))
			self.assertTrue(frappe.db.get_value("Operation", operation, "work_done_options"))
		for template in demo.TEMPLATES:
			self.assertTrue(frappe.db.exists("Build Template", template))
		for row in demo.EMPLOYEES:
			employee = frappe.db.get_value(
				"Employee",
				{"employee_name": row["name"], "company": COMPANY},
				["hourly_cost", "is_coach_worker"],
				as_dict=True,
			)
			self.assertTrue(employee, row["name"])
			self.assertEqual(employee.hourly_cost, row["hourly_cost"])

		# the materials were received once, at their rates
		receipts = frappe.get_all(
			"Stock Entry",
			filters={"company": COMPANY, "remarks": demo.STOCK_REMARK, "docstatus": 1},
			pluck="name",
		)
		self.assertEqual(len(receipts), 1)

	def test_one_job_per_stage(self):
		demo.load_demo_data()
		jobs = self.demo_jobs()
		stages = [job.stage for job in jobs if job.job_type != "Warranty Service"]
		for stage in STAGES:
			self.assertEqual(stages.count(stage), 1, stage)

		delivered = next(
			job for job in jobs if job.stage == "Delivered" and job.job_type != "Warranty Service"
		)
		self.assertTrue(frappe.db.exists("Delivery Note", {"coach_job": delivered.name, "docstatus": 1}))
		self.assertTrue(frappe.db.exists("Sales Invoice", {"coach_job": delivered.name}))
		ready = next(job for job in jobs if job.stage == "Ready")
		self.assertTrue(frappe.db.get_value("Coach Job", ready.name, "qc_passed_by"))

		self.assertEqual(len([job for job in jobs if job.job_type != "Warranty Service"]), len(demo.JOBS))
		for row in demo.JOBS:
			vehicle = frappe.db.get_value("Coach Job", demo.find_job(row), "customer_vehicle")
			if row.get("vehicle"):
				registration = frappe.db.get_value("Customer Vehicle", vehicle, "registration_no")
				self.assertEqual(registration, row["vehicle"])
				self.assertIn("DEMO", registration)
				self.assertTrue(registration.startswith("KL-"))

	def test_running_twice_creates_nothing_new(self):
		demo.load_demo_data()
		before = self.counts()
		stages = {job.name: job.stage for job in self.demo_jobs()}

		demo.load_demo_data()

		self.assertEqual(self.counts(), before)
		self.assertEqual({job.name: job.stage for job in self.demo_jobs()}, stages)

	def test_only_system_manager(self):
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				demo.load_demo_data()
		finally:
			frappe.set_user("Administrator")
