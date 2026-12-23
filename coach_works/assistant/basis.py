# Adapted from frappe_mcp (MIT)
"""How an answer was worked out: the DocType, the user's filters in words, when it was read,
how many rows were shown of how many, and the ERPNext list with the same filters."""

import json
from urllib.parse import urlencode

import frappe
from frappe.utils import now_datetime

OPERATORS = {
	"=": "is",
	"!=": "is not",
	">": "after",
	"<": "before",
	">=": "from",
	"<=": "up to",
	"like": "contains",
	"not like": "does not contain",
	"in": "is one of",
	"not in": "is not one of",
	"between": "between",
	"is": "is",
}
URL_OPERATORS = ("!=", ">", "<", ">=", "<=", "like", "not like", "in", "not in", "between", "is")


def _words(row) -> str:
	dt, field, op, value = row
	meta = frappe.get_meta(dt)
	if meta.get_field(field) or field in ("name", "owner", "creation", "modified"):
		label = meta.get_label(field)
	else:
		label = field
	if field == "docstatus" and op == "=" and type(value) is int and value in (0, 1, 2):
		return {0: "drafts only", 1: "submitted only", 2: "cancelled only"}[value]
	if isinstance(value, list | tuple):
		parts = [str(v) for v in value]
		value = " and ".join(parts) if op == "between" else ", ".join(parts)
	if op == "is":
		return f"{label} {'is set' if str(value).lower() == 'set' else 'is not set'}"
	return f"{label} {OPERATORS.get(op, op)} {value}"


def list_url(doctype: str, rows) -> str | None:
	"""The list view with the same filters, or None when the filters cannot be put in a URL."""
	params = {}
	for row in rows or []:
		dt, field, op, value = row
		if dt != doctype or not isinstance(field, str):
			return None
		if op == "=":
			if value is None:
				return None
			params[field] = value
		elif op in URL_OPERATORS:
			params[field] = json.dumps([op, value], default=str)
		else:
			return None
	route = "/app/" + doctype.lower().replace(" ", "-")
	return route + ("?" + urlencode(params) if params else "")


def answer_basis(doctype: str, rows, *, shown: int | None, total: int | None) -> dict:
	rows = rows or []
	return {
		"doctype": doctype,
		"filters": [_words(r) for r in rows],
		"shown": shown,
		"total": total,
		"as_of": now_datetime().strftime("%Y-%m-%d %H:%M"),
		"open": list_url(doctype, rows),
	}
