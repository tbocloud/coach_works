"""Whitelisted API of the assistant: ask, background run, daily limit, retention."""

import json

import frappe
from frappe import _
from frappe.query_builder.functions import Count
from frappe.utils import add_days, add_to_date, cint, get_datetime, now_datetime, today

from coach_works.assistant import agent, messages, providers
from coach_works.assistant.providers import NotConfigured, ProviderError

SETTINGS = "Coach Works AI Settings"
EVENT = "coach_works_assistant"
DEFAULT_ROLES = ("Coach Manager", "Coach Office", "Coach Supervisor", "System Manager")
# only they may open Coach Works AI Settings, so only they get the link to it
MANAGER_ROLES = ("System Manager",)
MAX_MESSAGE = 2000
HISTORY_LIMIT = 10
PENDING_SECONDS = 300
RETENTION_DAYS = 30
# the English sentences; messages.text picks Malayalam for a Malayalam question
NOT_SET_UP = messages.english("not_set_up")
NOT_ANSWERING = messages.english("not_answering")
WENT_WRONG = messages.english("went_wrong")


def _settings():
	return frappe.get_cached_doc(SETTINGS)


def _allowed(user: str) -> bool:
	if user == "Administrator":
		return True
	roles = {row.role for row in _settings().get("allowed_roles") or [] if row.role} or set(DEFAULT_ROLES)
	return bool(roles & set(frappe.get_roles(user)))


def _is_manager(user: str) -> bool:
	return user == "Administrator" or bool(set(MANAGER_ROLES) & set(frappe.get_roles(user)))


def _questions_today(user: str) -> int:
	"""Questions asked today: the user's own messages in the user's conversations."""
	message, convo = frappe.qb.DocType("AI Message"), frappe.qb.DocType("AI Conversation")
	query = (
		frappe.qb.from_(message)
		.join(convo)
		.on(message.parent == convo.name)
		.select(Count(message.name))
		.where((message.parenttype == "AI Conversation") & (message.role == "user"))
		.where((convo.owner == user) & (message.creation >= today()))
	)
	return cint(query.run()[0][0])


def _awaiting_answer(doc) -> bool:
	"""The last row is a recent question without an answer. Old ones are treated as dead jobs."""
	rows = doc.get("messages") or []
	if not rows or rows[-1].role != "user":
		return False
	asked = rows[-1].creation
	return bool(asked) and get_datetime(asked) > add_to_date(now_datetime(), seconds=-PENDING_SECONDS)


def _can_read(doctype: str, name: str) -> bool:
	try:
		return bool(frappe.has_permission(doctype, "read", doc=name))
	except Exception:
		return False


def _owned(name: str):
	if not frappe.db.exists("AI Conversation", name):
		frappe.throw(_("Conversation not found."), frappe.DoesNotExistError)
	doc = frappe.get_doc("AI Conversation", name)
	if doc.owner != frappe.session.user:
		frappe.throw(_("Not permitted."), frappe.PermissionError)
	return doc


def my_day_chip() -> str:
	"""The chip label, which is also the question it sends, in the user's desk language."""
	english, malayalam = messages.TEXTS["my_day_chip"]
	return malayalam if (frappe.local.lang or "").startswith("ml") else english


@frappe.whitelist()
def status() -> dict:
	user = frappe.session.user
	settings = _settings()
	return {
		"enabled": bool(settings.enabled),
		"allowed": _allowed(user),
		"configured": bool(providers.get_providers()),
		"is_manager": _is_manager(user),
		"my_day_chip": my_day_chip(),
	}


@frappe.whitelist(methods=["POST"])
def ask(
	message: str,
	conversation: str | None = None,
	context_doctype: str | None = None,
	context_name: str | None = None,
) -> dict:
	user = frappe.session.user
	settings = _settings()
	if not settings.enabled:
		frappe.throw(_("The assistant is not enabled."), frappe.PermissionError)
	if not _allowed(user):
		frappe.throw(_("You are not allowed to use the assistant."), frappe.PermissionError)

	message = (message or "").strip()
	if not message:
		frappe.throw(_("Please type a question."))
	message = message[:MAX_MESSAGE]

	limit = cint(settings.daily_limit)
	if limit and _questions_today(user) >= limit:
		frappe.throw(messages.text("daily_limit", message))

	if conversation:
		doc = _owned(conversation)
		if _awaiting_answer(doc):
			frappe.throw(messages.text("please_wait", message))
	else:
		doc = frappe.new_doc("AI Conversation")
		doc.title = message[:60]
	if context_doctype and context_name and _can_read(context_doctype, context_name):
		doc.context_doctype = context_doctype
		doc.context_name = context_name
	doc.last_used = now_datetime()
	# a child row takes its parent's creation unless given one: the limit and the wait need the real time
	doc.append("messages", {"role": "user", "content": message, "creation": now_datetime()})
	doc.save(ignore_permissions=True)
	question_row = doc.messages[-1].name
	# the job must see the saved message
	if not frappe.flags.in_test:
		frappe.db.commit()  # nosemgrep  # audited: the enqueued job reads this row

	job = frappe.enqueue(
		"coach_works.assistant.api.run",
		queue="short",
		timeout=180,
		now=bool(frappe.flags.in_test),
		conversation=doc.name,
		user=user,
		message_row=question_row,
	)
	return {"conversation": doc.name, "job": getattr(job, "id", None)}


def _publish(user: str, conversation: str, state: str, message: str | None = None):
	payload = {"conversation": conversation, "state": state}
	if message:
		payload["message"] = message
	frappe.publish_realtime(EVENT, payload, user=user)


def run(conversation: str, user: str, message_row: str | None = None):
	"""Background job: answer one question as `user`. Never raises."""
	previous = frappe.session.user
	question = ""
	try:
		frappe.set_user(user)  # nosemgrep  # audited: the job runs as the user who asked
		_publish(user, conversation, "thinking")
		doc = frappe.get_doc("AI Conversation", conversation)
		rows = list(doc.messages)
		index = next((i for i, r in enumerate(rows) if r.name == message_row), len(rows) - 1)
		question = rows[index].content if rows else ""
		history = [{"role": r.role, "content": r.content} for r in rows[:index]][-HISTORY_LIMIT:]
		context = (
			{"doctype": doc.context_doctype, "name": doc.context_name}
			if doc.context_doctype and doc.context_name
			else None
		)

		state, shown = "done", None
		try:
			result = agent.answer(question, history, context)
			row = {
				"role": "assistant",
				"content": result["content"],
				"links": json.dumps(result.get("links") or []),
				"basis": json.dumps(result.get("basis") or []),
				"tools_used": ",".join(result.get("tools_used") or []),
				"guarded": cint(bool(result.get("guarded"))),
				"tokens": cint(result.get("tokens")),
			}
			shown = result["content"]
		except NotConfigured:
			state, shown = "error", messages.text("not_set_up", question)
			row = {"role": "assistant", "content": shown}
		except ProviderError:
			state, shown = "error", messages.text("not_answering", question)
			row = {"role": "assistant", "content": shown}
		except Exception:
			frappe.log_error(title="AI assistant: run failed")
			state, shown = "error", messages.text("went_wrong", question)
			row = {"role": "assistant", "content": shown}

		# reload so a save made while the model was thinking is not overwritten
		doc = frappe.get_doc("AI Conversation", conversation)
		row["creation"] = now_datetime()
		doc.append("messages", row)
		doc.last_used = now_datetime()
		doc.save(ignore_permissions=True)
		if not frappe.flags.in_test:
			frappe.db.commit()  # nosemgrep  # audited: background job keeps its usage log rows
		_publish(user, conversation, state, shown)
	except Exception:
		frappe.log_error(title="AI assistant: run failed")
		try:
			_publish(user, conversation, "error", messages.text("went_wrong", question))
		except Exception:
			pass
	finally:
		if frappe.session.user != previous:
			frappe.set_user(previous)  # nosemgrep  # audited: restores the session user


@frappe.whitelist()
def conversations() -> list:
	return frappe.get_all(
		"AI Conversation",
		filters={
			"owner": frappe.session.user,
			"last_used": [">=", add_days(now_datetime(), -RETENTION_DAYS)],
		},
		fields=["name", "title", "last_used"],
		order_by="last_used desc",
		limit=20,
	)


@frappe.whitelist()
def conversation(name: str) -> dict:
	doc = _owned(name)
	messages = []
	for row in doc.messages:
		try:
			links = json.loads(row.links) if isinstance(row.links, str) else (row.links or [])
		except ValueError:
			links = []
		try:
			basis = json.loads(row.basis) if row.basis else []
		except ValueError:
			basis = []
		messages.append(
			{
				"role": row.role,
				"content": row.content,
				"links": links,
				"basis": basis,
				"tools_used": row.tools_used,
				"creation": row.creation,
			}
		)
	return {
		"name": doc.name,
		"title": doc.title,
		"context_doctype": doc.context_doctype,
		"context_name": doc.context_name,
		"pending": _awaiting_answer(doc),
		"messages": messages,
	}


def delete_old_conversations():
	cutoff = add_days(now_datetime(), -RETENTION_DAYS)
	old = frappe.get_all("AI Conversation", filters={"last_used": ["<", cutoff]}, pluck="name")
	old += frappe.get_all(
		"AI Conversation", filters={"last_used": ["is", "not set"], "creation": ["<", cutoff]}, pluck="name"
	)
	for name in old:
		frappe.delete_doc("AI Conversation", name, ignore_permissions=True, force=True)
