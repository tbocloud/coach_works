"""Generic read-only tools the assistant can call.

Every tool runs as the current session user through frappe.get_list, frappe.get_doc and
frappe.has_permission. Nothing here writes, and nothing uses ignore_permissions.
"""

import difflib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass

import frappe

from coach_works.assistant import basis as basis_mod

MAX_RESULT_CHARS = 12000
MAX_LIMIT = 100
MAX_CHILD_ROWS = 50
NUMERIC_TYPES = ("Currency", "Float", "Int", "Percent", "Long Int")
BLOCKED_DOCTYPES = {"User", "AI Assistant Provider", "Coach Works AI Settings", "AI Usage Log"}
MONEY_ROLES = {"Coach Manager", "Coach Office", "System Manager", "Accounts User", "Accounts Manager"}
MONEY_NUMBER_TYPES = ("Float", "Percent")
MONEY_NAME_RE = re.compile("rate|cost|price|margin|amount|valuation")
SKIP_TYPES = ("Section Break", "Column Break", "Tab Break", "HTML", "Button", "Image", "Fold", "Heading")


REFUSAL_SENTENCES = {
	"no_read": "You cannot see {doctype} records.",
	"no_record": "You cannot open this {doctype}.",
	"blocked": "{doctype} is not available to the assistant.",
}


class Refused(frappe.PermissionError):
	"""A read the assistant refuses, with a sentence the user can be told."""

	def __init__(self, kind: str, doctype: str):
		self.kind = kind
		self.doctype = doctype
		super().__init__(self.sentence())

	def sentence(self) -> str:
		return REFUSAL_SENTENCES[self.kind].format(doctype=self.doctype)


def start_basis():
	"""Reset the per-request basis list. Kept on frappe.local, so it cannot outlive a request."""
	frappe.local.assistant_basis = []


def _add_basis(entry: dict):
	if not hasattr(frappe.local, "assistant_basis"):
		frappe.local.assistant_basis = []
	frappe.local.assistant_basis.append(entry)


def collect_basis() -> list:
	"""The basis entries of this request, de-duplicated and capped at 3."""
	out, seen = [], set()
	for entry in getattr(frappe.local, "assistant_basis", None) or []:
		key = json.dumps([entry["doctype"], entry["filters"], entry["open"]], default=str)
		if key in seen:
			continue
		seen.add(key)
		out.append(entry)
	return out[:3]


@dataclass
class Tool:
	name: str
	description: str
	parameters: dict
	run: Callable


TOOLS: dict[str, Tool] = {}


def register(tool: Tool):
	TOOLS[tool.name] = tool


def money_hidden(user=None) -> bool:
	"""A Coach Supervisor without any role that may see money (Coach Worker does not count)."""
	user = user or frappe.session.user
	if user == "Administrator":
		return False
	roles = set(frappe.get_roles(user))
	return "Coach Supervisor" in roles and not roles & MONEY_ROLES


def is_money(df) -> bool:
	"""A Currency field, or a Float or Percent field named like a rate, cost, price or margin."""
	if not df:
		return False
	if df.fieldtype == "Currency":
		return True
	return df.fieldtype in MONEY_NUMBER_TYPES and bool(MONEY_NAME_RE.search(df.fieldname or ""))


def _readable_fields(doctype: str, parenttype: str | None = None) -> dict:
	"""fieldname -> docfield for fields the session user may read."""
	meta = frappe.get_meta(doctype)
	levels = meta.get_permlevel_access("read", parenttype=parenttype)
	hide_money = money_hidden()
	out = {}
	for df in meta.fields:
		if df.fieldtype in SKIP_TYPES or df.permlevel not in levels:
			continue
		if hide_money and is_money(df):
			continue
		out[df.fieldname] = df
	for name, ftype in (
		("name", "Data"),
		("creation", "Datetime"),
		("modified", "Datetime"),
		("owner", "Data"),
	):
		out.setdefault(name, frappe._dict(fieldname=name, fieldtype=ftype, label=name.title(), options=None))
	return out


def _check_read(doctype: str):
	if doctype in BLOCKED_DOCTYPES:
		raise Refused("blocked", doctype)
	if not frappe.has_permission(doctype, "read"):
		raise Refused("no_read", doctype)


def _describe_doctype(doctype):
	_check_read(doctype)
	fields = [
		{"fieldname": f.fieldname, "label": f.label, "type": f.fieldtype, "options": f.options}
		for f in _readable_fields(doctype).values()
	]
	return {"doctype": doctype, "label": frappe._(doctype), "fields": fields}


def _default_fields(doctype: str, readable: dict) -> list:
	meta = frappe.get_meta(doctype)
	wanted = ["name"]
	if meta.title_field:
		wanted.append(meta.title_field)
	wanted += [f.fieldname for f in meta.fields if f.in_list_view]
	seen = []
	for f in wanted:
		if f in readable and f not in seen:
			seen.append(f)
	return seen


def _field_error(field, doctype: str, readable: dict) -> ValueError:
	"""Why `field` cannot be used on `doctype`: not readable, or not a field (with close matches)."""
	if isinstance(field, str) and frappe.get_meta(doctype).has_field(field):
		return ValueError(f"You cannot filter on {field}.")
	message = f"No field {field} on {doctype}."
	if isinstance(field, str):
		close = difflib.get_close_matches(field, list(readable), n=3, cutoff=0.5)
		if close:
			message = f"{message} Did you mean {', '.join(close)}?"
	return ValueError(message)


def _check_filters(doctype: str, filters, readable: dict):
	"""Normalise filters to [doctype, field, operator, value] lists and check every field is readable."""
	if not filters:
		return None
	if isinstance(filters, str):
		filters = json.loads(filters)
	rows = []
	if isinstance(filters, dict):
		for field, cond in filters.items():
			if isinstance(cond, list | tuple):
				if len(cond) != 2:
					raise ValueError(f"Cannot filter on {field}")
				rows.append([doctype, field, cond[0], cond[1]])
			else:
				rows.append([doctype, field, "=", cond])
	elif isinstance(filters, list | tuple):
		for f in filters:
			if not isinstance(f, list | tuple) or len(f) not in (3, 4):
				raise ValueError("Cannot filter on this condition")
			rows.append([doctype, *f] if len(f) == 3 else list(f))
	else:
		raise ValueError("Cannot filter on this condition")

	meta = frappe.get_meta(doctype)
	for dt, field, _op, _value in rows:
		if dt == doctype:
			allowed = readable
		else:
			table = next((t for t in meta.get_table_fields() if t.options == dt), None)
			if not table or table.fieldname not in readable:
				raise ValueError(f"You cannot filter on {field}.")
			allowed = _readable_fields(dt, parenttype=doctype)
		if not isinstance(field, str) or field not in allowed:
			raise _field_error(field, dt, allowed)
	return rows


def _find_records(doctype, filters=None, fields=None, order_by=None, limit=20):
	_check_read(doctype)
	readable = _readable_fields(doctype)
	asked = [f for f in (fields or []) if isinstance(f, str)]
	meta = frappe.get_meta(doctype)
	left_out = [f"{f} — not allowed" for f in asked if f not in readable and meta.has_field(f)]
	fields = [f for f in asked if f in readable] or _default_fields(doctype, readable)
	try:
		limit = max(1, min(int(limit or 20), MAX_LIMIT))
	except (TypeError, ValueError):
		limit = 20
	rows_filter = _check_filters(doctype, filters, readable)
	kwargs = {
		"fields": fields,
		"filters": rows_filter,
		"limit_page_length": limit,
	}
	if order_by:
		parts = str(order_by).split()
		if (
			len(parts) in (1, 2)
			and parts[0] in readable
			and (len(parts) == 1 or parts[1].lower() in ("asc", "desc"))
		):
			kwargs["order_by"] = f"{parts[0]} {parts[1].lower() if len(parts) == 2 else 'asc'}"
		else:
			raise ValueError("order_by must be '<readable field> [asc|desc]'")
	rows = frappe.get_list(doctype, **kwargs)
	total = len(rows)
	if len(rows) == limit:
		# the list was cut: count the parents this user can see, with the same filters
		total = len(
			frappe.get_list(doctype, filters=rows_filter, pluck="name", distinct=True, limit_page_length=0)
		)
		total = max(total, len(rows))
	_add_basis(basis_mod.answer_basis(doctype, rows_filter, shown=len(rows), total=total))
	if left_out:
		return {"rows": rows, "left_out": left_out}
	return rows


def _get_record(doctype, name):
	_check_read(doctype)
	if not frappe.has_permission(doctype, "read", doc=name):
		raise Refused("no_record", doctype)
	doc = frappe.get_doc(doctype, name)
	readable = _readable_fields(doctype)
	data = doc.as_dict(no_nulls=True)
	meta = frappe.get_meta(doctype)
	table_names = {df.fieldname for df in meta.get_table_fields()}
	out = {k: v for k, v in data.items() if k in readable and k not in table_names}
	for df in meta.get_table_fields():
		rows = data.get(df.fieldname) or []
		if df.fieldname not in readable or len(rows) > MAX_CHILD_ROWS:
			continue
		child_readable = _readable_fields(df.options, parenttype=doctype)
		out[df.fieldname] = [{k: v for k, v in row.items() if k in child_readable} for row in rows]
	return out


def _count_by(doctype, group_by, filters=None, sum_field=None):
	_check_read(doctype)
	readable = _readable_fields(doctype)
	if group_by not in readable:
		raise ValueError(f"Cannot group by {group_by}")
	fields = [group_by, {"COUNT": "name", "as": "count"}]
	if sum_field:
		df = readable.get(sum_field)
		if not df or df.fieldtype not in NUMERIC_TYPES:
			raise ValueError(f"Cannot sum {sum_field}")
		fields.append({"SUM": sum_field, "as": "total"})
	rows_filter = _check_filters(doctype, filters, readable)
	rows = frappe.get_list(
		doctype,
		fields=fields,
		filters=rows_filter,
		group_by=group_by,
		limit_page_length=MAX_LIMIT,
	)
	_add_basis(
		# the groups list is complete, so there is no shown or total to report
		basis_mod.answer_basis(doctype, rows_filter, shown=None, total=None)
	)
	return sorted(rows, key=lambda r: r["count"], reverse=True)


def _count_by_checked(doctype, group_by, filters=None, sum_field=None):
	if sum_field and money_hidden():
		if is_money(frappe.get_meta(doctype).get_field(sum_field)):
			raise ValueError("Not available for your role")
	return _count_by(doctype, group_by, filters, sum_field)


_FILTERS = {
	"description": 'Filters as a dict, e.g. {"status": "Open"}, or a list of [field, operator, value].',
	"anyOf": [{"type": "object"}, {"type": "array"}],
}

register(
	Tool(
		"describe_doctype",
		"List the fields of a DocType that the current user can read.",
		{
			"type": "object",
			"properties": {"doctype": {"type": "string"}},
			"required": ["doctype"],
		},
		_describe_doctype,
	)
)
register(
	Tool(
		"find_records",
		"List records of a DocType the user can read. Limit is capped at 100.",
		{
			"type": "object",
			"properties": {
				"doctype": {"type": "string"},
				"filters": _FILTERS,
				"fields": {"type": "array", "items": {"type": "string"}},
				"order_by": {"type": "string", "description": "e.g. 'modified desc'"},
				"limit": {"type": "integer"},
			},
			"required": ["doctype"],
		},
		_find_records,
	)
)
register(
	Tool(
		"get_record",
		"Get one record the user can read, with its readable fields and child rows.",
		{
			"type": "object",
			"properties": {"doctype": {"type": "string"}, "name": {"type": "string"}},
			"required": ["doctype", "name"],
		},
		_get_record,
	)
)
register(
	Tool(
		"count_by",
		"Count records grouped by a field, optionally summing a numeric field.",
		{
			"type": "object",
			"properties": {
				"doctype": {"type": "string"},
				"group_by": {"type": "string"},
				"filters": _FILTERS,
				"sum_field": {"type": "string"},
			},
			"required": ["doctype", "group_by"],
		},
		_count_by_checked,
	)
)


# Adapted from frappe_mcp (MIT)
MAX_RESULTS = 20
SEARCH_SKIP = {"File", "DocType", "Report", "Page", "Web Page", "Comment", "Version", "Communication"}
SEARCH_FIRST = ["Customer", "Customer Vehicle", "Coach Job", "Employee", "Item", "Supplier"]
SNIPPET_CHARS = 160


def _search_readable(doctype, name) -> bool:
	if not doctype or not name or doctype in SEARCH_SKIP or doctype in BLOCKED_DOCTYPES:
		return False
	try:
		return bool(frappe.has_permission(doctype, "read", doc=name))
	except Exception:
		return False


def _hit_title(doctype, name, readable):
	"""The record's title, read as the user and only when the title field is readable."""
	try:
		field = frappe.get_meta(doctype).title_field
		if field and field != "name" and field in readable:
			rows = frappe.get_list(doctype, filters={"name": name}, fields=[field], limit=1)
			if rows and rows[0].get(field):
				return rows[0][field]
	except Exception:
		pass
	return None


def _snippet_allowed(doctype, readable) -> bool:
	"""The index text holds every in_global_search field, so show it only if the user reads them all."""
	try:
		meta = frappe.get_meta(doctype)
		if not all(df.fieldname in readable for df in meta.fields if getattr(df, "in_global_search", 0)):
			return False
		for table in meta.get_table_fields():
			child_meta = frappe.get_meta(table.options)
			child_fields = [df.fieldname for df in child_meta.fields if getattr(df, "in_global_search", 0)]
			if child_fields:
				child_readable = _readable_fields(table.options, parenttype=doctype)
				if not all(name in child_readable for name in child_fields):
					return False
		return True
	except Exception:
		return False


def _global_search(text, doctype=None, limit=MAX_RESULTS):
	from frappe.utils.global_search import search

	query = (text or "").strip()
	if len(query) < 2:
		raise ValueError("Type at least 2 characters.")
	if doctype and (doctype in SEARCH_SKIP or doctype in BLOCKED_DOCTYPES):
		raise Refused("blocked", doctype)
	if doctype:
		_check_read(doctype)
	try:
		want = max(1, min(int(limit or MAX_RESULTS), MAX_RESULTS))
	except (TypeError, ValueError):
		want = MAX_RESULTS
	hidden = money_hidden()
	hits = [
		h
		for h in search(query, start=0, limit=want * 4, doctype=doctype or "")
		if _search_readable(h.get("doctype"), h.get("name"))
	]
	rank = {dt: i for i, dt in enumerate(SEARCH_FIRST)}
	# stable: search-rank order is kept inside each group
	hits.sort(key=lambda h: rank.get(h["doctype"], len(SEARCH_FIRST)))
	readable_cache, snippet_cache, results = {}, {}, []
	for hit in hits[:want]:
		dt, name = hit["doctype"], hit["name"]
		if dt not in readable_cache:
			readable_cache[dt] = _readable_fields(dt)
			snippet_cache[dt] = not hidden and _snippet_allowed(dt, readable_cache[dt])
		row = {"doctype": dt, "name": name, "title": _hit_title(dt, name, readable_cache[dt]) or name}
		if snippet_cache[dt]:
			content = " ".join(str(hit.get("content") or "").split())
			row["snippet"] = content[:SNIPPET_CHARS] + ("…" if len(content) > SNIPPET_CHARS else "")
		results.append(row)
	return {
		"text": query,
		"results": results,
		"note": None
		if results
		else "Nothing found. Try one distinctive word. Records added in the last few minutes may not show yet.",
	}


register(
	Tool(
		"global_search",
		"Find records by a name, number or words in them, across the workshop, like the search bar. "
		"Use it when the user gives a name, number or registration without saying what it is. "
		"Only records the user may read are returned.",
		{
			"type": "object",
			"properties": {
				"text": {"type": "string", "description": "A name, number or words, at least 2 characters"},
				"doctype": {"type": "string", "description": "Only this DocType"},
				"limit": {"type": "integer"},
			},
			"required": ["text"],
		},
		_global_search,
	)
)


def _load_skills():
	try:
		import coach_works.assistant.skills  # registers skills
	except ModuleNotFoundError as e:
		if e.name != "coach_works.assistant.skills":
			raise


def schemas(user=None) -> list:
	_load_skills()
	return [
		{
			"type": "function",
			"function": {"name": t.name, "description": t.description, "parameters": t.parameters},
		}
		for t in TOOLS.values()
	]


def _dump(result) -> str:
	def dumps(value):
		return json.dumps(value, default=str, ensure_ascii=False)

	text = dumps(result)
	if len(text) <= MAX_RESULT_CHARS:
		return text
	if isinstance(result, list):
		rows = list(result)
		while rows:
			rows.pop()
			text = dumps({"rows": rows, "truncated": True})
			if len(text) <= MAX_RESULT_CHARS:
				return text
		return dumps({"rows": [], "truncated": True})
	if isinstance(result, dict) and isinstance(result.get("rows"), list) and "left_out" in result:
		rows = list(result["rows"])
		while rows:
			rows.pop()
			text = dumps({**result, "rows": rows, "truncated": True})
			if len(text) <= MAX_RESULT_CHARS:
				return text
	if isinstance(result, dict):
		kept = dict(result)
		while kept:
			biggest = max(kept, key=lambda k: len(dumps(kept[k])))
			kept.pop(biggest)
			text = dumps({**kept, "truncated": True})
			if len(text) <= MAX_RESULT_CHARS:
				return text
	return dumps({"truncated": True})


def _fit_basis(before: int, text: str):
	"""If _dump trimmed the rows, the basis must count only the rows the model actually saw."""
	entries = getattr(frappe.local, "assistant_basis", None) or []
	if len(entries) != before + 1 or entries[-1].get("shown") is None:
		return
	try:
		data = json.loads(text)
	except ValueError:
		return
	if isinstance(data, dict) and data.get("truncated") and isinstance(data.get("rows"), list):
		entries[-1]["shown"] = len(data["rows"])
		entries[-1]["total"] = max(entries[-1]["total"] or 0, entries[-1]["shown"])


def run(name: str, arguments) -> str:
	try:
		_load_skills()
		tool = TOOLS.get(name)
		if not tool:
			return json.dumps({"error": f"Unknown tool: {name}"})
		if isinstance(arguments, str):
			arguments = json.loads(arguments or "{}")
		if not isinstance(arguments, dict):
			return json.dumps({"error": "Arguments must be a JSON object"})
		before = len(getattr(frappe.local, "assistant_basis", None) or [])
		text = _dump(tool.run(**arguments))
		_fit_basis(before, text)
		return text
	except Refused as e:
		frappe.clear_messages()
		return json.dumps({"error": e.sentence()})
	except frappe.PermissionError:
		frappe.clear_messages()
		return json.dumps({"error": "Not permitted"})
	except Exception as e:
		frappe.clear_messages()
		return json.dumps({"error": str(e) or e.__class__.__name__})
