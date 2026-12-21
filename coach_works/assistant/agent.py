"""The assistant's agent loop: model, tools, number guard."""

import json

import frappe

from coach_works.assistant import guard, providers, tools
from coach_works.assistant.prompt import system_prompt

MAX_ROUNDS = 6
MAX_LINKS = 5
GUARD_NOTE = "Some numbers were removed because they were not in the data."
RETRY_TEXT = "Your answer had numbers not in the data: {numbers}. Answer again using only numbers from the tool results."
DOCTYPE_TOOLS = ("find_records", "get_record")
JOB_DOCTYPE = "Coach Job"


def _tokens(result: dict) -> int:
	return (result.get("input_tokens") or 0) + (result.get("output_tokens") or 0)


def _parse(text):
	try:
		return json.loads(text)
	except (TypeError, ValueError):
		return None


def _label(row: dict, name: str) -> str:
	return str(row.get("title") or row.get("label") or name)


def _rows(data) -> list:
	"""The dict rows in a tool result, whatever its shape."""
	if isinstance(data, list):
		return [r for r in data if isinstance(r, dict)]
	if not isinstance(data, dict):
		return []
	rows = [data]
	for value in data.values():
		if isinstance(value, list):
			rows += [r for r in value if isinstance(r, dict)]
	return rows


def _links_from(tool: str, arguments, text: str) -> list:
	data = _parse(text)
	if data is None or (isinstance(data, dict) and data.get("error")):
		return []
	links = []
	if tool in DOCTYPE_TOOLS:
		doctype = arguments.get("doctype") if isinstance(arguments, dict) else None
		if not doctype:
			return []
		for row in _rows(data):
			if row.get("name"):
				links.append(
					{"doctype": doctype, "name": str(row["name"]), "label": _label(row, row["name"])}
				)
	else:
		for row in _rows(data):
			name = row.get("job") or row.get("name")
			if name:
				links.append({"doctype": JOB_DOCTYPE, "name": str(name), "label": _label(row, name)})
	return links


def _add_links(links: list, new: list):
	for link in new:
		if len(links) >= MAX_LINKS:
			return
		if not any(l["doctype"] == link["doctype"] and l["name"] == link["name"] for l in links):
			links.append(link)


def _parse_arguments(raw):
	if isinstance(raw, dict):
		return raw
	return _parse(raw or "{}") or {}


def answer(question: str, history: list[dict], context: dict | None) -> dict:
	"""Answer a question as the session user. Provider errors propagate to the caller."""
	user = frappe.session.user
	schemas = tools.schemas(user)
	history = [m for m in (history or []) if m.get("role") in ("user", "assistant") and m.get("content")]
	messages = [{"role": "system", "content": system_prompt(user, context)}]
	messages += [{"role": m["role"], "content": m["content"]} for m in history]
	messages.append({"role": "user", "content": question})

	tools_used, links, results, tokens = [], [], [], 0

	result = providers.chat(messages, schemas)
	tokens += _tokens(result)
	rounds = 0
	while result["message"].get("tool_calls") and rounds < MAX_ROUNDS:
		message = result["message"]
		messages.append(
			{
				"role": "assistant",
				"content": message.get("content") or "",
				"tool_calls": message["tool_calls"],
			}
		)
		for call in message["tool_calls"]:
			name = call["function"]["name"]
			arguments = _parse_arguments(call["function"].get("arguments"))
			text = tools.run(name, arguments)
			tools_used.append(name)
			results.append(text)
			_add_links(links, _links_from(name, arguments, text))
			messages.append({"role": "tool", "tool_call_id": call["id"], "content": text})
		rounds += 1
		result = providers.chat(messages, schemas if rounds < MAX_ROUNDS else None)
		tokens += _tokens(result)

	content = (result["message"].get("content") or "").strip()
	known = guard.known_numbers(
		question,
		*[m["content"] for m in history if m["role"] == "user"],
		*results,
		json.dumps(context, ensure_ascii=False) if context else None,
	)
	unknown = guard.unknown_numbers(content, known)
	guarded = False
	if unknown:
		messages.append({"role": "assistant", "content": content})
		messages.append({"role": "user", "content": RETRY_TEXT.format(numbers=", ".join(unknown))})
		result = providers.chat(messages, None)
		tokens += _tokens(result)
		content = (result["message"].get("content") or "").strip()
		unknown = guard.unknown_numbers(content, known)
		if unknown:
			content = guard.strip_unknown(content, unknown) + "\n" + GUARD_NOTE
			guarded = True

	return {
		"content": content,
		"links": links,
		"tools_used": tools_used,
		"guarded": guarded,
		"tokens": tokens,
	}
