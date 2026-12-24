import io
import json
import struct
import uuid
import zlib
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite
from frappe import _
from frappe.utils import add_to_date, get_datetime, now_datetime
from PIL import Image
from werkzeug.test import EnvironBuilder

from coach_works.events import _work_done_options
from coach_works.install import WORKSTATION_CAPACITY, sync_workstation_capacity
from coach_works.services.production import get_start_plan, start_work
from coach_works.setup.roles import sync_permissions, sync_roles
from coach_works.tests.factory import (
	make_ordered_job,
	make_user,
	make_worker,
	make_workstation,
	setup_coach_settings,
)
from coach_works.worker_app import api

STORE = "Stores - _TC"
MONEY_WORDS = ("rate", "cost", "amount", "price", "hourly")


def new_id() -> str:
	return str(uuid.uuid4())


def iso_z(moment: datetime) -> str:
	"""What a phone's toISOString gives for a UTC moment."""
	return moment.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def phone_times(minutes_ago: int) -> dict:
	now = datetime.now(UTC)
	return {"at": iso_z(now - timedelta(minutes=minutes_ago)), "phone_now": iso_z(now)}


def png_header(width: int, height: int) -> bytes:
	"""A small PNG file that says it is `width` x `height` pixels."""

	def chunk(kind: bytes, data: bytes) -> bytes:
		return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

	header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
	return (
		b"\x89PNG\r\n\x1a\n"
		+ chunk(b"IHDR", header)
		+ chunk(b"IDAT", zlib.compress(b"\x00" * 64))
		+ chunk(b"IEND", b"")
	)


def all_keys(value) -> list[str]:
	if isinstance(value, dict):
		keys = list(value)
		for inner in value.values():
			keys += all_keys(inner)
		return keys
	if isinstance(value, list):
		return [key for inner in value for key in all_keys(inner)]
	return []


def job_cards(job) -> list[str]:
	work_order = start_work(job.name, get_start_plan(job.name), STORE)
	return frappe.get_all(
		"Job Card", filters={"work_order": work_order}, pluck="name", order_by="sequence_id asc"
	)


class TestWorkerApi(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		sync_roles()
		sync_permissions()
		self.addCleanup(frappe.set_user, "Administrator")
		# two jobs' first operations: both at one place, and neither waits for an earlier operation
		self.job, _estimate, _so = make_ordered_job()
		cards = job_cards(self.job)
		# Fabrication (WS-A), Electrical (WS-B), Paint (WS-A): Paint waits for Fabrication
		self.card_a, self.later_card = cards[0], cards[2]
		other_job, _estimate, _so = make_ordered_job()
		self.card_b = job_cards(other_job)[0]
		sync_workstation_capacity()
		self.place = frappe.db.get_value("Job Card", self.card_a, "workstation")
		self.assertEqual(frappe.db.get_value("Job Card", self.card_b, "workstation"), self.place)
		self.worker_user, self.worker = make_worker("Coach Test Api Worker", ["Coach Worker"])
		frappe.db.set_value("Employee", self.worker, "coach_workstation", self.place)

	def start(self, card: str, minutes_ago: int = 0, client_id: str | None = None) -> dict:
		frappe.set_user(self.worker_user)
		return api.start(card, client_id or new_id(), **phone_times(minutes_ago))

	def stop(self, card: str, minutes_ago: int = 0, client_id: str | None = None, **details) -> dict:
		frappe.set_user(self.worker_user)
		details.setdefault("work_done", self.option(card))
		return api.stop(card, client_id or new_id(), **phone_times(minutes_ago), **details)

	def my_rows(self, card: str) -> list:
		doc = frappe.get_doc("Job Card", card)
		return [row for row in doc.time_logs if row.employee == self.worker]

	def set_options(self, card: str, options: str) -> None:
		operation = frappe.db.get_value("Job Card", card, "operation")
		frappe.db.set_value("Operation", operation, "work_done_options", options)

	def test_my_cards_lists_place_cards_without_money(self):
		vehicle = frappe.db.get_value("Coach Job", self.job.name, "customer_vehicle")
		frappe.db.set_value("Customer Vehicle", vehicle, "registration_no", "KL-11 T 1234")
		frappe.set_user(self.worker_user)
		result = json.loads(frappe.as_json(api.my_cards()))
		self.assertEqual(result["employee"], self.worker)
		self.assertEqual(result["place"], self.place)
		cards = {card["job_card"]: card for card in result["cards"]}
		self.assertIn(self.card_a, cards)
		self.assertEqual(cards[self.card_a]["vehicle"], "KL-11 T 1234")
		self.assertEqual(cards[self.card_a]["job"], self.job.name)
		self.assertIsNone(cards[self.card_a]["running_since"])
		for key in all_keys(result):
			for word in MONEY_WORDS:
				self.assertNotIn(word, key.lower())

	def test_my_cards_puts_running_first_and_hides_completed(self):
		self.start(self.card_b, minutes_ago=30)
		frappe.db.set_value("Job Card", self.card_a, "status", "Completed")
		frappe.set_user(self.worker_user)
		cards = api.my_cards()["cards"]
		self.assertEqual(cards[0]["job_card"], self.card_b)
		self.assertIsNotNone(cards[0]["running_since"])
		self.assertGreaterEqual(cards[0]["minutes_today"], 0)
		self.assertNotIn(self.card_a, [card["job_card"] for card in cards])

	def test_later_operation_is_listed_blocked_and_start_refused(self):
		frappe.set_user(self.worker_user)
		cards = {card["job_card"]: card for card in api.my_cards()["cards"]}
		self.assertEqual(cards[self.later_card]["blocked_by"], "Fabrication")
		self.assertIsNone(cards[self.card_a]["blocked_by"])
		client_id = new_id()
		result = self.start(self.later_card, client_id=client_id)
		self.assertFalse(result["ok"])
		self.assertTrue(result["refused"])
		self.assertEqual(result["reason"], _("First finish {0}.").format("Fabrication"))
		self.assertEqual(frappe.db.get_value("Worker App Action", client_id, "status"), "refused")
		self.assertEqual(self.my_rows(self.later_card), [])

	def test_start_on_the_running_card_does_nothing(self):
		self.start(self.card_a, minutes_ago=30)
		result = self.start(self.card_a, minutes_ago=10)
		self.assertEqual(result, {"ok": True, "already_running": True, "stopped": None})
		(row,) = self.my_rows(self.card_a)
		self.assertIsNone(row.to_time)

	def changed_meanwhile(self, reader: str):
		"""Patch api.`reader`: another request saves the card between its read and this one's save."""
		read = getattr(api, reader)

		def read_then_changed(card, *args):
			result = read(card, *args)
			name = card if isinstance(card, str) else card.name
			later = add_to_date(now_datetime(), seconds=5)
			frappe.db.set_value("Job Card", name, "modified", later, update_modified=False)
			return result

		return patch.object(api, reader, side_effect=read_then_changed)

	def test_start_and_stop_that_overlap_a_change_of_the_card_are_sent_again(self):
		start_id, stop_id = new_id(), new_id()
		pending = {"ok": False, "pending": True}
		with self.changed_meanwhile("_open_card"):
			self.assertEqual(self.start(self.card_a, 60, start_id), pending)
		self.assertEqual(self.my_rows(self.card_a), [])
		first = self.start(self.card_a, 60, start_id)
		self.assertTrue(first["ok"], first)
		self.assertEqual(self.start(self.card_a, 60, start_id), first)

		with self.changed_meanwhile("_open_card"):
			self.assertEqual(self.stop(self.card_a, 30, stop_id), pending)
		(row,) = self.my_rows(self.card_a)
		self.assertIsNone(row.to_time)
		self.assertTrue(self.stop(self.card_a, 30, stop_id)["ok"])
		(row,) = self.my_rows(self.card_a)
		self.assertIsNotNone(row.to_time)

	def test_start_that_overlaps_a_change_of_the_earlier_card_is_sent_again(self):
		self.start(self.card_a, minutes_ago=60)
		client_id = new_id()
		# _row is read only while the earlier card's log is closed
		with self.changed_meanwhile("_row"):
			result = self.start(self.card_b, 30, client_id)
		self.assertEqual(result, {"ok": False, "pending": True})
		self.assertEqual(self.my_rows(self.card_b), [])
		(row,) = self.my_rows(self.card_a)
		self.assertIsNone(row.to_time)
		self.assertEqual(self.start(self.card_b, 30, client_id), {"ok": True, "stopped": self.card_a})
		self.assertEqual(len(self.my_rows(self.card_b)), 1)

	def test_two_workers_overlap_at_one_place(self):
		other_user, other = make_worker("Coach Test Api Worker Two", ["Coach Worker"])
		frappe.db.set_value("Employee", other, "coach_workstation", self.place)
		self.assertEqual(self.start(self.card_a, minutes_ago=60)["ok"], True)
		frappe.set_user(other_user)
		self.assertEqual(api.start(self.card_b, new_id(), **phone_times(50))["ok"], True)
		self.assertEqual(self.stop(self.card_a, minutes_ago=20)["ok"], True)
		frappe.set_user(other_user)
		result = api.stop(self.card_b, new_id(), **phone_times(10), work_done=self.option(self.card_b))
		self.assertEqual(result["ok"], True, result)
		(row_b,) = [row for row in frappe.get_doc("Job Card", self.card_b).time_logs if row.employee == other]
		self.assertIsNotNone(row_b.to_time)

	def test_sync_workstation_capacity(self):
		frappe.db.set_value("Workstation", self.place, "production_capacity", 1)
		busy = make_workstation("_Test Coach WS-Api", "Work In Progress - _TC")
		frappe.db.set_value("Workstation", busy, "production_capacity", 3)
		sync_workstation_capacity()
		self.assertEqual(
			frappe.db.get_value("Workstation", self.place, "production_capacity"), WORKSTATION_CAPACITY
		)
		self.assertEqual(frappe.db.get_value("Workstation", busy, "production_capacity"), 3)

	def test_new_workstation_gets_capacity(self):
		plain = make_workstation("_Test Coach WS-Api New", "Work In Progress - _TC")
		self.assertEqual(
			frappe.db.get_value("Workstation", plain, "production_capacity"), WORKSTATION_CAPACITY
		)
		kept = frappe.get_doc(
			{
				"doctype": "Workstation",
				"workstation_name": "_Test Coach WS-Api Three",
				"warehouse": "Work In Progress - _TC",
				"production_capacity": 3,
			}
		).insert()
		self.assertEqual(kept.production_capacity, 3)

	def open_row(self, card: str, minutes_ago: int) -> None:
		"""An open log written past the app, as a second request racing the first could leave."""
		doc = frappe.get_doc("Job Card", card)
		doc.append(
			"time_logs",
			{
				"employee": self.worker,
				"from_time": now_datetime() - timedelta(minutes=minutes_ago),
				"completed_qty": 0,
			},
		)
		doc.save()

	def test_start_closes_every_open_row(self):
		third_job, _estimate, _so = make_ordered_job()
		card_c = job_cards(third_job)[0]
		self.open_row(self.card_a, 60)
		self.open_row(self.card_b, 50)
		result = self.start(card_c, minutes_ago=10)
		self.assertEqual(result, {"ok": True, "stopped": self.card_b})
		(row_a,) = self.my_rows(self.card_a)
		(row_b,) = self.my_rows(self.card_b)
		(row_c,) = self.my_rows(card_c)
		# one after the other: ERPNext refuses two closed logs of one worker that overlap
		self.assertEqual(get_datetime(row_a.to_time), get_datetime(row_b.from_time))
		self.assertEqual(get_datetime(row_b.to_time), get_datetime(row_c.from_time))
		self.assertEqual(api.running_logs(self.worker)[0].row, row_c.name)
		self.assertEqual(len(api.running_logs(self.worker)), 1)

	def test_start_refused_when_the_earlier_job_cannot_stop(self):
		self.start(self.card_a, minutes_ago=60)
		work_order = frappe.db.get_value("Job Card", self.card_a, "work_order")
		frappe.db.set_value("Work Order", work_order, "status", "Closed")
		result = self.start(self.card_b, minutes_ago=30)
		self.assertFalse(result["ok"])
		self.assertEqual(result["reason"], _("Your earlier job could not be stopped. Ask your supervisor."))
		self.assertEqual(self.my_rows(self.card_b), [])
		(row_a,) = self.my_rows(self.card_a)
		self.assertIsNone(row_a.to_time)

	def test_running_log_skips_finished_cards(self):
		self.start(self.card_a, minutes_ago=60)
		frappe.db.set_value("Job Card", self.card_a, "status", "Completed")
		self.assertIsNone(api.running_log(self.worker))
		self.assertTrue(self.start(self.card_b, minutes_ago=30)["ok"])

	def test_start_at_another_place_refused(self):
		elsewhere = frappe.get_all(
			"Job Card",
			filters={"work_order": frappe.db.get_value("Job Card", self.card_a, "work_order")},
			pluck="name",
			order_by="sequence_id asc",
		)[1]
		self.assertNotEqual(frappe.db.get_value("Job Card", elsewhere, "workstation"), self.place)
		result = self.start(elsewhere)
		self.assertFalse(result["ok"])
		self.assertTrue(result["refused"])
		self.assertEqual(self.my_rows(elsewhere), [])

	def test_my_cards_puts_time_today_before_the_rest(self):
		self.start(self.card_a, minutes_ago=3)
		self.stop(self.card_a, minutes_ago=1)
		# the other card changed last, so by date alone it would come first
		frappe.db.set_value(
			"Job Card", self.card_b, "modified", now_datetime() + timedelta(minutes=1), update_modified=False
		)
		frappe.set_user(self.worker_user)
		names = [card["job_card"] for card in api.my_cards()["cards"]]
		self.assertLess(names.index(self.card_a), names.index(self.card_b))

	def option(self, card: str) -> str:
		operation = frappe.db.get_value("Job Card", card, "operation")
		return next(iter(_work_done_options(operation)), "")

	def test_start_creates_running_log(self):
		result = self.start(self.card_a)
		self.assertEqual(result, {"ok": True, "stopped": None})
		rows = self.my_rows(self.card_a)
		self.assertEqual(len(rows), 1)
		self.assertIsNone(rows[0].to_time)
		self.assertEqual(rows[0].logged_by, self.worker_user)
		self.assertEqual(frappe.db.get_value("Job Card", self.card_a, "status"), "Work In Progress")
		self.assertEqual(api.running_log(self.worker), (self.card_a, rows[0].name))

	def test_start_twice_same_client_id_one_log(self):
		client_id = new_id()
		first = self.start(self.card_a, client_id=client_id)
		second = self.start(self.card_a, client_id=client_id)
		self.assertEqual(first, second)
		self.assertEqual(len(self.my_rows(self.card_a)), 1)

	def test_start_other_card_closes_running(self):
		self.start(self.card_a, minutes_ago=60)
		result = self.start(self.card_b, minutes_ago=30)
		self.assertEqual(result, {"ok": True, "stopped": self.card_a})
		(row_a,) = self.my_rows(self.card_a)
		(row_b,) = self.my_rows(self.card_b)
		self.assertIsNotNone(row_a.to_time)
		self.assertEqual(get_datetime(row_a.to_time), get_datetime(row_b.from_time))
		self.assertIsNone(row_b.to_time)
		self.assertEqual(api.running_log(self.worker), (self.card_b, row_b.name))

	def test_running_log_started_by_supervisor_is_closed(self):
		supervisor_user, _supervisor = make_worker("Coach Test Api Boss", ["Coach Supervisor"])
		frappe.db.set_value("Employee", self.worker, "supervisor_may_log", 1)
		frappe.set_user(supervisor_user)
		doc = frappe.get_doc("Job Card", self.card_a)
		doc.append(
			"time_logs",
			{
				"employee": self.worker,
				"from_time": now_datetime() - timedelta(minutes=60),
				"completed_qty": 0,
			},
		)
		doc.save()
		result = self.start(self.card_b, minutes_ago=30)
		self.assertEqual(result, {"ok": True, "stopped": self.card_a})
		(row_a,) = self.my_rows(self.card_a)
		self.assertEqual(row_a.logged_by, supervisor_user)
		(row_b,) = self.my_rows(self.card_b)
		self.assertEqual(get_datetime(row_a.to_time), get_datetime(row_b.from_time))

	def test_stop_sets_details(self):
		self.set_options(self.card_a, "Cutting\nWelding")
		self.start(self.card_a, minutes_ago=60)
		result = self.stop(self.card_a, minutes_ago=10, work_done="Welding", remark="Left side done")
		(row,) = self.my_rows(self.card_a)
		self.assertEqual(result, {"ok": True, "log": row.name})
		self.assertIsNotNone(row.to_time)
		self.assertGreater(get_datetime(row.to_time), get_datetime(row.from_time))
		self.assertEqual(row.work_done, "Welding")
		self.assertEqual(row.remarks, "Left side done")
		self.assertIsNone(api.running_log(self.worker))

	def test_stop_without_running_refused(self):
		result = self.stop(self.card_a, work_done="Welding")
		self.assertFalse(result["ok"])
		self.assertTrue(result["refused"])
		self.assertEqual(result["reason"], _("This job was already stopped."))
		self.assertEqual(self.my_rows(self.card_a), [])

	def test_stop_after_closed_elsewhere_refused(self):
		self.start(self.card_a, minutes_ago=60)
		self.start(self.card_b, minutes_ago=30)
		result = self.stop(self.card_a, minutes_ago=10)
		self.assertFalse(result["ok"])
		self.assertEqual(result["reason"], _("This job was already stopped."))
		self.assertEqual(len(self.my_rows(self.card_a)), 1)

	def test_stop_needs_work_done_when_there_are_options(self):
		self.set_options(self.card_a, "Cutting\nWelding")
		self.start(self.card_a, minutes_ago=60)
		result = self.stop(self.card_a, minutes_ago=10, work_done=" ")
		self.assertFalse(result["ok"])
		self.assertEqual(result["reason"], _("Choose what you did."))
		(row,) = self.my_rows(self.card_a)
		self.assertIsNone(row.to_time)

	def test_stop_without_options_needs_no_work_done(self):
		self.set_options(self.card_a, "")
		self.start(self.card_a, minutes_ago=60)
		result = self.stop(self.card_a, minutes_ago=10, work_done="")
		self.assertTrue(result["ok"], result)

	def test_stop_bad_work_done_refused(self):
		self.set_options(self.card_a, "Cutting\nWelding")
		self.start(self.card_a, minutes_ago=60)
		client_id = new_id()
		result = self.stop(self.card_a, minutes_ago=10, client_id=client_id, work_done="Dancing")
		self.assertFalse(result["ok"])
		self.assertTrue(result["refused"])
		self.assertIn("Cutting, Welding", result["reason"])
		self.assertEqual(frappe.db.get_value("Worker App Action", client_id, "status"), "refused")
		(row,) = self.my_rows(self.card_a)
		self.assertIsNone(row.to_time)

	def test_attach_photo_sets_row_photo(self):
		self.start(self.card_a, minutes_ago=60)
		stop_id = new_id()
		stopped = self.stop(self.card_a, minutes_ago=10, client_id=stop_id)
		buffer = io.BytesIO()
		Image.new("RGB", (4, 4), "red").save(buffer, "PNG")
		request = EnvironBuilder(
			method="POST", data={"file": (io.BytesIO(buffer.getvalue()), "photo.png", "image/png")}
		).get_request()
		with patch.object(frappe.local, "request", request, create=True):
			result = api.attach_photo(stop_id)
			again = api.attach_photo(stop_id)
		self.assertTrue(result["ok"], result)
		self.assertEqual(result, again)
		(row,) = self.my_rows(self.card_a)
		self.assertEqual(row.name, stopped["log"])
		self.assertTrue(row.photo.startswith("/private/files/"))
		self.assertEqual(result["photo"], row.photo)
		files = frappe.get_all(
			"File",
			filters={"attached_to_doctype": "Job Card", "attached_to_name": self.card_a},
			fields=["is_private", "file_url"],
		)
		self.assertEqual([(f.is_private, f.file_url) for f in files], [(1, row.photo)])

	def test_attach_photo_drops_exif(self):
		self.start(self.card_a, minutes_ago=60)
		stop_id = new_id()
		self.stop(self.card_a, minutes_ago=10, client_id=stop_id)
		exif = Image.Exif()
		exif[0x010F] = "Test Camera Maker"
		buffer = io.BytesIO()
		Image.new("RGB", (8, 8), "blue").save(buffer, "JPEG", exif=exif)
		self.assertTrue(Image.open(io.BytesIO(buffer.getvalue())).getexif())
		request = EnvironBuilder(
			method="POST", data={"file": (io.BytesIO(buffer.getvalue()), "photo.jpg", "image/jpeg")}
		).get_request()
		with patch.object(frappe.local, "request", request, create=True):
			result = api.attach_photo(stop_id)
		self.assertTrue(result["ok"], result)
		stored = frappe.get_doc("File", {"file_url": result["photo"]}).get_content()
		image = Image.open(io.BytesIO(stored))
		self.assertEqual(image.format, "JPEG")
		self.assertFalse(image.getexif())

	def test_attach_photo_of_another_users_stop_refused(self):
		self.start(self.card_a, minutes_ago=60)
		stop_id = new_id()
		self.stop(self.card_a, minutes_ago=10, client_id=stop_id)
		frappe.set_user("Administrator")
		other_user, _other = make_worker("Coach Test Api Worker Three", ["Coach Worker"])
		frappe.set_user(other_user)
		result = api.attach_photo(stop_id)
		self.assertFalse(result["ok"])
		self.assertEqual(result["reason"], _("This action could not be found."))
		(row,) = self.my_rows(self.card_a)
		self.assertFalse(row.photo)

	def test_attach_photo_refuses_a_file_that_is_not_an_image(self):
		self.start(self.card_a, minutes_ago=60)
		stop_id = new_id()
		self.stop(self.card_a, minutes_ago=10, client_id=stop_id)
		request = EnvironBuilder(
			method="POST", data={"file": (io.BytesIO(b"not an image"), "photo.png", "image/png")}
		).get_request()
		with patch.object(frappe.local, "request", request, create=True):
			result = api.attach_photo(stop_id)
		self.assertFalse(result["ok"])
		self.assertEqual(result["reason"], _("Only a photo can be added."))

	def test_attach_photo_refuses_a_huge_picture_before_decoding_it(self):
		self.start(self.card_a, minutes_ago=60)
		stop_id = new_id()
		self.stop(self.card_a, minutes_ago=10, client_id=stop_id)
		content = png_header(6000, 6000)
		self.assertLess(len(content), 1024)
		request = EnvironBuilder(
			method="POST", data={"file": (io.BytesIO(content), "photo.png", "image/png")}
		).get_request()
		with (
			patch.object(frappe.local, "request", request, create=True),
			patch("PIL.ImageOps.exif_transpose") as transpose,
		):
			result = api.attach_photo(stop_id)
		self.assertFalse(result["ok"])
		self.assertEqual(result["reason"], _("Only a photo can be added."))
		transpose.assert_not_called()
		(row,) = self.my_rows(self.card_a)
		self.assertFalse(row.photo)

	def test_worker_saves_cards_only_through_the_app(self):
		frappe.set_user(self.worker_user)
		doc = frappe.get_doc("Job Card", self.card_a)
		doc.append("time_logs", {"employee": self.worker, "from_time": now_datetime(), "completed_qty": 0})
		with self.assertRaises(frappe.PermissionError) as caught:
			doc.save()
		self.assertIn("Use the worker app for this.", str(caught.exception))
		# through the app it works, and the permission ends with the call
		self.assertTrue(self.start(self.card_a)["ok"])
		self.assertFalse(frappe.flags.cw_app)
		self.assertEqual(len(self.my_rows(self.card_a)), 1)

	def test_my_cards_lists_only_own_company_cards(self):
		frappe.db.set_value("Job Card", self.card_b, "company", "_Test Coach Other Company")
		frappe.set_user(self.worker_user)
		names = [card["job_card"] for card in api.my_cards()["cards"]]
		self.assertIn(self.card_a, names)
		self.assertNotIn(self.card_b, names)
		result = self.start(self.card_b)
		self.assertFalse(result["ok"])
		self.assertTrue(result["refused"])
		self.assertEqual(self.my_rows(self.card_b), [])

	def test_non_app_user_refused(self):
		outsider = make_user("coach.test.api.outsider@example.com", ["Accounts User"])
		frappe.set_user(outsider)
		with self.assertRaises(frappe.PermissionError):
			api.my_cards()
		with self.assertRaises(frappe.PermissionError):
			api.start(self.card_a, new_id(), **phone_times(0))
		with self.assertRaises(frappe.PermissionError):
			api.stop(self.card_a, new_id(), **phone_times(0), work_done="")
		with self.assertRaises(frappe.PermissionError):
			api.attach_photo(new_id())
