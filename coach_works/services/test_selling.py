import frappe
from frappe.utils import flt, nowdate
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.services.selling import accept_quotation, make_quotation, reject_quotation
from coach_works.tests.factory import (
	make_coach_job,
	make_customer_vehicle,
	make_estimate,
	make_stock_item,
	setup_coach_settings,
)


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


def submitted_quotation(job, **estimate_kwargs):
	"""Estimate -> submitted Quotation. Returns (estimate, quotation)."""
	estimate = make_estimate(job.name, **estimate_kwargs)
	quotation = frappe.get_doc("Quotation", make_quotation(estimate.name))
	quotation.submit()
	return estimate, quotation


class TestAcceptQuotation(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		self.job = make_coach_job()

	def test_quotation_remembers_its_estimate(self):
		estimate, quotation = submitted_quotation(self.job)
		self.assertEqual(quotation.build_estimate, estimate.name)

	def test_accept_creates_submitted_so_with_terms(self):
		estimate, quotation = submitted_quotation(self.job)
		so = frappe.get_doc("Sales Order", accept_quotation(quotation.name))
		self.assertEqual(so.docstatus, 1)
		self.assertEqual(so.coach_job, self.job.name)
		self.assertEqual(so.payment_terms_template, "Coach Works 60-20-20")
		self.assertEqual([flt(r.invoice_portion) for r in so.payment_schedule], [60, 20, 20])
		self.assertAlmostEqual(
			sum(r.payment_amount for r in so.payment_schedule), so.rounded_total or so.grand_total, 2
		)
		self.assertEqual(so.items[0].item_code, f"BW-{self.job.name}")
		self.assertEqual(so.items[0].prevdoc_docname, quotation.name)
		self.assertEqual(frappe.db.get_value("Build Estimate", estimate.name, "status"), "Accepted")

		job = frappe.get_doc("Coach Job", self.job.name)
		self.assertEqual(job.sales_order, so.name)
		self.assertEqual(job.stage, "Ordered")
		self.assertTrue(job.project)
		self.assertEqual(so.project, job.project)
		self.assertEqual(frappe.db.get_value("Project", job.project, "coach_job"), self.job.name)

	def test_accept_rejects_other_quoted_revisions(self):
		first, _first_quotation = submitted_quotation(self.job)
		second, second_quotation = submitted_quotation(self.job)
		accept_quotation(second_quotation.name)
		self.assertEqual(frappe.db.get_value("Build Estimate", second.name, "status"), "Accepted")
		self.assertEqual(frappe.db.get_value("Build Estimate", first.name, "status"), "Rejected")
		self.assertEqual(
			frappe.db.get_value("Build Estimate", first.name, "reject_reason"), "Another revision accepted"
		)

	def test_accept_twice_is_refused(self):
		_estimate, quotation = submitted_quotation(self.job)
		so = accept_quotation(quotation.name)
		with self.assertRaises(frappe.ValidationError) as caught:
			accept_quotation(quotation.name)
		self.assertIn(so, str(caught.exception))
		self.assertEqual(frappe.db.count("Sales Order", {"coach_job": self.job.name, "docstatus": 1}), 1)

	def test_accept_a_second_revision_is_refused(self):
		_first, first_quotation = submitted_quotation(self.job)
		accept_quotation(first_quotation.name)
		_second, second_quotation = submitted_quotation(self.job)
		with self.assertRaises(frappe.ValidationError):
			accept_quotation(second_quotation.name)

	def test_accept_needs_a_submitted_quotation(self):
		estimate = make_estimate(self.job.name)
		draft = make_quotation(estimate.name)
		with self.assertRaises(frappe.ValidationError):
			accept_quotation(draft)

	def test_reject_records_reason(self):
		estimate, quotation = submitted_quotation(self.job)
		reject_quotation(quotation.name, "Too expensive")
		estimate.reload()
		self.assertEqual(estimate.status, "Rejected")
		self.assertEqual(estimate.reject_reason, "Too expensive")
		with self.assertRaises(frappe.ValidationError):
			accept_quotation(quotation.name)

	def test_reject_needs_a_reason(self):
		_estimate, quotation = submitted_quotation(self.job)
		with self.assertRaises(frappe.ValidationError):
			reject_quotation(quotation.name, "  ")

	def test_accept_again_after_the_order_is_cancelled(self):
		first, first_quotation = submitted_quotation(self.job)
		second, second_quotation = submitted_quotation(self.job)
		so = frappe.get_doc("Sales Order", accept_quotation(second_quotation.name))
		so.cancel()
		self.assertFalse(frappe.db.get_value("Coach Job", self.job.name, "sales_order"))
		for estimate in (first, second):
			self.assertEqual(frappe.db.get_value("Build Estimate", estimate.name, "status"), "Quoted")
		new_so = accept_quotation(first_quotation.name)
		self.assertNotEqual(new_so, so.name)
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "sales_order"), new_so)

	def test_invoice_from_order_keeps_the_job(self):
		from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice

		_estimate, quotation = submitted_quotation(self.job)
		so = accept_quotation(quotation.name)
		invoice = make_sales_invoice(so)
		self.assertFalse(invoice.coach_job)
		invoice.insert()
		self.assertEqual(invoice.coach_job, self.job.name)

	def test_delivery_date_is_promised_date_unless_past(self):
		from frappe.utils import add_days

		future = add_days(nowdate(), 20)
		job = make_coach_job(promised_date=future)
		_estimate, quotation = submitted_quotation(job)
		so = frappe.get_doc("Sales Order", accept_quotation(quotation.name))
		self.assertEqual(str(so.delivery_date), future)

		late = make_coach_job(promised_date=add_days(nowdate(), -5))
		_estimate, quotation = submitted_quotation(late)
		so = frappe.get_doc("Sales Order", accept_quotation(quotation.name))
		self.assertEqual(str(so.delivery_date), add_days(nowdate(), 45))

	def test_project_reused_for_same_vehicle(self):
		vehicle = make_customer_vehicle(self.job.customer)
		first = make_coach_job(customer=self.job.customer, customer_vehicle=vehicle)
		second = make_coach_job(customer=self.job.customer, customer_vehicle=vehicle)
		for job in (first, second):
			_estimate, quotation = submitted_quotation(job)
			accept_quotation(quotation.name)
		first_project = frappe.db.get_value("Coach Job", first.name, "project")
		self.assertTrue(first_project)
		self.assertEqual(frappe.db.get_value("Coach Job", second.name, "project"), first_project)

	def test_other_vehicles_get_their_own_project(self):
		other = make_coach_job()
		projects = []
		for job in (self.job, other):
			_estimate, quotation = submitted_quotation(job)
			accept_quotation(quotation.name)
			projects.append(frappe.db.get_value("Coach Job", job.name, "project"))
		self.assertNotEqual(projects[0], projects[1])

	def test_advance_updates_job(self):
		_estimate, quotation = submitted_quotation(self.job)
		so = frappe.get_doc("Sales Order", accept_quotation(quotation.name))
		total = so.rounded_total or so.grand_total
		pe = make_advance(so, 0.6 * total)
		job = frappe.get_doc("Coach Job", self.job.name)
		self.assertAlmostEqual(job.advance_received, 0.6 * total, 2)
		self.assertAlmostEqual(job.balance_due, 0.4 * total, 2)
		self.assertEqual(frappe.db.get_value("Payment Entry", pe.name, "coach_job"), self.job.name)

		pe.cancel()
		job.reload()
		self.assertEqual(job.advance_received, 0)
		self.assertAlmostEqual(job.balance_due, total, 2)


def make_advance(sales_order, amount):
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

	pe = get_payment_entry(
		"Sales Order", sales_order.name, party_amount=amount, bank_account="_Test Bank - _TC"
	)
	pe.reference_no = "ADV-1"
	pe.reference_date = nowdate()
	pe.insert()
	pe.submit()
	return pe
