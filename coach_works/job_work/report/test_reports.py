import frappe
from erpnext.tests.utils import ERPNextTestSuite, execute_script_report

from coach_works.job_work.report.job_profitability import job_profitability
from coach_works.job_work.report.jobs_in_progress import jobs_in_progress
from coach_works.job_work.report.ready_for_delivery import ready_for_delivery
from coach_works.job_work.report.vehicle_history import vehicle_history
from coach_works.job_work.report.worker_quality import worker_quality
from coach_works.services.delivery import deliver, make_invoice
from coach_works.services.quality import start_qc
from coach_works.setup import qc_templates
from coach_works.tests.factory import (
	BUILD_OPERATIONS,
	finish_job,
	make_employee,
	make_estimate,
	make_ordered_job,
	make_stock_item,
	make_user,
	make_warranty_job,
	make_workstation,
	mark_all_ok,
	setup_coach_settings,
)

ELECTRICAL_POINT = "Tail Lamp Connections Secure"  # section D, checked by Electrical
STEEL = "_Test Coach Report Steel"
FREE_WORKSTATION = "_Test Coach WS-Free"  # hour rate 0: the warranty work costs material only
COST_FIELDS = {
	"estimate_cost",
	"material",
	"labour",
	"subcontract",
	"actual_cost",
	"revenue",
	"margin_at_delivery",
	"margin_percent",
	"warranty_cost",
	"margin_after_warranty",
	"margin_after_warranty_percent",
	"hourly_cost",
}


class TestReports(ERPNextTestSuite):
	"""One delivered and invoiced job and one warranty job on its vehicle, with known amounts.

	Original job: materials 3 x 2 x 100 (the standard rows) + 6 x 400 (steel) = 3000; 10 hours
	logged by two workers whose hourly cost is 150 = 1500; one line of 59000 with GST = 50000
	before GST. Warranty job: materials 3 x 100 + 100 + 100 = 500, done at a workstation with an
	hour rate of 0 and by nobody with an hourly cost, so its labour is 0.
	"""

	def setUp(self):
		setup_coach_settings()
		self.supervisor = make_employee("Report Supervisor")
		self.asha = make_employee("Report Asha")
		self.binu = make_employee("Report Binu")
		for employee in (self.asha, self.binu):
			frappe.db.set_value("Employee", employee, "hourly_cost", 150)

		make_stock_item(STEEL, rate=400, qty=6)
		self.original, self.estimate, self.sales_order = make_ordered_job(
			supervisor=self.supervisor,
			extra_materials=({"operation": "Fabrication", "item_code": STEEL, "qty": 6, "rate": 400},),
		)
		# the operations exist now, so the checklist sections get them
		qc_templates.sync()
		finish_job(
			self.original.name,
			workers={"Fabrication": self.asha, "Electrical": self.binu, "Paint": self.asha},
			hours={"Fabrication": 4, "Electrical": 3, "Paint": 3},
		)

		# a FAIL with one Electrical point NOT OK, then a PASS
		qi = mark_all_ok(frappe.get_doc("Quality Inspection", start_qc(self.original.name)))
		next(row for row in qi.readings if row.specification == ELECTRICAL_POINT).status = "Rejected"
		qi.overall_result = "FAIL"
		qi.submit()
		qi = mark_all_ok(frappe.get_doc("Quality Inspection", start_qc(self.original.name)))
		qi.overall_result = "PASS"
		qi.submit()

		deliver(self.original.name)
		invoice = frappe.get_doc("Sales Invoice", make_invoice(self.original.name))
		invoice.submit()
		self.assertEqual(invoice.net_total, 50000)

		self.warranty = make_warranty_job(
			frappe.get_doc("Coach Job", self.original.name), with_estimate=False
		)
		self.warranty.append("issues", {"problem_area": "Electrical", "description": "Tail lamp loose"})
		self.warranty.save()
		make_workstation(FREE_WORKSTATION, "Work In Progress - _TC", hour_rate=0)
		quantities = {"Fabrication": 3, "Electrical": 1, "Paint": 1}
		make_estimate(
			self.warranty.name,
			operations=[
				{
					"operation": operation,
					"workstation": FREE_WORKSTATION,
					"planned_hours": 1,
					"labour_rate": 0,
					"execution": "In-house",
				}
				for operation, _workstation in BUILD_OPERATIONS
			],
			materials=[
				{
					"operation": operation,
					"item_code": f"_Test Coach {operation} Material",
					"qty": qty,
					"rate": 100,
				}
				for operation, qty in quantities.items()
			],
		)
		finish_job(self.warranty.name, start="2026-12-02 08:00:00")

		# closed jobs have their items disabled: the reports still count them
		for code in frappe.get_all("Item", filters={"name": ["like", "BW-%"]}, pluck="name"):
			frappe.db.set_value("Item", code, "disabled", 1)

	def test_profitability_numbers(self):
		project = frappe.db.get_value("Coach Job", self.original.name, "project")
		self.assertEqual(frappe.db.get_value("Coach Job", self.warranty.name, "project"), project)

		_columns, data = job_profitability.execute({"customer": self.original.customer})
		rows = [row for row in data if row["project"] == project]
		self.assertEqual(len(rows), 1)
		row = rows[0]
		self.assertAlmostEqual(row["estimate_cost"], self.estimate.total_cost, 2)
		self.assertAlmostEqual(row["material"], 3000, 2)
		self.assertAlmostEqual(row["labour"], 1500, 2)
		self.assertAlmostEqual(row["subcontract"], 0, 2)
		self.assertAlmostEqual(row["revenue"], 50000, 2)
		self.assertAlmostEqual(row["margin_at_delivery"], 45500, 2)
		self.assertAlmostEqual(row["margin_percent"], 91, 2)
		self.assertAlmostEqual(row["warranty_cost"], 500, 2)
		self.assertAlmostEqual(row["margin_after_warranty"], 45000, 2)

		# the job type filter keeps the project of the matching job
		_columns, data = job_profitability.execute({"job_type": "Job Work"})
		self.assertFalse([row for row in data if row["project"] == project])
		execute_script_report(
			"Job Profitability",
			"Job Work",
			{},
			optional_filters={"from_date": "2026-01-01", "to_date": "2026-12-31", "job_type": "New Build"},
		)

	def test_worker_quality_counts_qc_and_warranty(self):
		_columns, data = worker_quality.execute({})
		rows = {(row["employee"], row["role"]): row for row in data}

		binu = rows[(self.binu, "Worker")]
		self.assertEqual(binu["jobs"], 1)
		self.assertAlmostEqual(binu["hours"], 3, 2)
		self.assertEqual(binu["qc_not_ok"], 1)
		self.assertEqual(binu["warranty_issues"], 1)
		self.assertEqual(binu["repeat_issues"], "Electrical (2)")

		asha = rows[(self.asha, "Worker")]
		self.assertEqual(asha["jobs"], 1)
		self.assertAlmostEqual(asha["hours"], 7, 2)
		self.assertEqual(asha["qc_not_ok"], 0)
		self.assertEqual(asha["warranty_issues"], 0)
		self.assertFalse(asha["repeat_issues"])

		supervisor = rows[(self.supervisor, "Supervisor")]
		self.assertEqual(supervisor["jobs"], 1)
		self.assertAlmostEqual(supervisor["hours"], 10, 2)
		self.assertEqual(supervisor["qc_not_ok"], 1)
		self.assertEqual(supervisor["warranty_issues"], 1)
		self.assertEqual(supervisor["repeat_issues"], "Electrical (2)")

		# one worker only
		_columns, data = worker_quality.execute({"employee": self.asha})
		self.assertEqual({row["employee"] for row in data}, {self.asha})
		execute_script_report(
			"Worker Quality",
			"Job Work",
			{},
			optional_filters={
				"from_date": "2026-01-01",
				"to_date": "2026-12-31",
				"supervisor": self.supervisor,
			},
		)

	def test_vehicle_history_lists_workers(self):
		_columns, data = vehicle_history.execute({"customer_vehicle": self.original.customer_vehicle})
		by_job = {}
		for row in data:
			by_job.setdefault(row["coach_job"], {})[row["operation"]] = row
		self.assertEqual(set(by_job), {self.original.name, self.warranty.name})

		original = by_job[self.original.name]
		self.assertEqual(set(original), {"Fabrication", "Electrical", "Paint"})
		self.assertEqual(original["Fabrication"]["workers"], "Report Asha")
		self.assertEqual(original["Electrical"]["workers"], "Report Binu")
		self.assertEqual(original["Paint"]["workers"], "Report Asha")
		self.assertEqual(original["Electrical"]["supervisor"], "Report Supervisor")
		self.assertAlmostEqual(original["Fabrication"]["hours"], 4, 2)
		self.assertEqual(original["Fabrication"]["job_type"], "New Build")
		self.assertTrue(original["Fabrication"]["delivered_on"])

		warranty = by_job[self.warranty.name]
		self.assertEqual(set(warranty), {"Fabrication", "Electrical", "Paint"})
		self.assertEqual(warranty["Electrical"]["job_type"], "Warranty Service")

	def test_job_lists(self):
		_columns, data = jobs_in_progress.execute({})
		names = {row["name"] for row in data}
		# the warranty job waits for Quality Check; the original is delivered
		self.assertIn(self.warranty.name, names)
		self.assertNotIn(self.original.name, names)

		_columns, data = ready_for_delivery.execute({})
		self.assertNotIn(self.original.name, {row["name"] for row in data})

	def test_costs_are_for_the_manager_only(self):
		roles = frappe.get_all("Has Role", filters={"parent": "Job Profitability"}, pluck="role")
		self.assertEqual(roles, ["Coach Manager"])
		for report in ("Worker Quality", "Jobs In Progress", "Ready for Delivery", "Vehicle History"):
			roles = frappe.get_all("Has Role", filters={"parent": report}, pluck="role")
			self.assertEqual(set(roles), {"Coach Manager", "Coach Office", "Coach Supervisor"}, report)
			self.assertEqual(frappe.db.get_value("Report", report, "prepared_report"), 0)

		# no report a supervisor can open shows a cost or a margin
		filters = {"customer_vehicle": self.original.customer_vehicle}
		for module in (worker_quality, jobs_in_progress, ready_for_delivery, vehicle_history):
			columns, _data = module.execute(filters if module is vehicle_history else {})
			self.assertFalse({column["fieldname"] for column in columns} & COST_FIELDS, module.__name__)

		supervisor = make_user("report.supervisor@example.com", ["Coach Supervisor"])
		frappe.set_user(supervisor)
		self.addCleanup(frappe.set_user, "Administrator")
		self.assertFalse(frappe.get_doc("Report", "Job Profitability").is_permitted())
		with self.assertRaises(frappe.PermissionError):
			job_profitability.execute({})
		self.assertTrue(frappe.get_doc("Report", "Worker Quality").is_permitted())
		# what the customer paid and owes is for the office and the manager only
		columns, _data = ready_for_delivery.execute({})
		self.assertFalse({column["fieldname"] for column in columns} & set(ready_for_delivery.MONEY_FIELDS))

		frappe.set_user("Administrator")
		columns, _data = ready_for_delivery.execute({})
		self.assertTrue(set(ready_for_delivery.MONEY_FIELDS) <= {column["fieldname"] for column in columns})
