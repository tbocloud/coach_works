from unittest.mock import MagicMock, patch

import frappe
import requests
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.assistant import providers
from coach_works.tests.factory import make_user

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
		self.clear_circuits()
		self.addCleanup(self.clear_circuits)

	def clear_circuits(self):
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

	def test_key_without_prefix_not_in_error(self):
		plain = "Zq8Xk2mLp0Rt5vNb"
		settings = frappe.get_doc("Coach Works AI Settings")
		settings.providers[0].api_key = plain
		settings.save()
		echo = {"error": {"message": f"bad credentials {plain}"}}
		with patch.object(providers.requests, "post", return_value=reply(400, echo)):
			with self.assertRaises(providers.ProviderError) as ctx:
				providers.chat([{"role": "user", "content": "x"}], None)
		self.assertNotIn(plain, str(ctx.exception))
		for row in self.logs():
			self.assertNotIn(plain, row.error or "")

	def test_402_fails_over(self):
		responses = [reply(402, {"error": {"message": "Insufficient Balance"}}), reply(200, ok_body())]
		with patch.object(providers.requests, "post", side_effect=responses):
			result = providers.chat([{"role": "user", "content": "x"}], None)
		self.assertEqual(result["provider"], "backup")
		self.assertEqual(self.logs()[0].outcome, "failed")

	def test_key_whitespace_is_trimmed(self):
		settings = frappe.get_doc("Coach Works AI Settings")
		settings.providers[0].api_key = "  sk-pasted123456\n"
		settings.save()
		with patch.object(providers.requests, "post", return_value=reply(200, ok_body())) as post:
			providers.chat([{"role": "user", "content": "x"}], None)
		self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer sk-pasted123456")

	def test_connection_errors_are_labelled_server(self):
		for error in (
			requests.ConnectionError("x"),
			requests.exceptions.SSLError("x"),
		):
			with patch.object(providers.requests, "post", side_effect=[error, reply(200, ok_body())]):
				result = providers.chat([{"role": "user", "content": "x"}], None)
			self.assertEqual(result["provider"], "backup")
			self.assertEqual(self.logs()[-2].error.split(" (")[0], "the provider had an error")
			frappe.db.delete("AI Usage Log")
		with patch.object(providers.requests, "post", side_effect=requests.Timeout("x")):
			with self.assertRaises(providers.ProviderError) as ctx:
				providers.chat([{"role": "user", "content": "x"}], None)
		self.assertEqual(ctx.exception.kind, "timeout")

	def test_bad_url_is_labelled_config(self):
		for error in (
			requests.exceptions.MissingSchema("x"),
			requests.exceptions.InvalidSchema("x"),
			requests.exceptions.InvalidURL("x"),
		):
			self.clear_circuits()
			with patch.object(providers.requests, "post", side_effect=[error, reply(200, ok_body())]):
				result = providers.chat([{"role": "user", "content": "x"}], None)
			self.assertEqual(result["provider"], "backup")
			self.assertEqual(self.logs()[-2].error.split(" (")[0], "the model or base URL wasn't found")
			frappe.db.delete("AI Usage Log")

	def test_working_connection_clears_the_pause(self):
		frappe.cache.set_value(providers.CIRCUIT_KEY.format("main"), "auth", expires_in_sec=600)
		with patch.object(providers.requests, "post", return_value=reply(200, ok_body())):
			self.assertEqual(providers.test("main"), {"ok": True})
		self.assertFalse(frappe.cache.get_value(providers.CIRCUIT_KEY.format("main"), expires=True))

	def test_saving_settings_clears_the_pause(self):
		with patch.object(
			providers.requests, "post", return_value=reply(401, {"error": {"message": "bad key"}})
		):
			with self.assertRaises(providers.ProviderError):
				providers.chat([{"role": "user", "content": "x"}], None)
		self.assertTrue(frappe.cache.get_value(providers.CIRCUIT_KEY.format("main"), expires=True))
		frappe.get_doc("Coach Works AI Settings").save()
		self.assertFalse(frappe.cache.get_value(providers.CIRCUIT_KEY.format("main"), expires=True))

	def test_connection_reports_kind(self):
		with patch.object(
			providers.requests, "post", return_value=reply(401, {"error": {"message": "bad key"}})
		) as post:
			result = providers.test("main")
		self.assertEqual(result["ok"], False)
		self.assertEqual(result["kind"], "auth")
		self.assertNotIn("secret123456", str(result))
		self.assertEqual(post.call_args.kwargs["json"]["max_tokens"], providers.TEST_TOKENS)
		# a model that cannot use tools must fail the test, not the first question
		self.assertEqual(post.call_args.kwargs["json"]["tools"], providers.TEST_TOOLS)

	def test_reasoning_is_switched_off_where_tools_need_it(self):
		openai, deepseek = "https://api.openai.com/v1", "https://api.deepseek.com"
		off = {"reasoning_effort": "none"}
		for base_url, model, wanted in (
			(openai, "gpt-6-luna", off),
			(openai, "gpt-5.4-mini", off),
			(openai, "gpt-4.1-mini", {}),
			(openai, "gpt-5-mini", {}),
			(deepseek, "deepseek-flash", {"thinking": {"type": "disabled"}}),
			("https://ai.example.com/v1", "gpt-6-luna", {}),
		):
			provider = providers.Provider("X", base_url, model, "key", 0, 0)
			self.assertEqual(providers.no_reasoning(provider), wanted, model)
			with patch.object(providers.requests, "post", return_value=reply(200, ok_body())) as post:
				providers.call(provider, [{"role": "user", "content": "x"}], None)
				self.assertLessEqual(wanted.items(), post.call_args.kwargs["json"].items())

	def test_openai_gets_max_completion_tokens(self):
		openai = providers.Provider("o", "https://api.openai.com/v1", "gpt-5", SECRET)
		other = providers.Provider("d", "https://api.deepseek.com", "deepseek-chat", SECRET)
		with patch.object(providers.requests, "post", return_value=reply(200, ok_body())) as post:
			providers.call(openai, [{"role": "user", "content": "x"}], None, max_tokens=7)
			body = post.call_args.kwargs["json"]
			self.assertEqual(body["max_completion_tokens"], 7)
			self.assertNotIn("max_tokens", body)
			providers.call(other, [{"role": "user", "content": "x"}], None, max_tokens=7)
			body = post.call_args.kwargs["json"]
			self.assertEqual(body["max_tokens"], 7)
			self.assertNotIn("max_completion_tokens", body)

	def test_connection_ok_and_unknown_provider(self):
		with patch.object(providers.requests, "post", return_value=reply(200, ok_body())):
			self.assertEqual(providers.test("main"), {"ok": True})
		self.assertEqual(providers.test("nope")["kind"], "config")

	def test_connection_is_post_only(self):
		self.assertEqual(list(frappe.allowed_http_methods_for_whitelisted_func[providers.test]), ["POST"])

	def test_connection_system_manager_only(self):
		user = make_user("ai.tester@example.com", ["Coach Manager"])
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(user)
		with self.assertRaises(frappe.PermissionError):
			providers.test("main")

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
