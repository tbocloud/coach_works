import itertools
import json
from unittest.mock import patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite
from frappe.utils import today

from coach_works.assistant import agent, messages
from coach_works.assistant.prompt import system_prompt
from coach_works.tests.factory import make_company, setup_coach_settings


def reply(content=None, calls=None):
	message = {"role": "assistant", "content": content}
	if calls:
		message["tool_calls"] = [
			{"id": f"call_{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
			for i, (n, a) in enumerate(calls)
		]
	return {"provider": "p", "model": "m", "message": message, "input_tokens": 10, "output_tokens": 5}


LATE = json.dumps(
	{"count": 2, "jobs": [{"job": "CJ-1", "title": "Bus A"}, {"job": "CJ-2", "title": "Bus B"}]}
)


class TestAgent(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()

	def run_agent(
		self, responses, question="Which jobs are late?", history=None, context=None, tool_result=LATE
	):
		with (
			patch("coach_works.assistant.agent.providers.chat", side_effect=responses) as chat,
			patch("coach_works.assistant.agent.tools.run", return_value=tool_result) as run,
		):
			self.run_mock = run
			result = agent.answer(question, history or [], context)
		return result, chat

	def test_runs_tool_then_answers(self):
		result, chat = self.run_agent([reply(calls=[("late_jobs", {})]), reply("2 jobs are late.")])
		self.assertEqual(result["tools_used"], ["late_jobs"])
		self.assertEqual(result["content"], "2 jobs are late.")
		self.assertFalse(result["guarded"])
		self.assertEqual(result["tokens"], 30)
		self.assertEqual([link["name"] for link in result["links"]], ["CJ-1", "CJ-2"])
		self.assertEqual(result["links"][0]["label"], "Bus A")
		second = chat.call_args_list[1].args[0]
		self.assertEqual(second[-1]["role"], "tool")
		self.assertEqual(second[-1]["tool_call_id"], "call_0")
		self.assertEqual(second[-2]["tool_calls"][0]["function"]["name"], "late_jobs")

	def test_round_cap(self):
		responses = [reply(calls=[("late_jobs", {})]) for _ in range(6)] + [reply("Done.")]
		result, chat = self.run_agent(responses)
		self.assertEqual(len(result["tools_used"]), 6)
		self.assertEqual(chat.call_count, 7)
		self.assertIsNone(chat.call_args_list[-1].args[1])
		self.assertTrue(all(c.args[1] for c in chat.call_args_list[:-1]))

	def test_tool_calls_capped_per_round(self):
		calls = [("late_jobs", {}) for _ in range(6)]
		result, chat = self.run_agent([reply(calls=calls), reply("Done.")])
		self.assertEqual(self.run_mock.call_count, agent.MAX_TOOL_CALLS)
		self.assertEqual(len(result["tools_used"]), agent.MAX_TOOL_CALLS)
		tool_messages = [m for m in chat.call_args_list[1].args[0] if m["role"] == "tool"]
		self.assertEqual(len(tool_messages), 6)
		for message in tool_messages[agent.MAX_TOOL_CALLS :]:
			self.assertEqual(json.loads(message["content"])["error"], agent.TOO_MANY_CALLS)

	def test_stops_before_the_job_timeout(self):
		clock = itertools.chain([0], itertools.repeat(agent.TIME_BUDGET_SECONDS + 1))
		with patch("coach_works.assistant.agent.monotonic", side_effect=lambda: next(clock)):
			result, chat = self.run_agent([reply(calls=[("late_jobs", {})]), reply("Done.")])
		self.assertEqual(chat.call_count, 1)
		self.assertEqual(result["content"], messages.english("not_answering"))
		self.assertEqual(result["tools_used"], ["late_jobs"])

	def test_in_time_answers_normally(self):
		with patch("coach_works.assistant.agent.monotonic", return_value=0):
			result, chat = self.run_agent([reply(calls=[("late_jobs", {})]), reply("2 jobs are late.")])
		self.assertEqual(chat.call_count, 2)
		self.assertEqual(result["content"], "2 jobs are late.")

	def test_guard_retry_then_strip(self):
		responses = [
			reply(calls=[("late_jobs", {})]),
			reply("4321 jobs are late."),
			reply("4321 jobs are late."),
		]
		result, chat = self.run_agent(responses)
		self.assertTrue(result["guarded"])
		self.assertIn("—", result["content"])
		self.assertNotIn("4321", result["content"])
		self.assertTrue(result["content"].endswith(agent.GUARD_NOTE))
		self.assertIsNone(chat.call_args_list[-1].args[1])

	def test_guard_note_in_malayalam(self):
		responses = [reply("4321 ജോലികൾ വൈകി."), reply("4321 ജോലികൾ വൈകി.")]
		result, _chat = self.run_agent(responses, question="എത്ര ജോലികൾ വൈകി?")
		self.assertTrue(result["guarded"])
		self.assertTrue(result["content"].endswith(messages.TEXTS["guard_note"][1]))
		self.assertNotIn(agent.GUARD_NOTE, result["content"])

	def test_guard_retry_succeeds(self):
		responses = [
			reply(calls=[("late_jobs", {})]),
			reply("4321 jobs are late."),
			reply("2 jobs are late."),
		]
		result, chat = self.run_agent(responses)
		self.assertFalse(result["guarded"])
		self.assertEqual(result["content"], "2 jobs are late.")
		retry = chat.call_args_list[-1].args[0]
		self.assertIn("4321", retry[-1]["content"])
		self.assertEqual(retry[-2]["content"], "4321 jobs are late.")

	def test_context_and_history_numbers_are_known(self):
		result, _chat = self.run_agent(
			[reply("Job 77 was asked about before.")],
			history=[{"role": "user", "content": "tell me about 77"}],
		)
		self.assertFalse(result["guarded"])

	def test_numbers_in_earlier_answers_are_known(self):
		history = [
			{"role": "user", "content": "How many jobs are late?"},
			{"role": "assistant", "content": "4321 jobs are late."},
		]
		result, chat = self.run_agent(
			[reply("As I said, 4321 jobs are late.")], question="How many was that?", history=history
		)
		self.assertFalse(result["guarded"])
		self.assertEqual(result["content"], "As I said, 4321 jobs are late.")
		self.assertNotIn("—", result["content"])
		self.assertEqual(chat.call_count, 1)

	def test_empty_final_answer_falls_back(self):
		responses = [reply(calls=[("late_jobs", {})]) for _ in range(7)]
		result, _chat = self.run_agent(responses)
		self.assertEqual(result["content"], agent.FALLBACK_EN)
		result, _chat = self.run_agent(responses, question="വൈകിയ ജോലികൾ ഏതൊക്കെ?")
		self.assertEqual(result["content"], agent.FALLBACK_ML)

	def test_skill_links_use_job_or_coach_job_not_name(self):
		invoices = json.dumps(
			{"invoices": [{"name": "SINV-1", "coach_job": "CJ-9"}, {"name": "SINV-2", "coach_job": None}]}
		)
		result, _chat = self.run_agent(
			[reply(calls=[("balance_to_collect", {})]), reply("Done.")], tool_result=invoices
		)
		self.assertEqual([(l["doctype"], l["name"]) for l in result["links"]], [("Coach Job", "CJ-9")])

	def test_late_jobs_rows_link_by_name(self):
		late = json.dumps({"count": 1, "jobs": [{"name": "CJ-5", "title": "Bus"}]})
		result, _chat = self.run_agent([reply(calls=[("late_jobs", {})]), reply("Done.")], tool_result=late)
		self.assertEqual([l["name"] for l in result["links"]], ["CJ-5"])

	def test_get_record_links_only_the_record(self):
		record = json.dumps({"name": "CJ-1", "title": "Bus", "items": [{"name": "row1"}, {"name": "row2"}]})
		result, _chat = self.run_agent(
			[reply(calls=[("get_record", {"doctype": "Coach Job", "name": "CJ-1"})]), reply("Done.")],
			tool_result=record,
		)
		self.assertEqual([(l["doctype"], l["name"]) for l in result["links"]], [("Coach Job", "CJ-1")])

	def test_find_records_links_from_both_shapes(self):
		plain = json.dumps([{"name": "CJ-1"}, {"name": "CJ-2"}])
		noted = json.dumps({"rows": [{"name": "CJ-1"}, {"name": "CJ-2"}], "left_out": ["x — not allowed"]})
		for payload in (plain, noted):
			result, _chat = self.run_agent(
				[reply(calls=[("find_records", {"doctype": "Coach Job"})]), reply("Done.")],
				tool_result=payload,
			)
			self.assertEqual([l["name"] for l in result["links"]], ["CJ-1", "CJ-2"])

	def test_global_search_hits_become_links(self):
		hits = {
			"text": "kl07",
			"results": [
				{"doctype": "Customer Vehicle", "name": "CV-1", "title": "KL07 bus"},
				{"doctype": "Customer", "name": "Acme"},
			],
			"note": None,
		}
		result, _chat = self.run_agent(
			[reply(calls=[("global_search", {"text": "kl07"})]), reply("Done.")],
			tool_result=json.dumps(hits),
		)
		self.assertEqual(
			[(l["doctype"], l["name"]) for l in result["links"]],
			[("Customer Vehicle", "CV-1"), ("Customer", "Acme")],
		)

	def test_my_day_links_jobs_and_inspections(self):
		data = {
			"late": {"count": 1, "jobs": [{"name": "CJ-1", "title": "Late bus"}]},
			"due_7_days": {"count": 1, "jobs": [{"name": "CJ-2"}]},
			"by_stage": [{"stage": "Paint", "count": 3}],
			"qc_failed_7_days": {"count": 1, "rows": [{"name": "QI-1"}]},
		}
		result, _chat = self.run_agent(
			[reply(calls=[("my_day", {})]), reply("Done.")], tool_result=json.dumps(data)
		)
		self.assertEqual(
			[(l["doctype"], l["name"]) for l in result["links"]],
			[("Coach Job", "CJ-1"), ("Coach Job", "CJ-2"), ("Quality Inspection", "QI-1")],
		)

	def test_links_capped_and_deduplicated(self):
		rows = [{"name": f"CJ-{i}"} for i in (1, 1, 2, 3, 3, 4, 5, 6, 7)]
		result, _chat = self.run_agent(
			[reply(calls=[("find_records", {"doctype": "Coach Job"})]), reply("Done.")],
			tool_result=json.dumps(rows),
		)
		self.assertEqual([l["name"] for l in result["links"]], ["CJ-1", "CJ-2", "CJ-3", "CJ-4", "CJ-5"])

	def test_todays_date_is_known(self):
		result, _chat = self.run_agent([reply(f"Today is {today()}.")], question="What is the date?")
		self.assertFalse(result["guarded"])
		self.assertIn(today(), result["content"])

	def test_bad_arguments_do_not_run_the_tool(self):
		bad = reply()
		bad["message"]["tool_calls"] = [
			{"id": "c1", "type": "function", "function": {"name": "late_jobs", "arguments": "{oops"}}
		]
		result, chat = self.run_agent([bad, reply("Done.")])
		self.run_mock.assert_not_called()
		tool_message = chat.call_args_list[1].args[0][-1]
		self.assertIn("error", json.loads(tool_message["content"]))

	def test_malformed_tool_call_is_skipped(self):
		bad = reply()
		bad["message"]["tool_calls"] = [{"type": "function"}]
		result, chat = self.run_agent([bad, reply("Done.")])
		self.run_mock.assert_not_called()
		self.assertEqual(result["content"], "Done.")
		tool_message = chat.call_args_list[1].args[0][-1]
		self.assertTrue(tool_message["tool_call_id"])

	def test_prompt_names_the_users_companies(self):
		other = make_company("_Test Coach Company B", "_TCB")
		prompt = system_prompt("Administrator", None)
		self.assertNotIn("Unicorn", prompt)
		self.assertIn(json.dumps(other), prompt)
		self.assertIn(json.dumps("_Test Company"), prompt)
		self.assertIn("`company`", prompt)


class TestAgentBasis(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()

	def test_answer_returns_basis(self):
		responses = [reply(calls=[("find_records", {"doctype": "Coach Job"})]), reply("Done.")]
		with patch("coach_works.assistant.agent.providers.chat", side_effect=responses):
			result = agent.answer("List jobs", [], None)
		self.assertEqual(len(result["basis"]), 1)
		self.assertEqual(result["basis"][0]["doctype"], "Coach Job")

	def test_basis_reset_between_requests(self):
		responses = [reply(calls=[("find_records", {"doctype": "Coach Job"})]), reply("Done.")]
		with patch("coach_works.assistant.agent.providers.chat", side_effect=responses):
			agent.answer("List jobs", [], None)
		with patch("coach_works.assistant.agent.providers.chat", side_effect=[reply("Hello.")]):
			result = agent.answer("Hi", [], None)
		self.assertEqual(result["basis"], [])
