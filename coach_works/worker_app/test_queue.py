import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite
from frappe import _
from frappe.utils import add_days, add_to_date, now_datetime

from coach_works.tests.factory import make_worker, setup_coach_settings
from coach_works.worker_app import queue


def new_id() -> str:
	return str(uuid.uuid4())


def queries_of(call) -> list[str]:
	"""The SQL a call runs, in order."""
	run = frappe.db.sql
	queries = []

	def record(query, *args, **kwargs):
		queries.append(str(query))
		return run(query, *args, **kwargs)

	with patch.object(frappe.db, "sql", side_effect=record):
		call()
	return queries


def iso_z(moment: datetime) -> str:
	"""What a phone's toISOString gives for a UTC moment."""
	return moment.strftime("%Y-%m-%dT%H:%M:%S.000Z")


class TestCorrected(ERPNextTestSuite):
	def check_within(self, got, expected, seconds=2):
		self.assertIsNone(got.tzinfo)
		self.assertLess(abs((got - expected).total_seconds()), seconds)

	def test_corrected_shifts_by_offset(self):
		now = now_datetime()
		phone_now = add_to_date(now, hours=-5)
		at = add_to_date(phone_now, minutes=-10)
		got = queue.corrected(str(at), str(phone_now))
		self.check_within(got, add_to_date(now, minutes=-10))

	def test_corrected_refuses_future(self):
		now = now_datetime()
		with self.assertRaises(frappe.ValidationError):
			queue.corrected(str(add_to_date(now, minutes=10)), str(now))

	def test_corrected_refuses_too_old(self):
		now = now_datetime()
		with self.assertRaises(frappe.ValidationError):
			queue.corrected(str(add_to_date(now, hours=-49)), str(now))

	def test_corrected_takes_a_z_string_in_a_non_utc_site(self):
		# the phone is 5 h slow; its clock reads UTC with a trailing Z
		with patch("frappe.utils.data.get_system_timezone", return_value="Asia/Kolkata"):
			now_utc = datetime.now(UTC)
			phone_now = now_utc - timedelta(hours=5)
			at = phone_now - timedelta(minutes=10)
			got = queue.corrected(iso_z(at), iso_z(phone_now))
			self.check_within(got, now_datetime() - timedelta(minutes=10))
			# site time is 5.5 h ahead of UTC, so UTC taken as local time would be far off
			self.assertGreater((now_datetime() - now_utc.replace(tzinfo=None)).total_seconds(), 5 * 3600)

	def test_corrected_takes_an_offset_string(self):
		with patch("frappe.utils.data.get_system_timezone", return_value="Asia/Kolkata"):
			ist = timezone_ist()
			now_phone = datetime.now(UTC).astimezone(ist) - timedelta(hours=5)
			at = now_phone - timedelta(minutes=10)
			got = queue.corrected(at.isoformat(), now_phone.isoformat())
			self.assertTrue(at.isoformat().endswith("+05:30"))
			self.check_within(got, now_datetime() - timedelta(minutes=10))

	def test_corrected_refuses_unparseable(self):
		for bad in ("not a time", "", None):
			with self.assertRaises(frappe.ValidationError):
				queue.corrected(bad, iso_z(datetime.now(UTC)))
			with self.assertRaises(frappe.ValidationError):
				queue.corrected(iso_z(datetime.now(UTC)), bad)


class TestSiteTime(ERPNextTestSuite):
	def test_typed_time_is_kept_as_it_is(self):
		typed = (now_datetime() - timedelta(minutes=30)).replace(microsecond=0)
		got = queue.site_time(typed.strftime("%Y-%m-%d %H:%M:%S"))
		self.assertIsNone(got.tzinfo)
		self.assertEqual(got, typed)

	def test_future_and_old_refused(self):
		wrong = _("The phone time is wrong. Ask your supervisor.")
		for moment in (add_to_date(now_datetime(), minutes=5), add_to_date(now_datetime(), hours=-49)):
			with self.assertRaises(frappe.ValidationError) as caught:
				queue.site_time(moment.strftime("%Y-%m-%d %H:%M:%S"))
			self.assertIn(wrong, str(caught.exception))
		# a minute ahead is allowed: the phone and server clocks differ a little
		queue.site_time(add_to_date(now_datetime(), minutes=1).strftime("%Y-%m-%d %H:%M:%S"))

	def test_a_time_with_a_zone_is_moved_to_the_site_zone(self):
		with patch("frappe.utils.data.get_system_timezone", return_value="Asia/Kolkata"):
			moment = datetime.now(UTC) - timedelta(minutes=10)
			got = queue.site_time(iso_z(moment))
			self.assertLess(abs((got - (now_datetime() - timedelta(minutes=10))).total_seconds()), 2)

	def test_unparseable_refused(self):
		for bad in ("not a time", "", None):
			with self.assertRaises(frappe.ValidationError):
				queue.site_time(bad)


def timezone_ist():
	from datetime import timezone

	return timezone(timedelta(hours=5, minutes=30))


class TestOnce(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		self.addCleanup(frappe.set_user, "Administrator")
		self.user, self.employee = make_worker("Coach Test Queue", ["Coach Worker"])
		self.other_user, __ = make_worker("Coach Test Queue Two", ["Coach Worker"])

	def test_once_runs_once(self):
		frappe.set_user(self.user)
		calls = []
		client_id = new_id()

		def fn():
			calls.append(1)
			return {"value": 7}

		first = queue.once(client_id, "start", None, fn)
		second = queue.once(client_id, "start", None, fn)
		self.assertEqual(len(calls), 1)
		self.assertEqual(first, second)
		self.assertEqual(first, {"ok": True, "value": 7})

	def test_once_replay_equals_first_return_with_a_datetime(self):
		frappe.set_user(self.user)
		client_id = new_id()
		first = queue.once(client_id, "start", None, lambda: {"at": now_datetime()})
		second = queue.once(client_id, "start", None, lambda: {"at": None})
		self.assertEqual(first, second)
		self.assertIsInstance(first["at"], str)

	def test_once_refusal_is_stored_and_rolled_back(self):
		frappe.set_user(self.user)
		client_id = new_id()

		def fn():
			frappe.get_doc({"doctype": "ToDo", "description": "cw-test-rollback"}).insert(
				ignore_permissions=True
			)
			frappe.throw(_("No good"))

		result = queue.once(client_id, "stop", None, fn)
		self.assertTrue(result["refused"])
		self.assertFalse(result["ok"])
		self.assertEqual(result["reason"], "No good")
		self.assertFalse(frappe.db.exists("ToDo", {"description": "cw-test-rollback"}))
		self.assertEqual(frappe.db.get_value("Worker App Action", client_id, "status"), "refused")
		self.assertFalse(frappe.local.message_log)

	def test_once_permission_error_is_a_refusal(self):
		frappe.set_user(self.user)
		client_id = new_id()

		def fn():
			frappe.throw(_("Not allowed"), frappe.PermissionError)

		result = queue.once(client_id, "start", None, fn)
		self.assertFalse(result["ok"])
		self.assertTrue(result["refused"])
		self.assertEqual(frappe.db.get_value("Worker App Action", client_id, "status"), "refused")

	def test_once_every_other_validation_error_is_stored_as_refused(self):
		frappe.set_user(self.user)
		for error in (frappe.ValidationError, frappe.MandatoryError, frappe.DocstatusTransitionError):
			client_id = new_id()

			def fn(error=error):
				frappe.throw(_("No good"), error)

			result = queue.once(client_id, "start", None, fn)
			self.assertEqual(result, {"ok": False, "refused": True, "reason": "No good"}, error)
			self.assertEqual(frappe.db.get_value("Worker App Action", client_id, "status"), "refused")
			self.assertEqual(queue.once(client_id, "start", None, lambda: {}), result)

	def test_once_document_changed_meanwhile_is_pending_and_the_same_id_runs_again(self):
		frappe.set_user(self.user)
		client_id = new_id()
		todo = {"doctype": "ToDo", "description": "cw-test-mismatch"}

		def overlapped():
			doc = frappe.get_doc(todo).insert(ignore_permissions=True)
			# another request saves the same document
			later = add_days(now_datetime(), 1)
			frappe.db.set_value("ToDo", doc.name, "modified", later, update_modified=False)
			doc.save(ignore_permissions=True)

		result = queue.once(client_id, "start", None, overlapped)
		self.assertEqual(result, {"ok": False, "pending": True})
		self.assertFalse(frappe.db.exists("ToDo", {"description": todo["description"]}))
		self.assertFalse(frappe.db.exists("Worker App Action", client_id))
		self.assertFalse(frappe.local.message_log)

		calls = []

		def fn():
			calls.append(1)
			return {"todo": frappe.get_doc(todo).insert(ignore_permissions=True).name}

		first = queue.once(client_id, "start", None, fn)
		self.assertTrue(first["ok"], first)
		self.assertEqual(queue.once(client_id, "start", None, fn), first)
		self.assertEqual(calls, [1])
		self.assertEqual(frappe.db.count("ToDo", {"description": todo["description"]}), 1)
		self.assertEqual(frappe.db.get_value("Worker App Action", client_id, "status"), "done")

	def test_once_other_users_id_refused(self):
		frappe.set_user(self.user)
		client_id = new_id()
		queue.once(client_id, "start", None, lambda: {})
		frappe.set_user(self.other_user)
		with self.assertRaises(frappe.PermissionError):
			queue.once(client_id, "start", None, lambda: {})

	def test_once_pending_row_is_not_run_again(self):
		frappe.set_user(self.user)
		client_id = new_id()
		frappe.get_doc(
			{
				"doctype": "Worker App Action",
				"client_id": client_id,
				"user": self.user,
				"action": "start",
				"status": "pending",
			}
		).insert(ignore_permissions=True)
		calls = []
		result = queue.once(client_id, "start", None, lambda: calls.append(1) or {})
		self.assertEqual(calls, [])
		self.assertEqual(result, {"ok": False, "pending": True})

	def test_once_refuses_a_client_id_that_is_not_a_uuid(self):
		frappe.set_user(self.user)
		for bad in ("abc", "", None):
			with self.assertRaises(frappe.ValidationError):
				queue.once(bad, "start", None, lambda: {})

	def test_once_takes_a_photo_suffix_only(self):
		frappe.set_user(self.user)
		client_id = f"{new_id()}:photo"
		calls = []
		queue.once(client_id, "photo", None, lambda: calls.append(1) or {})
		queue.once(client_id, "photo", None, lambda: calls.append(1) or {})
		self.assertEqual(calls, [1])
		self.assertTrue(frappe.db.exists("Worker App Action", client_id))
		for bad in (f"{new_id()}:", f"{new_id()}:other", f"{new_id()}:photo:photo"):
			with self.assertRaises(frappe.ValidationError):
				queue.once(bad, "photo", None, lambda: {})

	def test_once_same_id_written_differently_runs_once(self):
		frappe.set_user(self.user)
		client_id = new_id()
		calls = []
		for written in (client_id, client_id.upper(), client_id.replace("-", ""), f"{{{client_id}}}"):
			queue.once(written, "start", None, lambda: calls.append(1) or {})
		self.assertEqual(calls, [1])
		self.assertEqual(queue.canonical_id(client_id.upper()), client_id)
		self.assertTrue(frappe.db.exists("Worker App Action", client_id))

	def test_delete_old_actions(self):
		frappe.set_user(self.user)
		old_id, new_id_ = new_id(), new_id()
		queue.once(old_id, "start", None, lambda: {})
		queue.once(new_id_, "start", None, lambda: {})
		frappe.db.set_value(
			"Worker App Action",
			old_id,
			"creation",
			add_days(now_datetime(), -31),
			update_modified=False,
		)
		queue.delete_old_actions()
		self.assertFalse(frappe.db.exists("Worker App Action", old_id))
		self.assertTrue(frappe.db.exists("Worker App Action", new_id_))
