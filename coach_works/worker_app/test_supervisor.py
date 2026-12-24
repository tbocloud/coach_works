import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite
from frappe import _
from frappe.utils import get_datetime, now_datetime

from coach_works.events import _work_done_options
from coach_works.install import sync_workstation_capacity
from coach_works.setup.roles import sync_permissions, sync_roles
from coach_works.tests.factory import COMPANY, make_ordered_job, make_worker, setup_coach_settings
from coach_works.worker_app import api, supervisor
from coach_works.worker_app.test_api import MONEY_WORDS, all_keys, iso_z, job_cards, new_id, phone_times
from coach_works.worker_app.test_qc import photo_request

OTHER_COMPANY = "_Test Coach Other Company"


def site_text(minutes_ago: float) -> str:
	"""What the phone sends for a time typed `minutes_ago`: the site's clock, no zone."""
	return (now_datetime() - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S")


class TestSupervisorApi(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		sync_roles()
		sync_permissions()
		self.addCleanup(frappe.set_user, "Administrator")
		self.boss_user, self.boss = make_worker("Coach Test Sup Boss", ["Coach Supervisor"])
		# Fabrication (WS-A), Electrical (WS-B), Paint (WS-A): Paint waits for Fabrication
		self.job, _estimate, _so = make_ordered_job()
		frappe.db.set_value("Coach Job", self.job.name, "supervisor", self.boss)
		cards = job_cards(self.job)
		self.card_a, self.card_b, self.later_card = cards[0], cards[1], cards[2]
		# another job with no supervisor: its cards are not this supervisor's, but a supervisor may write them
		other_job, _estimate, _so = make_ordered_job()
		self.other_card = job_cards(other_job)[0]
		sync_workstation_capacity()
		self.place = frappe.db.get_value("Job Card", self.card_a, "workstation")
		self.worker_user, self.worker = make_worker(
			"Coach Test Sup Worker", ["Coach Worker"], supervisor_may_log=1
		)
		frappe.db.set_value("Employee", self.worker, "coach_workstation", self.place)

	def log(
		self,
		card: str,
		start_ago: int,
		end_ago: int,
		employee: str | None = None,
		work_done: str | None = None,
		client_id: str | None = None,
		phone_now: str | None = None,
		**details,
	) -> dict:
		"""The supervisor logs `employee` (the worker by default) from start_ago to end_ago minutes ago."""
		frappe.set_user(self.boss_user)
		return supervisor.log_for(
			card,
			employee or self.worker,
			site_text(start_ago),
			site_text(end_ago),
			self.option(card) if work_done is None else work_done,
			client_id or new_id(),
			phone_now or iso_z(datetime.now(UTC)),
			**details,
		)

	def option(self, card: str) -> str:
		operation = frappe.db.get_value("Job Card", card, "operation")
		return next(iter(_work_done_options(operation)), "")

	def set_options(self, card: str, options: str) -> None:
		operation = frappe.db.get_value("Job Card", card, "operation")
		frappe.db.set_value("Operation", operation, "work_done_options", options)

	def rows(self, card: str, employee: str | None = None) -> list:
		employee = employee or self.worker
		return [row for row in frappe.get_doc("Job Card", card).time_logs if row.employee == employee]

	def cards_of(self, user: str) -> dict:
		frappe.set_user(user)
		result = json.loads(frappe.as_json(supervisor.supervisor_cards()))
		frappe.set_user("Administrator")
		return result

	@staticmethod
	def by_card(result: dict) -> dict:
		return {
			card["job_card"]: (place["workstation"], card)
			for place in result["places"]
			for card in place["cards"]
		}

	def test_supervisor_sees_own_job_cards_by_place(self):
		result = self.cards_of(self.boss_user)
		listed = self.by_card(result)
		self.assertEqual(set(listed), {self.card_a, self.card_b, self.later_card})
		self.assertEqual(listed[self.card_a][0], self.place)
		self.assertEqual(listed[self.card_a][1]["job"], self.job.name)
		self.assertEqual(listed[self.later_card][1]["blocked_by"], "Fabrication")
		self.assertNotIn(self.other_card, listed)
		self.assertIn({"employee": self.worker, "employee_name": "Coach Test Sup Worker"}, result["workers"])
		for key in all_keys(result):
			for word in MONEY_WORDS:
				self.assertNotIn(word, key.lower())

		# a finished card is not listed
		frappe.db.set_value("Job Card", self.card_b, "status", "Completed")
		self.assertNotIn(self.card_b, self.by_card(self.cards_of(self.boss_user)))

		# a manager sees every open card
		manager_user, _manager = make_worker("Coach Test Sup Manager", ["Coach Manager"])
		listed = self.by_card(self.cards_of(manager_user))
		self.assertIn(self.card_a, listed)
		self.assertIn(self.other_card, listed)

	def test_workers_list_only_those_the_supervisor_may_log_for(self):
		_user, own = make_worker("Coach Test Sup Self Logger", ["Coach Worker"])
		workers = [row["employee"] for row in self.cards_of(self.boss_user)["workers"]]
		self.assertIn(self.worker, workers)
		self.assertNotIn(own, workers)

	def test_running_and_today_shown(self):
		self.assertTrue(self.log(self.card_a, 3, 2)["ok"])
		frappe.set_user(self.worker_user)
		self.assertTrue(api.start(self.card_a, new_id(), **phone_times(1))["ok"])
		_place, card = self.by_card(self.cards_of(self.boss_user))[self.card_a]
		(running,) = card["running"]
		self.assertEqual(running["employee"], self.worker)
		self.assertEqual(running["employee_name"], "Coach Test Sup Worker")
		(open_row,) = [row for row in self.rows(self.card_a) if not row.to_time]
		self.assertEqual(get_datetime(running["since"]), get_datetime(open_row.from_time))
		(today,) = card["today"]
		self.assertEqual(today["employee_name"], "Coach Test Sup Worker")
		self.assertEqual(today["logged_by"], self.boss_user)
		self.assertEqual(today["work_done"] or "", self.option(self.card_a))
		self.assertLess(get_datetime(today["from_time"]), get_datetime(today["to_time"]))

	def test_log_for_allowed_worker(self):
		self.set_options(self.card_a, "Cutting\nWelding")
		client_id = new_id()
		result = self.log(self.card_a, 60, 30, work_done="Welding", client_id=client_id, remark="Roof")
		(row,) = self.rows(self.card_a)
		self.assertEqual(result, {"ok": True, "log": row.name})
		self.assertEqual(row.logged_by, self.boss_user)
		self.assertEqual(row.work_done, "Welding")
		self.assertEqual(row.remarks, "Roof")
		self.assertAlmostEqual(
			(get_datetime(row.to_time) - get_datetime(row.from_time)).total_seconds(), 1800, delta=2
		)
		# a replay logs nothing more
		self.assertEqual(self.log(self.card_a, 60, 30, work_done="Welding", client_id=client_id), result)
		self.assertEqual(len(self.rows(self.card_a)), 1)
		self.assertEqual(frappe.db.get_value("Worker App Action", client_id, "action"), "log")

	def test_log_photo_sets_row_photo(self):
		client_id = new_id()
		self.assertTrue(self.log(self.card_a, 60, 30, client_id=client_id)["ok"])
		with patch.object(frappe.local, "request", photo_request(), create=True):
			result = api.attach_photo(client_id)
		self.assertTrue(result["ok"], result)
		(row,) = self.rows(self.card_a)
		self.assertTrue(row.photo.startswith("/private/files/"))
		self.assertEqual(result["photo"], row.photo)
		self.assertEqual(row.logged_by, self.boss_user)

	def test_log_photo_of_other_user_refused(self):
		client_id = new_id()
		self.assertTrue(self.log(self.card_a, 60, 30, client_id=client_id)["ok"])
		# the worker the row belongs to did not make the log action
		frappe.set_user(self.worker_user)
		with patch.object(frappe.local, "request", photo_request(), create=True):
			result = api.attach_photo(client_id)
		self.assertFalse(result["ok"])
		self.assertEqual(result["reason"], _("This action could not be found."))
		(row,) = self.rows(self.card_a)
		self.assertFalse(row.photo)

	def test_log_for_not_allowed_worker_refused(self):
		_user, own = make_worker("Coach Test Sup Self Logger", ["Coach Worker"])
		result = self.log(self.card_a, 60, 30, employee=own)
		self.assertFalse(result["ok"])
		self.assertTrue(result["refused"])
		self.assertEqual(
			result["reason"],
			_("{0} logs their own work. Ask the manager to allow supervisor logging for them.").format(
				"Coach Test Sup Self Logger"
			),
		)
		self.assertEqual(self.rows(self.card_a, own), [])

	def test_worker_cannot_call_supervisor_api(self):
		frappe.set_user(self.worker_user)
		with self.assertRaises(frappe.PermissionError):
			supervisor.supervisor_cards()
		now = iso_z(datetime.now(UTC))
		with self.assertRaises(frappe.PermissionError):
			supervisor.log_for(self.card_a, self.worker, now, now, "", new_id(), now)
		self.assertEqual(self.rows(self.card_a), [])

	def test_refused_list_shows_worker_refusals(self):
		frappe.set_user(self.worker_user)
		client_id = new_id()
		self.assertFalse(api.start(self.later_card, client_id, **phone_times(0))["ok"])
		refused = self.cards_of(self.boss_user)["refused"]
		(row,) = [row for row in refused if row["client_id"] == client_id]
		self.assertEqual(row["employee_name"], "Coach Test Sup Worker")
		self.assertEqual(row["action"], "start")
		self.assertEqual(row["job_card"], self.later_card)
		self.assertEqual(row["reason"], _("First finish {0}.").format("Fabrication"))
		self.assertTrue(row["creation"])

	def test_refused_list_holds_only_queued_actions(self):
		queued = {"start", "stop", "log", "photo"}
		online = {"issue", "return", "place", "finish", "qc_save", "qc_submit"}
		ids = {}
		for action in sorted(queued | online):
			ids[action] = new_id()
			frappe.get_doc(
				{
					"doctype": "Worker App Action",
					"client_id": ids[action],
					"user": self.boss_user,
					"employee": self.boss,
					"action": action,
					"job_card": self.card_a,
					"status": "refused",
					"reason": "Test reason",
				}
			).insert(ignore_permissions=True)
		listed = {row["client_id"]: row["action"] for row in self.cards_of(self.boss_user)["refused"]}
		self.assertEqual({action for action, client_id in ids.items() if client_id in listed}, queued)

	def test_end_before_start_refused(self):
		result = self.log(self.card_a, 30, 60)
		self.assertFalse(result["ok"])
		self.assertEqual(result["reason"], _("End time must be after start time."))
		self.assertEqual(self.rows(self.card_a), [])

	def test_log_for_overlapping_period_refused(self):
		self.assertTrue(self.log(self.card_a, 60, 30)["ok"])
		result = self.log(self.other_card, 50, 20)
		self.assertFalse(result["ok"])
		self.assertTrue(result["refused"])
		self.assertIn("already working", result["reason"])
		self.assertEqual(self.rows(self.other_card), [])

	def test_log_for_over_a_running_log_refused(self):
		frappe.set_user(self.worker_user)
		self.assertTrue(api.start(self.card_a, new_id(), **phone_times(30))["ok"])
		result = self.log(self.other_card, 40, 20)
		self.assertFalse(result["ok"])
		self.assertIn("Stop it first", result["reason"])
		self.assertEqual(self.rows(self.other_card), [])
		(row,) = self.rows(self.card_a)
		self.assertIsNone(row.to_time)

	def test_log_for_needs_work_done_when_there_are_options(self):
		self.set_options(self.card_a, "Cutting\nWelding")
		result = self.log(self.card_a, 60, 30, work_done=" ")
		self.assertFalse(result["ok"])
		self.assertEqual(result["reason"], _("Choose what you did."))
		self.assertEqual(self.rows(self.card_a), [])

	def test_typed_times_are_kept_whatever_the_phone_clock(self):
		start, end = site_text(60), site_text(30)
		# a phone two hours fast and one a day slow: the typed times do not move
		for phone_now, card in (
			(iso_z(datetime.now(UTC) + timedelta(hours=2)), self.card_a),
			(iso_z(datetime.now(UTC) - timedelta(days=1)), self.other_card),
		):
			frappe.set_user(self.boss_user)
			result = supervisor.log_for(card, self.worker, start, end, self.option(card), new_id(), phone_now)
			self.assertTrue(result["ok"], result)
			(row,) = self.rows(card)
			self.assertEqual(get_datetime(row.from_time), get_datetime(start))
			self.assertEqual(get_datetime(row.to_time), get_datetime(end))
			# the second card's log must not overlap the first
			start, end = site_text(25), site_text(10)

	def test_future_or_old_typed_times_refused(self):
		wrong = _("The phone time is wrong. Ask your supervisor.")
		for start_ago, end_ago in ((30, -10), (49 * 60, 48 * 60 + 30)):
			result = self.log(self.card_a, start_ago, end_ago)
			self.assertFalse(result["ok"])
			self.assertEqual(result["reason"], wrong)
		self.assertEqual(self.rows(self.card_a), [])

	def test_supervisor_sees_only_own_company(self):
		frappe.db.set_value("Job Card", self.card_b, "company", OTHER_COMPANY)
		self.assertEqual(frappe.db.get_value("Employee", self.boss, "company"), COMPANY)
		listed = self.by_card(self.cards_of(self.boss_user))
		self.assertIn(self.card_a, listed)
		self.assertNotIn(self.card_b, listed)
		# a manager too sees only their own company's cards and workers
		manager_user, _manager = make_worker("Coach Test Sup Manager", ["Coach Manager"])
		self.assertNotIn(self.card_b, self.by_card(self.cards_of(manager_user)))
		frappe.db.set_value("Employee", self.worker, "company", OTHER_COMPANY)
		workers = [row["employee"] for row in self.cards_of(self.boss_user)["workers"]]
		self.assertNotIn(self.worker, workers)
