import frappe
from erpnext.manufacturing.doctype.work_order.test_work_order import make_wo_order_test_record
from erpnext.tests.utils import ERPNextTestSuite
from frappe.utils import add_months, getdate, today

from coach_works.tests.factory import (
	COMPANY,
	make_coach_job,
	make_customer,
	make_employee,
	make_operation,
	make_stock_item,
	make_workstation,
	setup_coach_settings,
)


def make_original_job_card(job: str, employee: str, operation: str = "Fabrication"):
	"""Build the original job's Work Order with ERPNext and return its Job Card with one hour logged."""
	workstation = make_workstation("_Test Coach Fab WS", "Work In Progress - _TC", 100)
	make_operation(operation, workstation)
	fg_item = make_stock_item("_Test Coach Job FG")
	rm_item = make_stock_item("_Test Coach Job RM", 10)

	bom = frappe.new_doc("BOM", company=COMPANY, item=fg_item, quantity=1, with_operations=1)
	bom.append("items", {"item_code": rm_item, "qty": 1})
	bom.append("operations", {"operation": operation, "workstation": workstation, "time_in_mins": 60})
	bom.insert()
	bom.submit()

	work_order = make_wo_order_test_record(
		item=fg_item,
		qty=1,
		bom_no=bom.name,
		skip_transfer=1,
		stock_uom="Nos",
		wip_warehouse="Work In Progress - _TC",
		fg_warehouse="Finished Goods - _TC",
	)
	job_card = frappe.get_last_doc("Job Card", {"work_order": work_order.name, "operation": operation})
	job_card.coach_job = job
	job_card.append(
		"time_logs",
		{
			"from_time": "2026-01-05 09:00:00",
			"to_time": "2026-01-05 10:00:00",
			"employee": employee,
			"completed_qty": 0,
		},
	)
	job_card.save()
	return job_card


class TestCoachJob(ERPNextTestSuite):
	def test_job_work_needs_what_is_built(self):
		job = make_coach_job(do_not_save=True, job_type="Job Work")
		self.assertRaises(frappe.ValidationError, job.insert)

		job = make_coach_job(job_type="Job Work", what_is_built="Food cart canopy")
		self.assertEqual(job.what_is_built, "Food cart canopy")
		self.assertIn("Food cart canopy", job.title)

	def test_new_build_needs_vehicle(self):
		job = make_coach_job(do_not_save=True, customer_vehicle=None)
		self.assertRaises(frappe.ValidationError, job.insert)

	def test_warranty_needs_original_job(self):
		job = make_coach_job(do_not_save=True, job_type="Warranty Service")
		self.assertRaises(frappe.ValidationError, job.insert)

		job = make_coach_job(do_not_save=True, job_type="Paid Rework")
		self.assertRaises(frappe.ValidationError, job.insert)

	def test_new_job_starts_at_enquiry(self):
		job = make_coach_job(stage="Delivered")
		self.assertEqual(job.stage, "Enquiry")
		self.assertEqual(job.status, "Open")

	@ERPNextTestSuite.change_settings("Manufacturing Settings", {"disable_capacity_planning": 1})
	def test_issue_fills_original_workers(self):
		worker = make_employee("_Test Coach Welder E1")
		supervisor = make_employee("_Test Coach Supervisor S1")
		original = make_coach_job(supervisor=supervisor)
		job_card = make_original_job_card(original.name, worker)
		original.db_set("delivered_on", today())

		warranty = make_coach_job(
			job_type="Warranty Service",
			original_job=original.name,
			customer_vehicle=original.customer_vehicle,
			issues=[{"problem_area": "Fabrication", "description": "Weld cracked at the rear door"}],
		)

		issue = warranty.issues[0]
		worker_name = frappe.db.get_value("Employee", worker, "employee_name")
		self.assertIn(worker_name, issue.original_workers)
		self.assertEqual(issue.original_supervisor, supervisor)
		self.assertEqual(issue.original_job_card, job_card.name)
		self.assertEqual(getdate(issue.original_date), getdate("2026-01-05"))
		self.assertAlmostEqual(issue.original_hours, 1.0, places=2)

	def test_warranty_outside_window_warns_only(self):
		original = make_coach_job()
		original.db_set("delivered_on", add_months(today(), -36))
		frappe.clear_messages()
		warranty = make_coach_job(
			job_type="Warranty Service",
			original_job=original.name,
			customer_vehicle=original.customer_vehicle,
		)
		self.assertTrue(warranty.name)
		self.assertTrue(frappe.get_message_log())

	def test_set_stage_moves_stage_and_status(self):
		from coach_works.services.stage import set_stage

		job = make_coach_job()
		set_stage(job.name, "Delivered")
		job.reload()
		self.assertEqual(job.stage, "Delivered")
		self.assertEqual(job.status, "Closed")

		# saving the form cannot move the stage
		job.stage = "Enquiry"
		job.save()
		job.reload()
		self.assertEqual(job.stage, "Delivered")

	def test_change_stage_is_manager_only(self):
		from coach_works.services.stage import change_stage

		job = make_coach_job()
		user = "coach.supervisor.test@example.com"
		if not frappe.db.exists("User", user):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": user,
					"first_name": "Coach Supervisor Test",
					"send_welcome_email": 0,
					"roles": [{"role": "Coach Supervisor"}],
				}
			).insert(ignore_permissions=True)
		with self.set_user(user):
			self.assertRaises(frappe.PermissionError, change_stage, job.name, "In Work")

		change_stage(job.name, "In Work")
		self.assertEqual(frappe.db.get_value("Coach Job", job.name, "stage"), "In Work")

	def test_make_job_from_lead(self):
		from coach_works.job_work.doctype.coach_job.coach_job import make_job_from_lead

		setup_coach_settings()  # a job needs a company: here the settings company
		lead = frappe.get_doc(
			{
				"doctype": "Lead",
				"lead_name": "_Test Coach Lead",
				"company_name": "_Test Coach Lead Foods",
				"chassis_model": "Tata Ace",
			}
		).insert()

		name = make_job_from_lead(lead.name)
		job = frappe.get_doc("Coach Job", name)
		self.assertEqual(job.lead, lead.name)
		self.assertEqual(job.stage, "Enquiry")
		self.assertEqual(frappe.db.get_value("Customer", job.customer, "lead_name"), lead.name)
		self.assertEqual(
			frappe.db.get_value("Customer Vehicle", job.customer_vehicle, "make_model"), "Tata Ace"
		)
		# a second click opens the same job
		self.assertEqual(make_job_from_lead(lead.name), name)

	def test_customer_vehicle_must_belong_to_customer(self):
		other = make_customer("_Test Coach Other Customer")
		job = make_coach_job()
		job.customer = other
		self.assertRaises(frappe.ValidationError, job.save)


class TestMakeEstimate(ERPNextTestSuite):
	def test_make_estimate_moves_stage_and_fills_template(self):
		from coach_works.job_work.doctype.coach_job.coach_job import make_estimate

		ws = make_workstation("_Test Coach WS", "Work In Progress - _TC", 100)
		op = make_operation("_Test Coach Op", ws)
		template = frappe.get_doc(
			{
				"doctype": "Build Template",
				"template_name": "_Test Job Template",
				"operations": [{"operation": op, "workstation": ws, "planned_hours": 6}],
				"quote_lines": [{"description": "Body work", "qty": 1, "rate": 1000, "is_body_work": 1}],
			}
		).insert()
		job = make_coach_job(build_template=template.name)
		self.assertEqual(job.stage, "Enquiry")

		name = make_estimate(job.name)
		job.reload()
		self.assertEqual(job.stage, "Estimating")

		estimate = frappe.get_doc("Build Estimate", name)
		self.assertEqual(estimate.coach_job, job.name)
		self.assertEqual(estimate.estimate_type, "Initial")
		self.assertEqual(estimate.build_template, template.name)
		self.assertEqual(estimate.operations[0].planned_hours, 6)
		self.assertEqual(estimate.quote_lines[0].description, "Body work")

	def test_additional_estimate_leaves_stage_alone(self):
		from coach_works.job_work.doctype.coach_job.coach_job import make_estimate
		from coach_works.services.stage import set_stage

		job = make_coach_job()
		set_stage(job.name, "In Work")
		name = make_estimate(job.name, "Additional")
		job.reload()
		self.assertEqual(job.stage, "In Work")
		self.assertEqual(frappe.db.get_value("Build Estimate", name, "estimate_type"), "Additional")

	def test_make_estimate_reuses_open_initial_estimate(self):
		from coach_works.job_work.doctype.coach_job.coach_job import make_estimate

		job = make_coach_job()
		first = make_estimate(job.name)
		self.assertEqual(make_estimate(job.name), first)
		self.assertNotEqual(make_estimate(job.name, "Additional"), first)
		frappe.db.set_value("Build Estimate", first, "status", "Quoted")
		self.assertNotEqual(make_estimate(job.name), first)
