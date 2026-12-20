from unittest.mock import MagicMock, patch

import frappe
import requests
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.assistant import providers

SECRET = "sk-secret123456"


def reply(status=200, body=None):
	response = MagicMock()
	response.ok = status < 400
	response.status_code = status
	response.reason = "reason"
	response.json.return_value = body if body is not None else {}
	return response


def ok_body(content="hi", tool_calls=None):
	message = {"role": "assistant", "content": content}
	if tool_calls:
		message["tool_calls"] = tool_calls
	return {
		"choices": [{"message": message}],
		"usage": {"prompt_tokens": 10, "completion_tokens": 5},
	}


class TestProviders(ERPNextTestSuite):
	def setUp(self):
		frappe.db.delete("AI Usage Log")
		settings = frappe.get_doc("Coach Works AI Settings")
		settings.update({"primary_provider": "main", "fallback_provider": "backup", "providers": []})
		for name, key in (("main", SECRET), ("backup", "sk-backup987654")):
			settings.append(
				"providers",
				{
					"provider_name": name,
					"base_url": f"https://{name}.example.com/v1",
					"chat_model": f"{name}-model",
					"api_key": key,
					"input_price": 1,
					"output_price": 2,
				},
			)
		settings.save()
		frappe.cache.delete_value([providers.CIRCUIT_KEY.format(n) for n in ("main", "backup")])

	def logs(self):
		return frappe.get_all(
			"AI Usage Log", fields=["provider_name", "outcome", "error"], order_by="creation asc, name asc"
		)

	def test_returns_tool_calls(self):
		calls = [{"id": "c1", "type": "function", "function": {"name": "t", "arguments": "{}"}}]
		with patch.object(providers.requests, "post", return_value=reply(200, ok_body(None, calls))) as post:
			result = providers.chat([{"role": "user", "content": "x"}], [{"type": "function"}])
		self.assertEqual(result["message"]["tool_calls"], calls)
		self.assertEqual(result["provider"], "main")
		self.assertEqual(result["input_tokens"], 10)
		sent = post.call_args.kwargs
		self.assertEqual(sent["json"]["tool_choice"], "auto")
		self.assertEqual(sent["json"]["max_tokens"], 2048)
		self.assertEqual(sent["headers"]["Authorization"], f"Bearer {SECRET}")
		self.assertEqual(sent["timeout"], 60)

	def test_fails_over_on_auth(self):
		responses = [reply(401, {"error": {"message": "bad key"}}), reply(200, ok_body())]
		with patch.object(providers.requests, "post", side_effect=responses):
			result = providers.chat([{"role": "user", "content": "x"}], None)
		self.assertEqual(result["provider"], "backup")
		self.assertEqual([row.outcome for row in self.logs()], ["failed", "ok"])

	def test_key_not_logged(self):
		echo = {"error": {"message": f"Incorrect API key provided: {SECRET}"}}
		responses = [reply(401, echo), reply(200, ok_body())]
		with patch.object(providers.requests, "post", side_effect=responses):
			providers.chat([{"role": "user", "content": "x"}], None)
		for row in self.logs():
			self.assertNotIn("secret123456", row.error or "")

	def test_not_configured(self):
		settings = frappe.get_doc("Coach Works AI Settings")
		settings.providers = []
		settings.save()
		with self.assertRaises(providers.NotConfigured):
			providers.chat([{"role": "user", "content": "x"}], None)

	def test_timeout_fails_over(self):
		responses = [requests.Timeout("slow"), reply(200, ok_body())]
		with patch.object(providers.requests, "post", side_effect=responses):
			result = providers.chat([{"role": "user", "content": "x"}], None)
		self.assertEqual(result["provider"], "backup")

	def test_rejected_request_does_not_fail_over(self):
		with patch.object(providers.requests, "post", return_value=reply(400, {"error": {"message": "bad"}})):
			with self.assertRaises(providers.ProviderError) as ctx:
				providers.chat([{"role": "user", "content": "x"}], None)
		self.assertEqual(ctx.exception.kind, "invalid")

	def test_paused_provider_is_skipped(self):
		responses = [reply(402, {"error": {"message": "insufficient balance"}}), reply(200, ok_body())]
		with patch.object(providers.requests, "post", side_effect=responses):
			providers.chat([{"role": "user", "content": "x"}], None)
		with patch.object(providers.requests, "post", return_value=reply(200, ok_body())) as post:
			providers.chat([{"role": "user", "content": "x"}], None)
		self.assertIn("backup.example.com", post.call_args.args[0])

	def test_first_row_is_primary_when_unset(self):
		settings = frappe.get_doc("Coach Works AI Settings")
		settings.primary_provider = ""
		settings.save()
		self.assertEqual(providers.get_providers()[0].name, "main")

	def test_provider_without_key_is_skipped(self):
		keys = iter([None, "sk-backup987654"])
		with patch.object(providers, "get_decrypted_password", side_effect=lambda *a, **k: next(keys)):
			self.assertEqual([p.name for p in providers.get_providers()], ["backup"])

	def test_redact_and_cost(self):
		self.assertNotIn("abcd1234", providers.redact("bad abcd1234 here", "abcd1234"))
		provider = providers.Provider("p", "u", "m", "k", 1.0, 2.0)
		self.assertEqual(providers.estimate_cost(provider, 1_000_000, 500_000), 2.0)
