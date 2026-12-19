import frappe
from erpnext.tests.utils import ERPNextTestSuite
from frappe.utils import flt

from coach_works.services.production import (
	additional_to_start,
	get_start_plan,
	move_to_quality_check,
	start_work,
)
from coach_works.services.selling import accept_quotation, make_quotation
from coach_works.services.stage import set_stage
from coach_works.tests.factory import (
	make_additional_quotation,
	make_coach_job,
	make_estimate,
	make_ordered_job,
	make_stock_item,
	setup_coach_settings,
)

STORE = "Stores - _TC"


def start_additional(job: str, estimate: str) -> str:
	return start_work(job, get_start_plan(job, estimate), STORE, estimate=estimate)


class TestAdditionalWork(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		self.job, self.estimate, self.sales_order = make_ordered_job()
		self.main_work_order = start_work(self.job.name, get_start_plan(self.job.name), STORE)
		self.job.reload()

	def test_additional_work_extends_so_and_adds_work_order(self):
		before = frappe.get_doc("Sales Order", self.sales_order)
		old_rows = [(row.name, row.item_code, flt(row.qty), flt(row.rate)) for row in before.items]

		additional, quotation = make_additional_quotation(self.job)
		self.assertEqual(accept_quotation(quotation.name), self.sales_order)

		so = frappe.get_doc("Sales Order", self.sales_order)
		self.assertEqual(so.docstatus, 1)
		self.assertEqual(frappe.db.count("Sales Order", {"coach_job": self.job.name, "docstatus": 1}), 1)
		# the job's own lines are untouched
		self.assertEqual(
			[(row.name, row.item_code, flt(row.qty), flt(row.rate)) for row in so.items[: len(old_rows)]],
			old_rows,
		)
		added = so.items[-1]
		self.assertEqual(len(so.items), len(old_rows) + 1)
		self.assertEqual(added.item_code, f"BW-{self.job.name}-A1")
		self.assertEqual(flt(added.rate), 50000.0)
		self.assertEqual(added.price_display, "Priced")
		self.assertEqual(added.prevdoc_docname, quotation.name)
		self.assertGreater(flt(so.grand_total), flt(before.grand_total))

		self.assertEqual(frappe.db.get_value("Build Estimate", additional.name, "status"), "Accepted")
		self.assertEqual(frappe.db.get_value("Build Estimate", self.estimate.name, "status"), "Accepted")
		self.assertEqual(frappe.db.get_value("Quotation", quotation.name, "status"), "Ordered")
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "sales_order"), self.sales_order)

		self.assertEqual(additional_to_start(self.job.name), [additional.name])
		work_order = start_additional(self.job.name, additional.name)
		self.assertEqual(additional_to_start(self.job.name), [])

		orders = frappe.get_all(
			"Work Order",
			filters={"coach_job": self.job.name, "docstatus": 1},
			fields=["name", "production_item", "project", "sales_order", "sales_order_item"],
		)
		self.assertEqual(len(orders), 2)
		self.assertEqual(
			{row.production_item for row in orders}, {f"BW-{self.job.name}", f"BW-{self.job.name}-A1"}
		)
		self.assertEqual({row.project for row in orders}, {self.job.project})
		extra = next(row for row in orders if row.name == work_order)
		self.assertEqual(extra.production_item, f"BW-{self.job.name}-A1")
		self.assertEqual(extra.sales_order, self.sales_order)
		self.assertEqual(extra.sales_order_item, added.name)
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "stage"), "In Work")

	def test_to_be_supplied_line_keeps_its_display(self):
		item = make_stock_item("_Test Coach Gensets", rate=100)
		_additional, quotation = make_additional_quotation(
			self.job,
			quote_lines=[
				{"description": "Extra cabin", "rate": 20000, "is_body_work": 1},
				{
					"item_code": item,
					"description": "Generator",
					"rate": 12000,
					"price_display": "To Be Supplied",
				},
			],
		)
		accept_quotation(quotation.name)
		so = frappe.get_doc("Sales Order", self.sales_order)
		rows = {row.item_code: row for row in so.items}
		self.assertEqual(rows[f"BW-{self.job.name}-A1"].price_display, "Priced")
		self.assertEqual(flt(rows[f"BW-{self.job.name}-A1"].rate), 20000.0)
		self.assertEqual(rows[item].price_display, "To Be Supplied")
		self.assertEqual(flt(rows[item].rate), 0)

	def test_accept_additional_twice_is_refused(self):
		_additional, quotation = make_additional_quotation(self.job)
		accept_quotation(quotation.name)
		rows = frappe.db.count("Sales Order Item", {"parent": self.sales_order})
		with self.assertRaises(frappe.ValidationError):
			accept_quotation(quotation.name)
		self.assertEqual(frappe.db.count("Sales Order Item", {"parent": self.sales_order}), rows)

	def test_other_additional_estimates_stay_quoted(self):
		first, first_quotation = make_additional_quotation(self.job)
		second, _second_quotation = make_additional_quotation(self.job)
		accept_quotation(first_quotation.name)
		self.assertEqual(frappe.db.get_value("Build Estimate", first.name, "status"), "Accepted")
		# a different piece of extra work, not a revision of the accepted one
		self.assertEqual(frappe.db.get_value("Build Estimate", second.name, "status"), "Quoted")

	def test_second_additional_gets_A2_and_its_own_work_order(self):
		first, first_quotation = make_additional_quotation(self.job)
		accept_quotation(first_quotation.name)
		first_order = start_additional(self.job.name, first.name)

		second, second_quotation = make_additional_quotation(self.job)
		accept_quotation(second_quotation.name)
		second_order = start_additional(self.job.name, second.name)

		so = frappe.get_doc("Sales Order", self.sales_order)
		codes = [row.item_code for row in so.items]
		self.assertIn(f"BW-{self.job.name}-A1", codes)
		self.assertIn(f"BW-{self.job.name}-A2", codes)
		self.assertEqual(
			frappe.db.get_value("Work Order", first_order, "production_item"), f"BW-{self.job.name}-A1"
		)
		self.assertEqual(
			frappe.db.get_value("Work Order", second_order, "production_item"), f"BW-{self.job.name}-A2"
		)
		self.assertEqual(frappe.db.count("Work Order", {"coach_job": self.job.name, "docstatus": 1}), 3)

	def test_additional_work_started_twice_is_refused(self):
		additional, quotation = make_additional_quotation(self.job)
		accept_quotation(quotation.name)
		work_order = start_additional(self.job.name, additional.name)
		with self.assertRaises(frappe.ValidationError) as caught:
			start_additional(self.job.name, additional.name)
		self.assertIn(work_order, str(caught.exception))

	def test_additional_work_takes_the_job_back_from_quality_check(self):
		set_stage(self.job.name, "Quality Check")
		additional, quotation = make_additional_quotation(self.job)
		accept_quotation(quotation.name)
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "stage"), "Quality Check")
		start_additional(self.job.name, additional.name)
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "stage"), "In Work")

	def test_quality_check_waits_for_the_other_work(self):
		additional, quotation = make_additional_quotation(self.job)
		accept_quotation(quotation.name)
		extra_order = start_additional(self.job.name, additional.name)
		# the main build is done, the additional work is not
		move_to_quality_check(self.job.name, self.main_work_order)
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "stage"), "In Work")
		frappe.db.set_value("Work Order", self.main_work_order, "status", "Completed")
		move_to_quality_check(self.job.name, extra_order)
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "stage"), "Quality Check")

	def test_a_stopped_additional_work_order_keeps_the_job_in_work(self):
		additional, quotation = make_additional_quotation(self.job)
		accept_quotation(quotation.name)
		extra_order = start_additional(self.job.name, additional.name)
		# Stopped is only paused: it can be restarted, so its work is not done
		frappe.db.set_value("Work Order", extra_order, "status", "Stopped")
		move_to_quality_check(self.job.name, self.main_work_order)
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "stage"), "In Work")

	def test_a_closed_additional_work_order_can_be_started_again(self):
		additional, quotation = make_additional_quotation(self.job)
		accept_quotation(quotation.name)
		extra_order = start_additional(self.job.name, additional.name)
		self.assertEqual(additional_to_start(self.job.name), [])
		frappe.db.set_value("Work Order", extra_order, "status", "Closed")
		self.assertEqual(additional_to_start(self.job.name), [additional.name])

	def test_no_additional_work_on_a_delivered_job(self):
		additional, quotation = make_additional_quotation(self.job)
		set_stage(self.job.name, "Delivered")
		rows = frappe.db.count("Sales Order Item", {"parent": self.sales_order})
		with self.assertRaises(frappe.ValidationError) as caught:
			accept_quotation(quotation.name)
		self.assertIn("no additional work can be added", str(caught.exception))
		self.assertEqual(frappe.db.count("Sales Order Item", {"parent": self.sales_order}), rows)
		self.assertEqual(frappe.db.get_value("Build Estimate", additional.name, "status"), "Quoted")

	def test_no_additional_work_started_on_a_delivered_job(self):
		additional, quotation = make_additional_quotation(self.job)
		accept_quotation(quotation.name)
		plan = get_start_plan(self.job.name, additional.name)
		set_stage(self.job.name, "Delivered")
		with self.assertRaises(frappe.ValidationError) as caught:
			start_work(self.job.name, plan, STORE, estimate=additional.name)
		self.assertIn("no additional work can be added", str(caught.exception))
		self.assertEqual(frappe.db.count("Work Order", {"coach_job": self.job.name, "docstatus": 1}), 1)

	def test_balance_due_includes_additional_work(self):
		_additional, quotation = make_additional_quotation(self.job)
		accept_quotation(quotation.name)
		so = frappe.get_doc("Sales Order", self.sales_order)
		job = frappe.get_doc("Coach Job", self.job.name)
		self.assertAlmostEqual(flt(job.balance_due), flt(so.rounded_total or so.grand_total), 2)


class TestAdditionalWorkRefusals(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()

	def test_additional_without_order_is_refused(self):
		job = make_coach_job()
		initial = make_estimate(job.name)
		make_quotation(initial.name)
		_additional, quotation = make_additional_quotation(job)
		with self.assertRaises(frappe.ValidationError):
			accept_quotation(quotation.name)
		self.assertFalse(frappe.db.exists("Sales Order", {"coach_job": job.name, "docstatus": 1}))

	def test_additional_before_the_main_work_is_refused(self):
		job, _estimate, _sales_order = make_ordered_job()
		additional, quotation = make_additional_quotation(job)
		accept_quotation(quotation.name)
		plan = get_start_plan(job.name, additional.name)
		with self.assertRaises(frappe.ValidationError) as caught:
			start_work(job.name, plan, STORE, estimate=additional.name)
		self.assertIn("Start the job's own work first", str(caught.exception))
		self.assertFalse(frappe.db.exists("Work Order", {"coach_job": job.name}))
