import json
from unittest.mock import patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite
from frappe.utils import add_days, add_to_date, now_datetime

from coach_works.assistant import api, messages, providers
from coach_works.tests.factory import make_user

ANSWER = {"content": "Two jobs are late.", "links": [], "tools_used": [], "guarded": False, "tokens": 15}


class TestAssistantApi(ERPNextTestSuite):
	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.delete("AI Usage Log")
		frappe.db.delete("AI Message")
		frappe.db.delete("AI Conversation")
		settings = frappe.get_doc("Coach Works AI Settings")
		settings.update({"enabled": 1, "daily_limit": 50, "providers": [], "allowed_roles": []})
		settings.save()
		self.office = make_user("ai.office@example.com", ["Coach Office"])
		self.other = make_user("ai.other@example.com", ["Coach Office"])

	def tearDown(self):
		frappe.set_user("Administrator")

	def ask_as(self, user, message="Which jobs are late?", **kwargs):
		frappe.set_user(user)
		with patch("coach_works.assistant.api.agent.answer", return_value=dict(ANSWER)):
			return api.ask(message, **kwargs)

	def messages(self, name):
		return frappe.get_doc("AI Conversation", name).messages

	def test_not_allowed_role(self):
		user = make_user("ai.nobody@example.com", ["Employee"])
		frappe.set_user(user)
		self.assertFalse(api.status()["allowed"])
		self.assertRaises(frappe.PermissionError, api.ask, "Hello")

	def test_disabled_refuses(self):
		frappe.db.set_single_value("Coach Works AI Settings", "enabled", 0)
		frappe.clear_cache(doctype="Coach Works AI Settings")
		frappe.set_user(self.office)
		self.assertRaises(frappe.PermissionError, api.ask, "Hello")

	def test_status(self):
		frappe.set_user(self.office)
		status = api.status()
		self.assertTrue(status["enabled"])
		self.assertTrue(status["allowed"])
		self.assertFalse(status["is_manager"])
		self.assertFalse(status["configured"])
		frappe.set_user(make_user("ai.mgr@example.com", ["Coach Manager"]))
		self.assertFalse(api.status()["is_manager"])
		frappe.set_user(make_user("ai.sysmgr@example.com", ["System Manager"]))
		self.assertTrue(api.status()["is_manager"])

	def test_daily_limit(self):
		frappe.db.set_single_value("Coach Works AI Settings", "daily_limit", 1)
		frappe.clear_cache(doctype="Coach Works AI Settings")
		self.ask_as(self.office)
		with self.assertRaises(frappe.ValidationError) as caught:
			self.ask_as(self.office, "A second question")
		self.assertIn("Today's question limit is reached.", str(caught.exception))
		# another user has their own count
		self.ask_as(self.other)

	def test_daily_limit_in_malayalam(self):
		frappe.db.set_single_value("Coach Works AI Settings", "daily_limit", 1)
		frappe.clear_cache(doctype="Coach Works AI Settings")
		self.ask_as(self.office)
		with self.assertRaises(frappe.ValidationError) as caught:
			self.ask_as(self.office, "വൈകിയ ജോലികൾ ഏതൊക്കെ?")
		self.assertIn(messages.TEXTS["daily_limit"][1], str(caught.exception))
		self.assertNotIn("Today's question limit", str(caught.exception))

	def test_limit_counts_questions_not_provider_calls(self):
		frappe.db.set_single_value("Coach Works AI Settings", "daily_limit", 2)
		frappe.clear_cache(doctype="Coach Works AI Settings")
		for _i in range(5):
			frappe.get_doc({"doctype": "AI Usage Log", "user": self.office, "outcome": "ok"}).insert()
		self.ask_as(self.office)

	def test_wait_for_pending_answer(self):
		convo = frappe.get_doc({"doctype": "AI Conversation", "title": "t"})
		convo.append("messages", {"role": "user", "content": "first"})
		convo.insert()
		frappe.db.set_value("AI Conversation", convo.name, "owner", self.office)
		frappe.set_user(self.office)
		with self.assertRaises(frappe.ValidationError) as caught:
			api.ask("second", conversation=convo.name)
		self.assertIn("Please wait for the answer to your last question.", str(caught.exception))

	def test_conversation_pending_flag(self):
		convo = frappe.get_doc({"doctype": "AI Conversation", "title": "t"})
		convo.append("messages", {"role": "user", "content": "first"})
		convo.insert()
		frappe.db.set_value("AI Conversation", convo.name, "owner", self.office)
		frappe.set_user(self.office)
		self.assertTrue(api.conversation(convo.name)["pending"])
		# a question older than the expiry is a dead job
		row = self.messages(convo.name)[0].name
		frappe.db.set_value("AI Message", row, "creation", add_days(now_datetime(), -1))
		self.assertFalse(api.conversation(convo.name)["pending"])
		# an answered conversation is not pending
		frappe.db.set_value("AI Message", row, "creation", now_datetime())
		doc = frappe.get_doc("AI Conversation", convo.name)
		doc.append("messages", {"role": "assistant", "content": "done"})
		doc.save(ignore_permissions=True)
		self.assertFalse(api.conversation(convo.name)["pending"])

	def back_date(self, name, **delta):
		"""Move a conversation and its rows into the past, as if made earlier."""
		when = add_to_date(now_datetime(), **delta)
		frappe.db.set_value("AI Conversation", name, "creation", when, update_modified=False)
		frappe.db.set_value("AI Message", {"parent": name, "parenttype": "AI Conversation"}, "creation", when)

	def test_follow_up_in_old_conversation_counts_today(self):
		name = self.ask_as(self.office)["conversation"]
		self.back_date(name, days=-1)
		frappe.db.set_single_value("Coach Works AI Settings", "daily_limit", 1)
		frappe.clear_cache(doctype="Coach Works AI Settings")
		self.ask_as(self.office, "A follow-up", conversation=name)
		with self.assertRaises(frappe.ValidationError) as caught:
			self.ask_as(self.office, "One more", conversation=name)
		self.assertIn("Today's question limit is reached.", str(caught.exception))

	def test_follow_up_in_older_conversation_is_pending(self):
		name = self.ask_as(self.office)["conversation"]
		self.back_date(name, minutes=-10)
		frappe.set_user(self.office)
		with patch("coach_works.assistant.api.frappe.enqueue") as enqueue:
			api.ask("A follow-up", conversation=name)
		enqueue.assert_called_once()
		self.assertTrue(api.conversation(name)["pending"])
		with self.assertRaises(frappe.ValidationError):
			api.ask("Another", conversation=name)

	def test_run_answers_the_given_row(self):
		first = self.ask_as(self.office)["conversation"]
		frappe.set_user("Administrator")
		doc = frappe.get_doc("AI Conversation", first)
		doc.append("messages", {"role": "user", "content": "newer question"})
		doc.save()
		target = doc.messages[0].name
		with patch("coach_works.assistant.api.agent.answer", return_value=dict(ANSWER)) as answer:
			api.run(first, self.office, target)
		self.assertEqual(answer.call_args.args[0], "Which jobs are late?")
		self.assertEqual(answer.call_args.args[1], [])
		self.assertEqual(self.messages(first)[-1].role, "assistant")

	def test_context_dropped_when_not_readable(self):
		frappe.set_user(self.office)
		name = api.ask(
			"Hi", context_doctype="Coach Works AI Settings", context_name="Coach Works AI Settings"
		)["conversation"]
		self.assertFalse(frappe.db.get_value("AI Conversation", name, "context_doctype"))

	def test_empty_message_throws(self):
		frappe.set_user(self.office)
		self.assertRaises(frappe.ValidationError, api.ask, "   ")

	def test_message_capped(self):
		result = self.ask_as(self.office, "x" * 3000)
		self.assertEqual(len(self.messages(result["conversation"])[0].content), 2000)

	def test_ask_stores_answer_and_history(self):
		result = self.ask_as(self.office)
		rows = self.messages(result["conversation"])
		self.assertEqual([r.role for r in rows], ["user", "assistant"])
		self.assertEqual(rows[1].content, ANSWER["content"])
		frappe.set_user(self.office)
		self.assertEqual(len(api.conversations()), 1)
		self.assertEqual(len(api.conversation(result["conversation"])["messages"]), 2)

	def test_history_is_last_ten_role_and_content(self):
		first = self.ask_as(self.office)["conversation"]
		for i in range(7):
			self.ask_as(self.office, f"question {i}", conversation=first)
		frappe.set_user(self.office)
		with patch("coach_works.assistant.api.agent.answer", return_value=dict(ANSWER)) as answer:
			api.ask("last one", conversation=first)
		question, history, _context = answer.call_args.args
		self.assertEqual(question, "last one")
		self.assertEqual(len(history), 10)
		for item in history:
			self.assertEqual(set(item), {"role", "content"})

	def test_conversation_owner_checked(self):
		name = self.ask_as(self.office)["conversation"]
		frappe.set_user(self.other)
		self.assertRaises(frappe.PermissionError, api.conversation, name)
		self.assertRaises(frappe.PermissionError, api.ask, "More", name)

	def test_run_not_configured_answers_plainly(self):
		frappe.set_user(self.office)
		name = api.ask("Which jobs are late?")["conversation"]
		self.assertEqual(self.messages(name)[-1].content, api.NOT_SET_UP)

	def test_run_not_configured_answers_in_malayalam(self):
		frappe.set_user(self.office)
		name = api.ask("വൈകിയ ജോലികൾ ഏതൊക്കെ?")["conversation"]
		self.assertEqual(self.messages(name)[-1].content, messages.TEXTS["not_set_up"][1])

	def test_run_provider_error_answers_plainly(self):
		result = self.ask_as(self.office)
		error = providers.ProviderError(
			providers.Provider("p", "https://x", "m", "k", 0, 0), "timeout", "slow"
		)
		with patch("coach_works.assistant.api.agent.answer", side_effect=error):
			api.run(result["conversation"], self.office)
		self.assertEqual(self.messages(result["conversation"])[-1].content, api.NOT_ANSWERING)

	def test_run_unexpected_error_does_not_raise(self):
		result = self.ask_as(self.office)
		with patch("coach_works.assistant.api.agent.answer", side_effect=RuntimeError("boom")):
			api.run(result["conversation"], self.office)
		self.assertEqual(self.messages(result["conversation"])[-1].content, api.WENT_WRONG)

	def test_run_stores_no_tool_results(self):
		answer = dict(
			ANSWER, tools_used=["late_jobs"], guarded=True, links=[{"doctype": "Coach Job", "name": "CJ-1"}]
		)
		frappe.set_user(self.office)
		with patch("coach_works.assistant.api.agent.answer", return_value=answer):
			name = api.ask("Late?")["conversation"]
		row = self.messages(name)[-1]
		self.assertEqual(row.tools_used, "late_jobs")
		self.assertEqual(row.guarded, 1)
		self.assertEqual(json.loads(row.links)[0]["name"], "CJ-1")
		self.assertNotIn("{", row.tools_used)

	def test_job_runs_as_user(self):
		seen = []

		def fake(question, history, context):
			seen.append(frappe.session.user)
			return dict(ANSWER)

		frappe.set_user(self.office)
		with patch("coach_works.assistant.api.agent.answer", side_effect=fake):
			api.ask("Who am I?")
		self.assertEqual(seen, [self.office])

	def test_retention(self):
		old = frappe.get_doc({"doctype": "AI Conversation", "title": "old"}).insert()
		new = frappe.get_doc({"doctype": "AI Conversation", "title": "new"}).insert()
		frappe.db.set_value("AI Conversation", old.name, "last_used", add_days(now_datetime(), -31))
		frappe.db.set_value("AI Conversation", new.name, "last_used", add_days(now_datetime(), -29))
		api.delete_old_conversations()
		self.assertFalse(frappe.db.exists("AI Conversation", old.name))
		self.assertTrue(frappe.db.exists("AI Conversation", new.name))

	def test_retention_conversation_never_used(self):
		old = frappe.get_doc({"doctype": "AI Conversation", "title": "never"}).insert()
		frappe.db.set_value("AI Conversation", old.name, "creation", add_days(now_datetime(), -31))
		api.delete_old_conversations()
		self.assertFalse(frappe.db.exists("AI Conversation", old.name))
