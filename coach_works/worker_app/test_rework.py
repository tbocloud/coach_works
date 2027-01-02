import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.services import test_quality
from coach_works.services.quality import start_qc
from coach_works.setup.roles import sync_permissions, sync_roles
from coach_works.tests.factory import make_worker, mark_all_ok
from coach_works.worker_app import api, qc, supervisor, supervisor_actions
from coach_works.worker_app.test_api import new_id, phone_times

ELECTRICAL_POINT = test_quality.ELECTRICAL_POINT


class TestRework(ERPNextTestSuite):
	to_quality_check = test_quality.TestQualityInspection.to_quality_check

	def setUp(self):
		sync_roles()
		test_quality.TestQualityInspection.setUp(self)
		sync_permissions()
		self.addCleanup(frappe.set_user, "Administrator")
		self.boss, _employee = make_worker("Coach QC Supervisor", ["Coach Supervisor"])
		# no workplace: they see a rework card only because they did that operation
		self.welder_user, _employee = make_worker("Coach QC Welder", ["Coach Worker"])
		self.electrician_user, _employee = make_worker("Coach QC Electrician", ["Coach Worker"])
		self.other_user, self.other = make_worker("Coach QC Bystander", ["Coach Worker"])
		self.to_quality_check()
		self.fabrication_point = self.point_of("Fabrication")

	def point_of(self, operation) -> str:
		groups = frappe.get_all(
			"Quality Inspection Parameter Group", filters={"operation": operation}, pluck="name"
		)
		used = frappe.get_all(
			"Item Quality Inspection Parameter",
			filters={"parent": test_quality.qc_templates.VEHICLE_TEMPLATE, "parameter_group": ["in", groups]},
			pluck="specification",
		)
		return used[0]

	def inspect(self, result, not_ok=(), operations=None):
		"""Submit a check as the supervisor. `operations` overrides the operation of a point."""
		frappe.set_user(self.boss)
		qi = mark_all_ok(frappe.get_doc("Quality Inspection", start_qc(self.job.name)))
		for row in qi.readings:
			if row.specification in not_ok:
				row.status = "Rejected"
				row.responsible_operation = (operations or {}).get(row.specification)
		qi.overall_result = result
		qi.submit()
		return qi

	def stage(self) -> str:
		return frappe.db.get_value("Coach Job", self.job.name, "stage")

	def rework(self) -> dict:
		"""operation -> rework card of the job."""
		rows = frappe.get_all(
			"Job Card",
			filters={"coach_job": self.job.name, "is_corrective_job_card": 1},
			fields=["name", "operation"],
		)
		return {row.operation: row.name for row in rows}

	def phone_cards(self, user) -> dict:
		frappe.set_user(user)
		return {card["job_card"]: card for card in api.my_cards()["cards"]}

	def start(self, user, card, minutes_ago=10):
		frappe.set_user(user)
		return api.start(card, new_id(), **phone_times(minutes_ago))

	def stop(self, user, card, minutes_ago=5):
		frappe.set_user(user)
		options = api._work_done_options(frappe.db.get_value("Job Card", card, "operation"))
		return api.stop(card, new_id(), **phone_times(minutes_ago), work_done=options[0] if options else "")

	def done(self, user, card, client_id=None):
		frappe.set_user(user)
		return api.finish_rework(card, client_id or new_id())

	def refused(self, answer, text):
		self.assertTrue(answer.get("refused"), answer)
		self.assertIn(text, answer["reason"])

	def test_rework_goes_to_the_people_who_did_it_and_back_to_quality_check(self):
		entries = frappe.db.count("Stock Entry", {"coach_job": self.job.name})
		order = frappe.db.get_value("Work Order", self.work_order, ["status", "produced_qty"], as_dict=True)
		qi = self.inspect("REWORK REQUIRED", [ELECTRICAL_POINT, self.fabrication_point])
		self.assertEqual(self.stage(), "In Work")
		cards = self.rework()
		self.assertEqual(set(cards), {"Electrical", "Fabrication"})
		self.assertNotIn(self.job.name, [row["job"] for row in qc.qc_jobs()["jobs"]])
		with self.assertRaises(frappe.ValidationError):
			start_qc(self.job.name)
		comments = frappe.get_all(
			"Comment", filters={"reference_name": self.job.name, "comment_type": "Comment"}, pluck="content"
		)
		self.assertTrue(any(qi.name in text and cards["Electrical"] in text for text in comments), comments)

		# each worker gets only the rework of what they did, with the points
		seen = self.phone_cards(self.electrician_user)
		self.assertEqual(list(seen), [cards["Electrical"]])
		view = seen[cards["Electrical"]]
		self.assertTrue(view["is_rework"])
		self.assertFalse(view["worked"])
		self.assertIn(f"- {ELECTRICAL_POINT}", view["to_fix"])
		self.assertNotIn(f"- {self.fabrication_point}", view["to_fix"])
		self.assertEqual(list(self.phone_cards(self.welder_user)), [cards["Fabrication"]])
		self.assertEqual(self.phone_cards(self.other_user), {})

		for user, card, after in (
			(self.electrician_user, cards["Electrical"], "In Work"),
			(self.welder_user, cards["Fabrication"], "Quality Check"),
		):
			self.assertTrue(self.start(user, card)["ok"])
			self.assertTrue(self.stop(user, card)["ok"])
			self.assertTrue(self.phone_cards(user)[card]["worked"])
			answer = self.done(user, card)
			self.assertTrue(answer["ok"], answer)
			self.assertEqual(frappe.db.get_value("Job Card", card, ["docstatus", "status"]), (1, "Completed"))
			self.assertEqual(self.phone_cards(user), {})
			self.assertEqual(self.stage(), after)

		# nothing was made or moved, and the Work Order is as it was
		self.assertEqual(frappe.db.count("Stock Entry", {"coach_job": self.job.name}), entries)
		self.assertEqual(
			frappe.db.get_value("Work Order", self.work_order, ["status", "produced_qty"], as_dict=True),
			order,
		)
		# a second round of rework, then a PASS
		self.inspect("REWORK REQUIRED", [ELECTRICAL_POINT])
		self.assertEqual(self.stage(), "In Work")
		card = next(iter(self.phone_cards(self.electrician_user)))
		self.start(self.electrician_user, card, 4)
		self.stop(self.electrician_user, card, 2)
		self.assertTrue(self.done(self.electrician_user, card)["ok"])
		self.inspect("PASS")
		self.assertEqual(self.stage(), "Ready")

	def test_rework_done_needs_finished_work(self):
		self.inspect("REWORK REQUIRED", [ELECTRICAL_POINT])
		card = self.rework()["Electrical"]
		self.refused(self.done(self.electrician_user, card), "Start this work first.")
		self.start(self.electrician_user, card)
		self.refused(self.done(self.electrician_user, card), "Stop your work first.")
		self.stop(self.electrician_user, card)

		# someone at the card's place helps and is still working
		place = frappe.db.get_value("Job Card", card, "workstation")
		frappe.db.set_value("Employee", self.other, "coach_workstation", place)
		self.start(self.other_user, card, 3)
		self.refused(self.done(self.electrician_user, card), "Coach QC Bystander is still working on this.")
		self.stop(self.other_user, card, 1)
		client_id = new_id()
		first = self.done(self.electrician_user, card, client_id)
		self.assertTrue(first["ok"], first)
		self.assertEqual(self.done(self.electrician_user, card, client_id), first)
		self.assertEqual(self.stage(), "Quality Check")

	def test_only_rework_of_own_operation_can_be_finished(self):
		self.inspect("REWORK REQUIRED", [ELECTRICAL_POINT])
		card = self.rework()["Electrical"]
		self.assertTrue(self.done(self.welder_user, card).get("refused"))
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Job Card", card, "docstatus"), 0)

		# an ordinary card stays with the supervisor
		job = test_quality.make_ordered_job(supervisor=self.supervisor)[0]
		from coach_works.worker_app.test_api import job_cards

		ordinary = job_cards(job)[0]
		place = frappe.db.get_value("Job Card", ordinary, "workstation")
		frappe.db.set_value("Employee", self.other, "coach_workstation", place)
		self.start(self.other_user, ordinary)
		self.stop(self.other_user, ordinary)
		self.refused(self.done(self.other_user, ordinary), "Only your supervisor can finish this.")

	def test_the_supervisor_sees_moves_and_finishes_rework(self):
		self.inspect("REWORK REQUIRED", [ELECTRICAL_POINT])
		card = self.rework()["Electrical"]
		frappe.set_user(self.boss)
		listed = [c for place in supervisor.supervisor_cards()["places"] for c in place["cards"]]
		self.assertEqual([c["job_card"] for c in listed if c["is_rework"]], [card])

		operation = frappe.db.get_value("Job Card", card, "operation_id")
		before = frappe.db.get_value("Work Order Operation", operation, ["workstation", "wip_warehouse"])
		answer = supervisor_actions.places(card)
		other = next(
			place["name"]
			for place in answer["places"]
			if place["name"] != answer["current"]
			and supervisor_actions.production.get_wip("_Test Company", place["name"])
		)
		moved = supervisor_actions.move(card, other, new_id())
		self.assertTrue(moved["ok"], moved)
		self.assertEqual(frappe.db.get_value("Job Card", card, "workstation"), other)
		self.assertEqual(
			frappe.db.get_value("Work Order Operation", operation, ["workstation", "wip_warehouse"]), before
		)

		self.start(self.electrician_user, card)
		frappe.set_user(self.boss)
		finished = supervisor_actions.finish(card, new_id())
		self.assertTrue(finished["ok"], finished)
		self.assertEqual(self.stage(), "Quality Check")

	def test_a_point_of_an_operation_nobody_did_goes_to_the_last_operation(self):
		other = frappe.get_doc({"doctype": "Operation", "name": "_Test Coach Not Done"})
		other.insert(ignore_if_duplicate=True)
		self.inspect("REWORK REQUIRED", [ELECTRICAL_POINT], {ELECTRICAL_POINT: other.name})
		cards = self.rework()
		self.assertEqual(list(cards), ["Paint"])
		self.assertIn(ELECTRICAL_POINT, frappe.db.get_value("Job Card", cards["Paint"], "remarks"))

	def test_fail_or_no_not_ok_point_makes_no_rework(self):
		self.inspect("FAIL", [ELECTRICAL_POINT])
		self.inspect("REWORK REQUIRED")
		self.assertEqual(self.rework(), {})
		self.assertEqual(self.stage(), "Quality Check")
