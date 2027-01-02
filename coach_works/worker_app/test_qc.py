import io
from unittest.mock import patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite
from PIL import Image
from werkzeug.test import EnvironBuilder

from coach_works.services import test_quality
from coach_works.services.production import finish_operation, issue_materials
from coach_works.services.test_production import STORE, log_time
from coach_works.setup.roles import sync_permissions, sync_roles
from coach_works.tests.factory import make_ordered_job, make_worker
from coach_works.worker_app import qc, supervisor_actions
from coach_works.worker_app.test_api import job_cards, new_id
from coach_works.worker_app.test_queue import queries_of
from coach_works.worker_app.test_supervisor_actions import NOT_YOURS

ELECTRICAL_POINT = test_quality.ELECTRICAL_POINT
ELECTRICAL_SECTION = "D. Electrical Systems"


def photo_request():
	buffer = io.BytesIO()
	Image.new("RGB", (4, 4), "red").save(buffer, "PNG")
	return EnvironBuilder(
		method="POST", data={"file": (io.BytesIO(buffer.getvalue()), "photo.png", "image/png")}
	).get_request()


class TestWorkerQc(ERPNextTestSuite):
	# the module is imported, not the class, so its tests are not collected twice
	to_quality_check = test_quality.TestQualityInspection.to_quality_check

	def setUp(self):
		sync_roles()
		test_quality.TestQualityInspection.setUp(self)
		sync_permissions()
		self.addCleanup(frappe.set_user, "Administrator")
		# the same Employee as the job's supervisor, now with a login
		self.boss_user, _boss = make_worker("Coach QC Supervisor", ["Coach Supervisor"])
		self.to_quality_check()
		frappe.set_user(self.boss_user)

	def listed(self):
		return next(row for row in qc.qc_jobs()["jobs"] if row["job"] == self.job.name)

	def open(self):
		return qc.open_qc(self.job.name)

	def points(self, opened) -> dict:
		return {point["point"]: point for section in opened["sections"] for point in section["points"]}

	def marks(self, opened, not_ok=(), blank=()) -> list:
		marks = []
		for name, point in self.points(opened).items():
			status = "" if name in blank else "NOT OK" if name in not_ok else "OK"
			marks.append({"reading": point["reading"], "status": status})
		return marks

	def inspection(self, opened):
		return frappe.get_doc("Quality Inspection", opened["inspection"])

	def status_of(self, opened, parameter):
		return next(row for row in self.inspection(opened).readings if row.specification == parameter).status

	def comments(self) -> int:
		return frappe.db.count(
			"Comment",
			{"reference_doctype": "Coach Job", "reference_name": self.job.name, "comment_type": "Comment"},
		)

	def stage(self) -> str:
		return frappe.db.get_value("Coach Job", self.job.name, "stage")

	def test_qc_jobs_lists_quality_check_jobs_without_creating_drafts(self):
		row = self.listed()
		self.assertEqual((row["inspection"], row["marked"], row["total"]), (None, None, None))
		self.assertTrue(row["vehicle"])
		self.assertEqual(frappe.db.count("Quality Inspection", {"coach_job": self.job.name}), 0)

		opened = self.open()
		row = self.listed()
		self.assertEqual((row["inspection"], row["marked"], row["total"]), (opened["inspection"], 0, 54))
		point = self.points(opened)[ELECTRICAL_POINT]
		qc.save_qc(opened["inspection"], [{"reading": point["reading"], "status": "OK"}], new_id())
		self.assertEqual(self.listed()["marked"], 1)

	def test_qc_jobs_gives_the_result_of_the_last_submitted_check(self):
		self.assertIsNone(self.listed()["last_result"])
		for result in ("FAIL", "REWORK REQUIRED"):
			opened = self.open()
			marks = self.marks(opened, not_ok=[ELECTRICAL_POINT])
			answer = qc.submit_qc(opened["inspection"], marks, result, new_id())
			self.assertTrue(answer["ok"], answer)
			# as after the rework is finished (see test_rework)
			frappe.db.set_value("Coach Job", self.job.name, "stage", "Quality Check")
			row = self.listed()
			# the next check is not started, and the last one is not lost
			self.assertEqual((row["inspection"], row["last_result"]), (None, result))

	def test_open_qc_of_a_checklist_started_on_the_desk_is_blank_too(self):
		draft = test_quality.start_qc(self.job.name)
		opened = self.open()
		self.assertEqual(opened["inspection"], draft)
		self.assertEqual({point["status"] for point in self.points(opened).values()}, {""})

	def test_open_qc_groups_points_by_section(self):
		opened = self.open()
		self.assertEqual(set(opened), {"inspection", "job", "vehicle", "sections"})
		sections = [section["section"] for section in opened["sections"]]
		self.assertEqual(sections, sorted(sections))
		self.assertEqual(len(sections), len(set(sections)))
		self.assertIn(ELECTRICAL_SECTION, sections)
		electrical = opened["sections"][sections.index(ELECTRICAL_SECTION)]
		self.assertIn(ELECTRICAL_POINT, [point["point"] for point in electrical["points"]])
		points = self.points(opened)
		self.assertEqual(len(points), 54)
		for point in points.values():
			self.assertEqual(set(point), {"reading", "point", "status", "photo"})
			self.assertEqual((point["status"], point["photo"]), ("", None))
		# opened again: the same draft, with its marks
		qc.save_qc(opened["inspection"], self.marks(opened), new_id())
		again = self.open()
		self.assertEqual(again["inspection"], opened["inspection"])
		self.assertEqual({point["status"] for point in self.points(again).values()}, {"OK"})

	def test_save_qc_sets_statuses_and_clears_photo_on_ok(self):
		opened = self.open()
		reading = self.points(opened)[ELECTRICAL_POINT]["reading"]
		saved = qc.save_qc(opened["inspection"], [{"reading": reading, "status": "NOT OK"}], new_id())
		self.assertEqual(saved, {"ok": True, "saved": 1})
		self.assertEqual(self.status_of(opened, ELECTRICAL_POINT), "Rejected")
		with patch.object(frappe.local, "request", photo_request(), create=True):
			photo = qc.attach_qc_photo(opened["inspection"], reading)["photo"]
		# a blank mark changes nothing
		qc.save_qc(opened["inspection"], [{"reading": reading, "status": ""}], new_id())
		self.assertEqual(self.points(self.open())[ELECTRICAL_POINT]["photo"], photo)
		qc.save_qc(opened["inspection"], [{"reading": reading, "status": "OK"}], new_id())
		point = self.points(self.open())[ELECTRICAL_POINT]
		self.assertEqual((point["status"], point["photo"]), ("OK", None))

		unknown = qc.save_qc(opened["inspection"], [{"reading": "nope", "status": "OK"}], new_id())
		self.assertTrue(unknown["refused"])
		self.assertEqual(unknown["reason"], "This point is not on this checklist. Open the checklist again.")

	def test_save_qc_clears_a_result_picked_on_the_desk(self):
		opened = self.open()
		# PASS picked and saved on the desk, not submitted
		frappe.db.set_value("Quality Inspection", opened["inspection"], "overall_result", "PASS")
		reading = self.points(opened)[ELECTRICAL_POINT]["reading"]
		saved = qc.save_qc(opened["inspection"], [{"reading": reading, "status": "NOT OK"}], new_id())
		self.assertEqual(saved, {"ok": True, "saved": 1})
		self.assertFalse(self.inspection(opened).overall_result)
		self.assertEqual(self.status_of(opened, ELECTRICAL_POINT), "Rejected")

	def test_submit_pass_with_not_ok_is_refused_marks_kept(self):
		opened = self.open()
		marks = self.marks(opened, not_ok=[ELECTRICAL_POINT])
		result = qc.submit_qc(opened["inspection"], marks, "PASS", new_id())
		self.assertFalse(result["ok"])
		self.assertIn("is NOT OK, so the result cannot be PASS.", result["reason"])
		qi = self.inspection(opened)
		self.assertEqual(qi.docstatus, 0)
		self.assertFalse(qi.overall_result)
		self.assertFalse(qi.qc_approved_by)
		self.assertEqual(self.status_of(opened, ELECTRICAL_POINT), "Rejected")
		self.assertEqual(self.listed()["marked"], 54)
		self.assertEqual(self.stage(), "Quality Check")

	def test_submit_fail_tags_people_and_sets_approver(self):
		opened = self.open()
		marks = self.marks(opened, not_ok=[ELECTRICAL_POINT])
		result = qc.submit_qc(opened["inspection"], marks, "FAIL", new_id())
		self.assertEqual(result, {"ok": True, "status": "Rejected", "result": "FAIL"})
		qi = self.inspection(opened)
		self.assertEqual((qi.docstatus, qi.qc_approved_by), (1, self.supervisor))
		row = next(row for row in qi.readings if row.specification == ELECTRICAL_POINT)
		self.assertIn("Coach QC Electrician", row.responsible_employees)
		self.assertEqual(self.stage(), "Quality Check")
		# a submitted inspection takes no more marks
		refused = qc.save_qc(opened["inspection"], marks, new_id())
		self.assertEqual(refused["reason"], "This Quality Check is already submitted.")

	def test_after_a_fail_the_job_waits_for_a_new_blank_checklist(self):
		opened = self.open()
		marks = self.marks(opened, not_ok=[ELECTRICAL_POINT])
		self.assertTrue(qc.submit_qc(opened["inspection"], marks, "FAIL", new_id())["ok"])
		row = self.listed()
		self.assertEqual((row["inspection"], row["marked"], row["total"]), (None, None, None))

		again = self.open()
		self.assertNotEqual(again["inspection"], opened["inspection"])
		self.assertEqual(self.inspection(again).docstatus, 0)
		points = self.points(again)
		self.assertEqual(len(points), 54)
		self.assertEqual({(point["status"], point["photo"]) for point in points.values()}, {("", None)})

	def test_finish_of_the_last_operation_lists_the_job(self):
		frappe.set_user("Administrator")
		job, _estimate, _so = make_ordered_job(supervisor=self.supervisor)
		cards = job_cards(job)
		for position, card in enumerate(cards):
			if position:  # Start Work issued the first operation's materials
				issue_materials(card, STORE)
			log_time(card, 14 + position)
			if card != cards[-1]:
				finish_operation(card)

		frappe.set_user(self.boss_user)
		self.assertNotIn(job.name, [row["job"] for row in qc.qc_jobs()["jobs"]])
		finished = supervisor_actions.finish(cards[-1], new_id())
		self.assertTrue(finished["ok"], finished)
		self.assertIn(job.name, [row["job"] for row in qc.qc_jobs()["jobs"]])

	def test_submit_refused_when_the_job_left_quality_check_marks_kept(self):
		opened = self.open()
		# the office started additional work after the checklist was opened
		frappe.db.set_value("Coach Job", self.job.name, "stage", "In Work")
		for result in ("PASS", "FAIL"):
			refused = qc.submit_qc(opened["inspection"], self.marks(opened), result, new_id())
			self.assertTrue(refused.get("refused"), refused)
			self.assertIn("Quality Check can be submitted when all the work is finished.", refused["reason"])
			self.assertIn("In Work", refused["reason"])
		self.assertEqual(self.inspection(opened).docstatus, 0)
		self.assertEqual(self.status_of(opened, ELECTRICAL_POINT), "Accepted")
		self.assertEqual(self.stage(), "In Work")

	def test_resend_of_a_done_pass_gets_its_result_after_the_job_moved(self):
		opened = self.open()
		client_id = new_id()
		first = qc.submit_qc(opened["inspection"], self.marks(opened), "PASS", client_id)
		self.assertTrue(first["ok"], first)
		self.assertEqual(self.stage(), "Ready")
		self.assertEqual(qc.submit_qc(opened["inspection"], self.marks(opened), "PASS", client_id), first)

	def test_submit_pass_moves_job_to_ready(self):
		opened = self.open()
		result = qc.submit_qc(opened["inspection"], self.marks(opened), "PASS", new_id())
		self.assertEqual(result, {"ok": True, "status": "Accepted", "result": "PASS"})
		self.assertEqual(self.stage(), "Ready")

	def test_submit_refuses_blank_points(self):
		opened = self.open()
		marks = self.marks(opened, blank=[ELECTRICAL_POINT])
		result = qc.submit_qc(opened["inspection"], marks, "PASS", new_id())
		self.assertFalse(result["ok"])
		self.assertEqual(result["reason"], "Mark every point first.")
		self.assertEqual(self.inspection(opened).docstatus, 0)
		self.assertEqual(self.listed()["marked"], 53)

	def test_attach_qc_photo_on_not_ok_only(self):
		opened = self.open()
		reading = self.points(opened)[ELECTRICAL_POINT]["reading"]
		with patch.object(frappe.local, "request", photo_request(), create=True):
			with self.assertRaises(frappe.ValidationError):
				qc.attach_qc_photo(opened["inspection"], reading)
			qc.save_qc(opened["inspection"], [{"reading": reading, "status": "NOT OK"}], new_id())
		with patch.object(frappe.local, "request", photo_request(), create=True):
			photo = qc.attach_qc_photo(opened["inspection"], reading)["photo"]
		self.assertTrue(photo.startswith("/private/files/"))
		self.assertEqual(self.points(self.open())[ELECTRICAL_POINT]["photo"], photo)
		files = frappe.get_all(
			"File",
			filters={"attached_to_doctype": "Quality Inspection", "attached_to_name": opened["inspection"]},
			fields=["is_private", "file_url"],
		)
		self.assertEqual([(f.is_private, f.file_url) for f in files], [(1, photo)])

	def test_qc_refuses_other_supervisors_job(self):
		opened = self.open()
		reading = self.points(opened)[ELECTRICAL_POINT]["reading"]
		marks = self.marks(opened)
		frappe.set_user("Administrator")
		other_user, _other = make_worker("Coach Test Qc Other Boss", ["Coach Supervisor"])
		frappe.set_user(other_user)
		self.assertNotIn(self.job.name, [row["job"] for row in qc.qc_jobs()["jobs"]])
		for call in (
			lambda: qc.open_qc(self.job.name),
			lambda: qc.save_qc(opened["inspection"], marks, new_id()),
			lambda: qc.submit_qc(opened["inspection"], marks, "PASS", new_id()),
			lambda: qc.attach_qc_photo(opened["inspection"], reading),
		):
			with self.assertRaises(frappe.PermissionError) as caught:
				call()
			self.assertIn(NOT_YOURS, str(caught.exception))
		self.assertEqual(self.inspection(opened).docstatus, 0)
		self.assertEqual(self.status_of(opened, ELECTRICAL_POINT) or "", "")

	def test_qc_resend_submit_once(self):
		opened = self.open()
		marks = self.marks(opened, not_ok=[ELECTRICAL_POINT])
		client_id = new_id()
		first = qc.submit_qc(opened["inspection"], marks, "FAIL", client_id)
		self.assertTrue(first["ok"], first)

		def counts():
			return (
				frappe.db.count("Quality Inspection", {"coach_job": self.job.name}),
				frappe.db.count("Worker App Action", {"user": self.boss_user}),
				self.comments(),
				str(self.inspection(opened).modified),
			)

		before = counts()
		self.assertEqual(qc.submit_qc(opened["inspection"], marks, "FAIL", client_id), first)
		self.assertEqual(counts(), before)

	def test_save_qc_without_marks_clears_the_desk_result_for_a_photo(self):
		opened = self.open()
		reading = self.points(opened)[ELECTRICAL_POINT]["reading"]
		qc.save_qc(opened["inspection"], [{"reading": reading, "status": "NOT OK"}], new_id())
		frappe.db.set_value("Quality Inspection", opened["inspection"], "overall_result", "PASS")
		self.assertEqual(qc.save_qc(opened["inspection"], [], new_id()), {"ok": True, "saved": 0})
		self.assertFalse(self.inspection(opened).overall_result)
		self.assertEqual(self.status_of(opened, ELECTRICAL_POINT), "Rejected")
		with patch.object(frappe.local, "request", photo_request(), create=True):
			self.assertTrue(qc.attach_qc_photo(opened["inspection"], reading)["photo"])

	def test_writes_lock_their_row_before_any_other_read(self):
		opened = self.open()
		calls = {
			"tabCoach Job": lambda: qc.open_qc(self.job.name),
			"tabQuality Inspection": lambda: qc.save_qc(opened["inspection"], [], new_id()),
		}
		for table, call in calls.items():
			first = queries_of(call)[0]
			self.assertIn(table, first)
			self.assertIn("FOR UPDATE", first.upper())
		first = queries_of(lambda: qc.submit_qc(opened["inspection"], self.marks(opened), "PASS", new_id()))[
			0
		]
		self.assertIn("tabQuality Inspection", first)
		self.assertIn("FOR UPDATE", first.upper())

	def test_attach_qc_photo_locks_the_inspection_before_any_other_read(self):
		opened = self.open()
		reading = self.points(opened)[ELECTRICAL_POINT]["reading"]
		qc.save_qc(opened["inspection"], [{"reading": reading, "status": "NOT OK"}], new_id())
		with patch.object(frappe.local, "request", photo_request(), create=True):
			first = queries_of(lambda: qc.attach_qc_photo(opened["inspection"], reading))[0]
		self.assertIn("tabQuality Inspection", first)
		self.assertIn("FOR UPDATE", first.upper())

	def test_open_qc_finds_the_draft_with_a_locking_read(self):
		self.open()
		drafts = [
			query
			for query in queries_of(self.open)
			if "tabQuality Inspection`" in query and "coach_job" in query and "FOR UPDATE" in query.upper()
		]
		self.assertEqual(len(drafts), 1)

	def test_open_qc_uses_the_draft_made_while_it_waited(self):
		opened = {}

		def wait(doctype, name):
			# the request ahead of this one makes the draft and ends
			with patch.object(qc, "lock_row"):
				opened["first"] = self.open()

		with patch.object(qc, "lock_row", side_effect=wait):
			second = self.open()
		self.assertEqual(second["inspection"], opened["first"]["inspection"])
		self.assertEqual(frappe.db.count("Quality Inspection", {"coach_job": self.job.name}), 1)

	def test_open_qc_refuses_a_draft_of_a_job_no_longer_at_quality_check(self):
		self.open()
		frappe.db.set_value("Coach Job", self.job.name, "stage", "Ready")
		with self.assertRaises(frappe.ValidationError):
			self.open()

	def test_resend_that_waited_for_the_first_send_gets_its_result(self):
		opened = self.open()
		marks = self.marks(opened, not_ok=[ELECTRICAL_POINT])
		sends = {
			"save": lambda client_id: qc.save_qc(opened["inspection"], marks, client_id),
			"submit": lambda client_id: qc.submit_qc(opened["inspection"], marks, "FAIL", client_id),
		}
		for name, send in sends.items():
			client_id = new_id()
			first = {}

			def wait(doctype, docname, send=send, client_id=client_id, first=first):
				# the first send, still running when the resend came, ends now
				with patch.object(qc, "lock_row"):
					first.update(send(client_id))

			with patch.object(qc, "lock_row", side_effect=wait):
				again = send(client_id)
			self.assertTrue(first["ok"], name)
			self.assertEqual(again, first, name)
		self.assertEqual(self.inspection(opened).docstatus, 1)
