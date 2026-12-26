"""OpenAI-compatible provider client with tool calling and failover.

Keys live only in Password fields of Coach Works AI Settings. They never reach the browser,
a log or an error: every failure text goes through `redact` first.
"""

import re
from dataclasses import dataclass, field
from time import monotonic
from urllib.parse import urlparse

import frappe
import requests
from frappe import _
from frappe.utils import cint, flt
from frappe.utils.password import get_decrypted_password

SETTINGS = "Coach Works AI Settings"
REQUEST_TIMEOUT = 60
MAX_TOKENS = 2048
# OpenAI's newer models refuse max_tokens; other OpenAI-compatible services may not know the new name
COMPLETION_TOKENS_HOSTS = {"api.openai.com"}

# OpenAI models from GPT-5.1 on: their chat completions take tools only without reasoning, and
# older models refuse the field
OPENAI_REASONING_MODELS = re.compile(r"^gpt-(5\.[1-9]|[6-9]|\d\d)")
# what "Test connection" offers the model, so that a model that cannot use tools fails the test
TEST_TOOLS = [
	{
		"type": "function",
		"function": {
			"name": "ping",
			"description": "Does nothing",
			"parameters": {"type": "object", "properties": {}},
		},
	}
]
TEST_TOKENS = 16

CIRCUIT_SECONDS = 30 * 60
CIRCUIT_KEY = "coach_works_assistant:circuit:{}"

FAILOVER_KINDS = {"billing", "auth", "config", "rate_limit", "server", "timeout"}
CIRCUIT_KINDS = {"billing", "auth", "config"}
BILLING_WORDS = ("balance", "quota", "billing", "credit", "payment", "insufficient", "suspended")
MODEL_MISSING_WORDS = ("model_not_found", "model not found", "does not exist", "unknown model")
SECRET_PATTERN = re.compile(r"\b(sk|pk|key)-[\w*\-]{4,}", re.IGNORECASE)
MAX_ERROR_CHARS = 300
BAD_URL_ERRORS = (
	requests.exceptions.MissingSchema,
	requests.exceptions.InvalidSchema,
	requests.exceptions.InvalidURL,
)


@dataclass
class Provider:
	name: str
	base_url: str
	model: str
	api_key: str = field(repr=False)
	input_price: float = 0.0
	output_price: float = 0.0


class NotConfigured(frappe.ValidationError):
	"""No provider has a key and a model."""


class ProviderError(frappe.ValidationError):
	"""A provider's failure. `kind` decides whether to fail over; `detail` has any key masked."""

	http_status_code = 503

	def __init__(self, provider: Provider, kind: str, detail: str = "", status: int | None = None):
		self.provider = provider
		self.kind = kind
		self.status = status
		self.detail = redact(detail, provider.api_key)
		super().__init__(f"{provider.name}: {self.summary}")

	@property
	def fails_over(self) -> bool:
		return self.kind in FAILOVER_KINDS

	@property
	def summary(self) -> str:
		status = f"HTTP {self.status}: " if self.status else ""
		reason = reason_text(self.kind)
		return f"{reason} ({status}{self.detail})" if self.detail else reason


def reason_text(kind: str) -> str:
	"""A plain sentence for a failure kind, in the user's language."""
	return {
		"billing": _("insufficient balance or quota"),
		"auth": _("the API key was refused"),
		"config": _("the model or base URL wasn't found"),
		"rate_limit": _("rate limited"),
		"server": _("the provider had an error"),
		"timeout": _("no answer in time"),
		"invalid": _("the request was rejected"),
	}.get(kind, kind)


def redact(text, key: str | None = None) -> str:
	"""`text` without the key, nor anything shaped like one, cut to a short length."""
	text = str(text or "")
	if key:
		text = text.replace(key, "…")
	return SECRET_PATTERN.sub(lambda m: f"{m.group(1)}-…", text)[:MAX_ERROR_CHARS]


# ---------- configuration ----------


def get_providers() -> list[Provider]:
	"""Primary, then fallback; providers without a key or a model are skipped."""
	settings = frappe.get_doc(SETTINGS)
	rows = {row.provider_name: row for row in settings.get("providers") or [] if row.provider_name}
	if not rows:
		return []
	primary = settings.primary_provider if settings.primary_provider in rows else next(iter(rows))
	order = [primary]
	if settings.fallback_provider in rows and settings.fallback_provider != primary:
		order.append(settings.fallback_provider)
	providers = []
	for name in order:
		provider = provider_from_row(rows[name])
		if provider:
			providers.append(provider)
	return providers


def provider_from_row(row) -> Provider | None:
	"""A usable Provider for a settings row, or None without a key or a model."""
	# a pasted key often carries a trailing newline or spaces
	key = "".join(
		(
			get_decrypted_password("AI Assistant Provider", row.name, "api_key", raise_exception=False) or ""
		).split()
	)
	model = (row.chat_model or "").strip()
	if not key or not model:
		return None
	return Provider(
		row.provider_name,
		(row.base_url or "").strip().rstrip("/"),
		model,
		key,
		flt(row.input_price),
		flt(row.output_price),
	)


# ---------- one request ----------


def classify(status: int, detail: str) -> str:
	"""The kind of failure behind an HTTP status and the provider's message."""
	text = (detail or "").lower()
	if status == 402 or (status in (400, 403, 429) and any(word in text for word in BILLING_WORDS)):
		return "billing"
	if status in (401, 403):
		return "auth"
	if status == 404 or (status == 400 and any(word in text for word in MODEL_MISSING_WORDS)):
		return "config"
	if status == 429:
		return "rate_limit"
	if status in (408, 504):
		return "timeout"
	if status >= 500:
		return "server"
	return "invalid"


def error_detail(body) -> str:
	error = body.get("error") if isinstance(body, dict) else None
	if isinstance(error, dict):
		message = str(error.get("message") or "")
		code = error.get("code") or error.get("type")
		return f"{message} ({code})" if message and code else message or str(code or "")
	if isinstance(error, str):
		return error
	return str(body.get("message") or "") if isinstance(body, dict) else ""


def _host(provider: Provider) -> str:
	try:
		return (urlparse(provider.base_url).hostname or "").lower()
	except ValueError:
		return ""


def token_limit_name(provider: Provider) -> str:
	"""The request field that caps the answer length for this provider."""
	return "max_completion_tokens" if _host(provider) in COMPLETION_TOKENS_HOSTS else "max_tokens"


def no_reasoning(provider: Provider) -> dict:
	"""The fields that switch reasoning off, which the tool calls of these services need.

	DeepSeek reasons by default, and then refuses the next round unless its reasoning is sent back.
	"""
	host = _host(provider)
	if host == "api.deepseek.com":
		return {"thinking": {"type": "disabled"}}
	if host == "api.openai.com" and OPENAI_REASONING_MODELS.match(provider.model):
		return {"reasoning_effort": "none"}
	return {}


def call(
	provider: Provider, messages: list[dict], tools: list[dict] | None, max_tokens: int = MAX_TOKENS
) -> dict:
	"""One /chat/completions call: {"message", "input_tokens", "output_tokens"}."""
	body = {"model": provider.model, "messages": messages, token_limit_name(provider): max_tokens}
	body.update(no_reasoning(provider))
	if tools:
		body["tools"] = tools
		body["tool_choice"] = "auto"
	try:
		response = requests.post(
			f"{provider.base_url}/chat/completions",
			json=body,
			headers={"Authorization": f"Bearer {provider.api_key}", "Content-Type": "application/json"},
			timeout=REQUEST_TIMEOUT,
		)
	except requests.Timeout:
		raise ProviderError(provider, "timeout", "Timeout") from None
	except BAD_URL_ERRORS as e:
		# the base URL in the settings is wrong: only the class name, the text holds the URL
		raise ProviderError(provider, "config", type(e).__name__) from None
	except requests.RequestException as e:
		# only the class name: the text can hold the request
		raise ProviderError(provider, "server", type(e).__name__) from None
	if not response.ok:
		try:
			detail = error_detail(response.json())
		except ValueError:
			detail = ""
		raise ProviderError(
			provider, classify(response.status_code, detail), detail or response.reason, response.status_code
		)
	try:
		data = response.json()
		message = data["choices"][0]["message"]
		if not isinstance(message, dict):
			raise TypeError
	except (ValueError, KeyError, IndexError, TypeError):
		raise ProviderError(provider, "server", "the answer had no choices or message") from None
	usage = data.get("usage") or {}
	return {
		"message": message,
		"input_tokens": cint(usage.get("prompt_tokens")),
		"output_tokens": cint(usage.get("completion_tokens")),
	}


# ---------- failover state ----------


def circuit_open(provider: Provider) -> bool:
	return bool(frappe.cache.get_value(CIRCUIT_KEY.format(provider.name), expires=True))


def record_failure(error: ProviderError) -> None:
	"""Pause a provider whose bill, key or model is wrong for 30 minutes."""
	if error.kind in CIRCUIT_KINDS:
		frappe.cache.set_value(
			CIRCUIT_KEY.format(error.provider.name), error.kind, expires_in_sec=CIRCUIT_SECONDS
		)


def clear_circuits() -> None:
	"""Un-pause every provider, so a fixed key or balance works at once."""
	frappe.cache.delete_keys(CIRCUIT_KEY.format(""))


def record_success(provider: Provider) -> None:
	frappe.cache.delete_value(CIRCUIT_KEY.format(provider.name))


# ---------- usage log ----------


def estimate_cost(provider: Provider, input_tokens: int, output_tokens: int) -> float:
	"""USD from the prices per 1M tokens in the settings (0 until entered)."""
	return round(
		input_tokens / 1_000_000 * provider.input_price + output_tokens / 1_000_000 * provider.output_price,
		6,
	)


def log_usage(
	provider: Provider,
	input_tokens: int,
	output_tokens: int,
	started: float,
	error: str | None = None,
) -> None:
	"""One AI Usage Log row per attempt. Never breaks the caller."""
	try:
		frappe.get_doc(
			{
				"doctype": "AI Usage Log",
				"user": frappe.session.user,
				"provider_name": provider.name,
				"model": provider.model,
				"input_tokens": input_tokens,
				"output_tokens": output_tokens,
				"cost": estimate_cost(provider, input_tokens, output_tokens),
				"outcome": "failed" if error else "ok",
				"error": error,
				"duration_ms": round((monotonic() - started) * 1000),
			}
		).insert(ignore_permissions=True)
	except Exception:
		frappe.log_error(title="AI assistant: usage not logged")


# ---------- the call everything uses ----------


def chat(messages: list[dict], tools: list[dict] | None = None) -> dict:
	"""The assistant message from the first provider that answers, in failover order.

	Raises NotConfigured when no provider is set up and ProviderError when every provider
	failed or is paused (or the request itself was rejected)."""
	providers = get_providers()
	if not providers:
		frappe.throw(
			_("The AI assistant isn't set up. Add a provider in Coach Works AI Settings."), NotConfigured
		)
	ready = [provider for provider in providers if not circuit_open(provider)]
	if not ready:
		raise ProviderError(providers[0], "server", "paused after an earlier failure")
	error = None
	for provider in ready:
		started = monotonic()
		try:
			result = call(provider, messages, tools)
		except ProviderError as e:
			error = e
			log_usage(provider, 0, 0, started, error=e.summary)
			record_failure(e)
			if not e.fails_over:
				raise
			continue
		log_usage(provider, result["input_tokens"], result["output_tokens"], started)
		record_success(provider)
		return {"provider": provider.name, "model": provider.model, **result}
	raise error


@frappe.whitelist(methods=["POST"])
def test(provider_name: str) -> dict:
	"""One short chat, with a tool on offer, with a saved provider: {"ok": True} or {"ok": False, "kind", "message"}."""
	frappe.only_for("System Manager")
	rows = frappe.get_doc(SETTINGS).get("providers") or []
	row = next((r for r in rows if r.provider_name == provider_name), None)
	provider = provider_from_row(row) if row else None
	if not provider:
		return {
			"ok": False,
			"kind": "config",
			"message": _("Save this provider with an API key and a model first."),
		}
	started = monotonic()
	try:
		result = call(provider, [{"role": "user", "content": "ping"}], TEST_TOOLS, max_tokens=TEST_TOKENS)
	except ProviderError as e:
		log_usage(provider, 0, 0, started, error=e.summary)
		return {"ok": False, "kind": e.kind, "message": reason_text(e.kind)}
	log_usage(provider, result["input_tokens"], result["output_tokens"], started)
	# a working provider must not stay paused for the users
	record_success(provider)
	return {"ok": True}
