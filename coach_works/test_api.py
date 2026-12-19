import frappe
from erpnext.tests.utils import ERPNextTestSuite
from frappe.utils import add_days, flt, nowdate

from coach_works.api import get_dashboard_data
from coach_works.tests.factory import (
	make_advance,
	make_coach_job,
	make_ordered_job,
	make_user,
	setup_coach_settings,
)

KEYS = {
	"stages",
	"late",
	"advance_pending",
	"to_collect",
	"this_month",
	"margin_this_month",
	"by_vehicle_type",
}
MONEY_KEYS = {"total", "received", "advance_due", "short_by"}


class TestDashboard(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()

	def test_dashboard_keys(self):
		late_job = make_coach_job(promised_date=add_days(nowdate(), -3))
		on_time = make_coach_job(promised_date=add_days(nowdate(), 5))
		ordered, _estimate, sales_order = make_ordered_job()

		data = get_dashboard_data()
		self.assertTrue(KEYS <= set(data), set(data))
		self.assertTrue({"delivered", "invoiced", "received"} <= set(data["this_month"]))

		# every open stage, in order, with its colour and how many open jobs sit in it
		open_stages = frappe.get_all(
			"Work Stage", filters={"job_status": "Open"}, pluck="name", order_by="sequence asc"
		)
		self.assertEqual([row["stage"] for row in data["stages"]], open_stages)
		for row in data["stages"]:
			self.assertEqual(set(row), {"stage", "color", "count"})
		counts = {row["stage"]: row["count"] for row in data["stages"]}
		stage = frappe.db.get_value("Coach Job", late_job.name, "stage")
		self.assertEqual(
			counts[stage],
			frappe.db.count("Coach Job", {"status": "Open", "stage": stage}),
		)

		late = [row["name"] for row in data["late"]]
		self.assertIn(late_job.name, late)
		self.assertNotIn(on_time.name, late)

		# an order with no advance waits for one; 60% paid takes it off the list
		pending = [row["sales_order"] for row in data["advance_pending"]]
		self.assertIn(sales_order, pending)
		row = next(r for r in data["advance_pending"] if r["sales_order"] == sales_order)
		self.assertEqual(row["coach_job"], ordered.name)
		self.assertEqual(flt(row["received"]), 0)

		order = frappe.get_doc("Sales Order", sales_order)
		make_advance(order, flt(0.6 * (order.rounded_total or order.grand_total), 2))
		pending = [row["sales_order"] for row in get_dashboard_data()["advance_pending"]]
		self.assertNotIn(sales_order, pending)

	def test_margin_hidden_for_supervisor(self):
		make_coach_job()
		_ordered, _estimate, sales_order = make_ordered_job()
		self.addCleanup(frappe.set_user, "Administrator")

		manager = make_user("dashboard.manager@example.com", ["Coach Manager"])
		frappe.set_user(manager)
		data = get_dashboard_data()
		self.assertIsNotNone(data["margin_this_month"])
		# the manager sees the order waiting for its advance, with the amounts
		row = next(r for r in data["advance_pending"] if r["sales_order"] == sales_order)
		self.assertTrue(MONEY_KEYS <= set(row), row)

		supervisor = make_user("dashboard.supervisor@example.com", ["Coach Supervisor"])
		frappe.set_user(supervisor)
		data = get_dashboard_data()
		self.assertIsNone(data["margin_this_month"])
		# a supervisor cannot read invoices or payments, so sees none of that money either
		self.assertEqual(data["to_collect"], [])
		self.assertIsNone(data["this_month"]["invoiced"])
		self.assertIsNone(data["this_month"]["received"])
		self.assertTrue(data["stages"])
		# a supervisor cannot read Sales Orders, so no order shows as waiting for its advance
		self.assertEqual(data["advance_pending"], [])
