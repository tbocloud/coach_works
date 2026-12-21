import json
from unittest.mock import patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.assistant import agent
from coach_works.tests.factory import setup_coach_settings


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

	def run_agent(self, responses, question="Which jobs are late?", history=None, context=None):
		with (
			patch("coach_works.assistant.agent.providers.chat", side_effect=responses) as chat,
			patch("coach_works.assistant.agent.tools.run", return_value=LATE),
		):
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
