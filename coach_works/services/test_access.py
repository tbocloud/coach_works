import frappe
from erpnext.tests.utils import ERPNextTestSuite
from frappe.utils import add_to_date, now_datetime

from coach_works.services.access import job_card_has_permission
from coach_works.services.production import get_start_plan, start_work
from coach_works.setup.roles import sync_permissions, sync_roles
from coach_works.tests.factory import COMPANY, make_ordered_job, make_worker, setup_coach_settings
from coach_works.worker_app.api import app_saves

STORE = "Stores - _TC"


class TestAccess(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		sync_roles()
		sync_permissions()
		self.addCleanup(frappe.set_user, "Administrator")
		job, _estimate, _so = make_ordered_job()
		work_order = start_work(job.name, get_start_plan(job.name), STORE)
		self.cards = frappe.get_all(
			"Job Card", filters={"work_order": work_order}, pluck="name", order_by="sequence_id asc"
		)
		self.first, self.second = self.cards[0], self.cards[1]
		self.supervisor_user, _ = make_worker("Coach Test Boss", ["Coach Supervisor"])
		self.worker_user, self.worker = make_worker("Coach Test Labourer", ["Coach Worker"])

	def log_time(self, card: str, employee: str, user: str, **row):
		frappe.set_user(user)
		doc = frappe.get_doc("Job Card", card)
		start = now_datetime()
		doc.append(
			"time_logs",
			{
				"employee": employee,
				"from_time": start,
				"to_time": add_to_date(start, hours=1),
				"completed_qty": 0,
				**row,
			},
		)
		# a worker-only user saves Job Cards only through the worker app
		with app_saves():
			doc.save()
		frappe.set_user("Administrator")
		return frappe.get_doc("Job Card", card)

	def test_supervisor_cannot_log_for_self_logging_worker(self):
		with self.assertRaises(frappe.ValidationError) as caught:
			self.log_time(self.first, self.worker, self.supervisor_user)
		self.assertIn("logs their own work", str(caught.exception))
		self.assertFalse(frappe.db.exists("Job Card Time Log", {"parent": self.first}))

	def test_supervisor_can_log_when_allowed(self):
		frappe.db.set_value("Employee", self.worker, "supervisor_may_log", 1)
		doc = self.log_time(self.first, self.worker, self.supervisor_user)
		self.assertEqual(doc.time_logs[0].logged_by, self.supervisor_user)

	def test_worker_logs_own_work_and_is_tagged(self):
		doc = self.log_time(self.first, self.worker, self.worker_user)
		self.assertEqual(doc.time_logs[0].logged_by, self.worker_user)

	def test_worker_sees_only_own_cards(self):
		self.log_time(self.first, self.worker, self.worker_user)
		frappe.set_user(self.worker_user)
		self.assertEqual(frappe.get_list("Job Card", pluck="name"), [self.first])
		self.assertTrue(frappe.has_permission("Job Card", "read", self.first))
		self.assertFalse(frappe.has_permission("Job Card", "read", self.second))
		frappe.set_user(self.supervisor_user)
		self.assertGreaterEqual(len(frappe.get_list("Job Card", pluck="name")), 2)

	def place_worker_at(self, card: str) -> str:
		place = frappe.db.get_value("Job Card", card, "workstation")
		frappe.db.set_value("Employee", self.worker, "coach_workstation", place)
		return place

	def test_worker_sees_open_cards_at_their_place(self):
		place = self.place_worker_at(self.first)
		frappe.set_user(self.worker_user)
		self.assertEqual(frappe.db.get_value("Employee", self.worker, "coach_workstation"), place)
		listed = frappe.get_list("Job Card", pluck="name")
		self.assertIn(self.first, listed)
		for name in listed:
			self.assertEqual(frappe.db.get_value("Job Card", name, "workstation"), place)
		self.assertTrue(frappe.has_permission("Job Card", "write", self.first))

	def test_worker_without_place_sees_only_own_cards(self):
		frappe.set_user(self.worker_user)
		self.assertEqual(frappe.get_list("Job Card", pluck="name"), [])
		self.assertFalse(frappe.has_permission("Job Card", "read", self.first))

	def test_submitted_card_at_place_is_not_visible(self):
		self.place_worker_at(self.first)
		frappe.db.set_value("Job Card", self.first, "docstatus", 1)
		frappe.set_user(self.worker_user)
		self.assertNotIn(self.first, frappe.get_list("Job Card", pluck="name"))

	def test_new_card_is_allowed_only_at_their_place(self):
		place = self.place_worker_at(self.first)
		new_card = frappe.new_doc("Job Card", workstation=place, company=COMPANY)
		self.assertTrue(job_card_has_permission(new_card, user=self.worker_user))
		elsewhere = frappe.new_doc("Job Card", workstation="Nowhere", company=COMPANY)
		self.assertFalse(job_card_has_permission(elsewhere, user=self.worker_user))
		other_company = frappe.new_doc("Job Card", workstation=place, company="_Test Coach Other Company")
		self.assertFalse(job_card_has_permission(other_company, user=self.worker_user))

	def test_worker_sees_only_own_company_cards_at_their_place(self):
		place = self.place_worker_at(self.first)
		job, _estimate, _so = make_ordered_job()
		work_order = start_work(job.name, get_start_plan(job.name), STORE)
		other = frappe.get_all(
			"Job Card", filters={"work_order": work_order}, pluck="name", order_by="sequence_id asc"
		)[0]
		self.assertEqual(frappe.db.get_value("Job Card", other, "workstation"), place)
		# the same workstation, but a card of another company
		frappe.db.set_value("Job Card", other, "company", "_Test Coach Other Company")
		self.assertEqual(frappe.db.get_value("Employee", self.worker, "company"), COMPANY)
		frappe.set_user(self.worker_user)
		listed = frappe.get_list("Job Card", pluck="name")
		self.assertIn(self.first, listed)
		self.assertNotIn(other, listed)
		self.assertTrue(frappe.has_permission("Job Card", "write", self.first))
		self.assertFalse(frappe.has_permission("Job Card", "read", other))

	def test_worker_cannot_save_a_card_outside_the_worker_app(self):
		self.place_worker_at(self.first)
		frappe.set_user(self.worker_user)
		doc = frappe.get_doc("Job Card", self.first)
		doc.append(
			"time_logs",
			{
				"employee": self.worker,
				"from_time": now_datetime(),
				"to_time": add_to_date(now_datetime(), hours=1),
				"completed_qty": 0,
			},
		)
		with self.assertRaises(frappe.PermissionError) as caught:
			doc.save()
		self.assertIn("Use the worker app for this.", str(caught.exception))
		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.exists("Job Card Time Log", {"parent": self.first}))

	def test_work_done_must_be_an_option(self):
		operation = frappe.db.get_value("Job Card", self.first, "operation")
		frappe.db.set_value("Operation", operation, "work_done_options", "Cutting\n Welding \n\n")
		with self.assertRaises(frappe.ValidationError):
			self.log_time(self.first, self.worker, self.worker_user, work_done="Dancing")
		doc = self.log_time(self.first, self.worker, self.worker_user, work_done="Welding")
		self.assertEqual(doc.time_logs[0].work_done, "Welding")

	def test_no_cost_permission_for_supervisor_or_worker(self):
		roles = frappe.get_all(
			"Custom DocPerm",
			filters={"parent": "Employee", "permlevel": 1, "read": 1},
			pluck="role",
		)
		self.assertNotIn("Coach Supervisor", roles)
		self.assertNotIn("Coach Worker", roles)

	def test_supervisor_cannot_read_orders_or_job_money(self):
		frappe.set_user(self.supervisor_user)
		for doctype in ("Sales Order", "Subcontracting Order"):
			self.assertFalse(frappe.has_permission(doctype, "read"), doctype)
		# what the customer paid and owes is permlevel 1 on the job
		self.assertNotIn(1, frappe.get_meta("Coach Job").get_permlevel_access("read"))
		job = frappe.get_list("Coach Job", fields=["name", "advance_received", "balance_due"], limit=1)[0]
		self.assertNotIn("advance_received", job)
		self.assertNotIn("balance_due", job)

	def test_supervisor_cannot_move_row_to_self_logging_worker(self):
		_other_user, other = make_worker("Coach Test Other", ["Coach Worker"])
		frappe.db.set_value("Employee", self.worker, "supervisor_may_log", 1)
		doc = self.log_time(self.first, self.worker, self.supervisor_user)
		frappe.set_user(self.supervisor_user)
		doc = frappe.get_doc("Job Card", self.first)
		doc.time_logs[0].employee = other
		with self.assertRaises(frappe.ValidationError):
			doc.save()

	def test_logged_by_cannot_be_overwritten(self):
		doc = self.log_time(self.first, self.worker, self.worker_user)
		frappe.set_user(self.worker_user)
		doc = frappe.get_doc("Job Card", self.first)
		doc.time_logs[0].logged_by = "Administrator"
		with app_saves():
			doc.save()
		self.assertEqual(frappe.get_doc("Job Card", self.first).time_logs[0].logged_by, self.worker_user)
