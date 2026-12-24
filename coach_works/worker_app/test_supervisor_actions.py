from unittest.mock import patch

import frappe
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.services.test_production import STORE, card_item_transferred, log_time, stock_qty
from coach_works.setup.roles import sync_permissions, sync_roles
from coach_works.tests.factory import (
	COMPANY,
	make_ordered_job,
	make_stock_item,
	make_warehouse,
	make_worker,
	make_workstation,
	setup_coach_settings,
)
from coach_works.worker_app import api, supervisor
from coach_works.worker_app import supervisor_actions as actions
from coach_works.worker_app.test_api import all_keys, job_cards, new_id
from coach_works.worker_app.test_queue import queries_of

ELECTRICAL = "_Test Coach Electrical Material"
FABRICATION = "_Test Coach Fabrication Material"
MONEY_WORDS = ("rate", "amount", "valuation", "cost")
NOT_YOURS = "This job is not yours."


class TestSupervisorActions(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		sync_roles()
		sync_permissions()
		self.addCleanup(frappe.set_user, "Administrator")
		self.boss_user, self.boss = make_worker("Coach Test Act Boss", ["Coach Supervisor"])
		self.job, _estimate, _so = make_ordered_job()
		frappe.db.set_value("Coach Job", self.job.name, "supervisor", self.boss)
		# Fabrication (issued by Start Work), Electrical and Paint (not yet issued)
		self.card_a, self.card_b, self.card_c = job_cards(self.job)
		# another job with no supervisor: not this supervisor's card
		other_job, _estimate, _so = make_ordered_job()
		self.other_card = job_cards(other_job)[0]
		frappe.set_user(self.boss_user)

	def entries(self, card: str) -> int:
		return frappe.db.count("Stock Entry", {"job_card": card, "docstatus": 1})

	def move_stock_away(self, item: str) -> str:
		"""Empty the store of `item`, so an issue is short."""
		frappe.set_user("Administrator")
		away = make_warehouse("_Test Coach Away Store")
		make_stock_entry(
			item_code=item,
			qty=stock_qty(item, STORE),
			source=STORE,
			target=away,
			company=COMPANY,
			purpose="Material Transfer",
		)
		frappe.set_user(self.boss_user)
		return away

	def test_card_materials_lists_issue_and_return(self):
		issue = actions.card_materials(self.card_b)
		self.assertEqual(
			issue["issue"],
			[{"item_code": ELECTRICAL, "item_name": ELECTRICAL, "qty": 2, "uom": "Nos"}],
		)
		self.assertEqual(issue["return"], [])
		# Start Work issued Fabrication already
		issued = actions.card_materials(self.card_a)
		self.assertEqual(issued["issue"], [])
		self.assertEqual(
			issued["return"],
			[{"item_code": FABRICATION, "item_name": FABRICATION, "qty": 2, "uom": "Nos"}],
		)

	def test_card_materials_has_no_money_keys(self):
		for card in (self.card_a, self.card_b):
			keys = all_keys(actions.card_materials(card))
			self.assertTrue(keys)
			for key in keys:
				for word in MONEY_WORDS:
					self.assertNotIn(word, key.lower())

	def test_issue_resend_posts_once(self):
		client_id = new_id()
		rows = [{"item_code": ELECTRICAL, "qty": 2}]
		first = actions.issue(self.card_b, rows, client_id)
		self.assertTrue(first["ok"])
		again = actions.issue(self.card_b, rows, client_id)
		self.assertEqual(again["entry"], first["entry"])
		self.assertEqual(self.entries(self.card_b), 1)
		self.assertEqual(card_item_transferred(self.card_b, ELECTRICAL), 2)

	def test_refused_issue_does_not_block_new_tap(self):
		self.move_stock_away(ELECTRICAL)
		rows = [{"item_code": ELECTRICAL, "qty": 2}]
		refused = actions.issue(self.card_b, rows, new_id())
		self.assertFalse(refused["ok"])
		self.assertTrue(refused["refused"])
		self.assertEqual(self.entries(self.card_b), 0)
		frappe.set_user("Administrator")
		make_stock_item(ELECTRICAL, qty=10)
		frappe.set_user(self.boss_user)
		done = actions.issue(self.card_b, rows, new_id())
		self.assertTrue(done["ok"])
		self.assertEqual(self.entries(self.card_b), 1)

	def test_return_items_moves_back(self):
		wip = frappe.db.get_value("Job Card", self.card_a, "wip_warehouse")
		store_before = stock_qty(FABRICATION, STORE)
		wip_before = stock_qty(FABRICATION, wip)
		result = actions.return_items(self.card_a, [{"item_code": FABRICATION, "qty": 1}], new_id())
		self.assertTrue(result["ok"])
		entry = frappe.get_doc("Stock Entry", result["entry"])
		self.assertEqual((entry.docstatus, entry.job_card), (1, self.card_a))
		self.assertEqual(stock_qty(FABRICATION, STORE), store_before + 1)
		self.assertEqual(stock_qty(FABRICATION, wip), wip_before - 1)
		self.assertEqual(actions.card_materials(self.card_a)["return"][0]["qty"], 1)

	def test_places_lists_workstations(self):
		result = actions.places(self.card_b)
		self.assertEqual(result["current"], frappe.db.get_value("Job Card", self.card_b, "workstation"))
		names = [row["name"] for row in result["places"]]
		self.assertIn("_Test Coach WS-A", names)
		self.assertEqual(set(result["places"][0]), {"name", "workstation_name"})

	def test_move_sets_workstation_and_wip(self):
		result = actions.move(self.card_b, "_Test Coach WS-A", new_id())
		self.assertEqual(result, {"ok": True, "workstation": "_Test Coach WS-A"})
		card = frappe.db.get_value("Job Card", self.card_b, ["workstation", "wip_warehouse"], as_dict=True)
		self.assertEqual(
			(card.workstation, card.wip_warehouse), ("_Test Coach WS-A", "Work In Progress - _TC")
		)

	def test_move_without_work_store_refused(self):
		frappe.set_user("Administrator")
		make_workstation("_Test Coach No Store", None)
		frappe.set_user(self.boss_user)
		before = frappe.db.get_value("Job Card", self.card_b, "workstation")
		result = actions.move(self.card_b, "_Test Coach No Store", new_id())
		self.assertFalse(result["ok"])
		self.assertEqual(result["reason"], "This place has no work store. Ask the office.")
		self.assertEqual(frappe.db.get_value("Job Card", self.card_b, "workstation"), before)

	def test_finish_submits_card(self):
		frappe.set_user("Administrator")
		log_time(self.card_a, 8)
		frappe.set_user(self.boss_user)
		client_id = new_id()
		result = actions.finish(self.card_a, client_id)
		self.assertTrue(result["ok"])
		self.assertEqual(frappe.db.get_value("Job Card", self.card_a, "docstatus"), 1)
		self.assertEqual(frappe.get_doc("Stock Entry", result["entry"]).purpose, "Manufacture")
		# a resend does not finish twice
		self.assertEqual(actions.finish(self.card_a, client_id)["entry"], result["entry"])
		# a new tap on the finished card is out of scope
		with self.assertRaises(frappe.PermissionError):
			actions.finish(self.card_a, new_id())

	def test_actions_lock_the_card_before_any_other_read(self):
		actions.places(self.card_b)
		first = queries_of(lambda: actions.issue(self.card_b, [], new_id()))[0]
		self.assertIn("tabJob Card", first)
		self.assertIn("FOR UPDATE", first.upper())

	def test_resend_that_waited_for_the_first_finish_gets_its_result(self):
		frappe.set_user("Administrator")
		log_time(self.card_a, 8)
		frappe.set_user(self.boss_user)
		client_id = new_id()
		first = {}

		def wait(doctype, name):
			# the first send, still running when the resend came, ends now
			with patch.object(actions, "lock_row"):
				first.update(actions.finish(self.card_a, client_id))

		with patch.object(actions, "lock_row", side_effect=wait):
			again = actions.finish(self.card_a, client_id)
		self.assertTrue(first["ok"], first)
		self.assertEqual(again, first)

	def test_actions_refuse_other_supervisors_card(self):
		card = self.other_card
		calls = [
			lambda: actions.card_materials(card),
			lambda: actions.issue(card, [], new_id()),
			lambda: actions.return_items(card, [], new_id()),
			lambda: actions.places(card),
			lambda: actions.move(card, "_Test Coach WS-A", new_id()),
			lambda: actions.finish(card, new_id()),
		]
		for call in calls:
			with self.assertRaises(frappe.PermissionError) as caught:
				call()
			self.assertIn(NOT_YOURS, str(caught.exception))
		self.assertEqual(self.entries(card), 1)  # only Start Work's own issue

	def test_manager_may_act_on_any_card_of_the_company(self):
		frappe.set_user("Administrator")
		manager_user, _manager = make_worker("Coach Test Act Manager", ["Coach Manager"])
		frappe.set_user(manager_user)
		self.assertTrue(actions.card_materials(self.other_card)["issue"] == [])
		self.assertTrue(actions.card_materials(self.card_b)["issue"])

	def test_worker_cannot_call(self):
		frappe.set_user("Administrator")
		worker_user, _worker = make_worker("Coach Test Act Worker", ["Coach Worker"])
		frappe.set_user(worker_user)
		for call in (
			lambda: actions.card_materials(self.card_b),
			lambda: actions.issue(self.card_b, [], new_id()),
			lambda: actions.return_items(self.card_b, [], new_id()),
			lambda: actions.places(self.card_b),
			lambda: actions.move(self.card_b, "_Test Coach WS-A", new_id()),
			lambda: actions.finish(self.card_b, new_id()),
		):
			with self.assertRaises(frappe.PermissionError) as caught:
				call()
			self.assertIn("Only a supervisor can do this.", str(caught.exception))

	def test_card_view_has_material_flags(self):
		result = supervisor.supervisor_cards()
		cards = {card["job_card"]: card for place in result["places"] for card in place["cards"]}
		self.assertEqual(cards[self.card_a]["materials_issued"], True)
		self.assertEqual(cards[self.card_b]["materials_issued"], False)
		for card in cards.values():
			self.assertIn(card["is_subcontracted"], (0, 1))
			self.assertIn(card["skip_material_transfer"], (0, 1))
		worker_view = api.card_view(
			frappe.db.get_value("Job Card", self.card_b, api.CARD_FIELDS, as_dict=True), []
		)
		self.assertIn("materials_issued", worker_view)
