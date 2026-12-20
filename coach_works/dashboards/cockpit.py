"""Workspace cockpits: the dashboards from the TBO customer app (tbo_group), same design.

Each block lives in ``dashboards/blocks/<slug>.json`` exactly as built there (only the
block names differ). ``sync_blocks`` (after_migrate) writes them to Custom HTML Block
records, patching the shared engine so it:

* loads data through ``get_list`` below, filtered to the selected company,
* shows amounts in that company's currency instead of a fixed "SAR",
* has a company selector in the header (remembered per browser).

The blocks are shown on top of their workspaces at runtime (boot content and
``get_desktop_page``), so the standard workspaces themselves are never edited. The
Coach Works block is shown on the Coach Works dashboard page instead (it has no workspace).
"""

import json
import os

import frappe
from frappe.desk.desktop import get_desktop_page as _get_desktop_page

BLOCKS_DIR = os.path.join(os.path.dirname(__file__), "blocks")

# workspace -> Custom HTML Block shown on top of it
WORKSPACE_BLOCKS = {
	"Home": "Executive Cockpit",
	"Accounting": "Finance Cockpit",
	"Financial Reports": "Finance Cockpit",
	"Invoicing": "Finance Cockpit",
	"Payments": "Cash Cockpit",
	"Assets": "Assets Cockpit",
	"Buying": "Buying Cockpit",
	"Selling": "Sales Cockpit",
	"CRM": "CRM Cockpit",
	"Stock": "Stock Cockpit",
	"Manufacturing": "Manufacturing Cockpit",
	"Quality": "Quality Cockpit",
	"Projects": "Projects Cockpit",
	"Support": "Support Cockpit",
	"GST India": "GST Cockpit",
	# HRMS
	"Expenses": "Expense Cockpit",
	"Leaves": "Leave Cockpit",
	"Payroll": "Payroll Cockpit",
	"Tax & Benefits": "Payroll Cockpit",
	"Performance": "Performance Cockpit",
	"Recruitment": "Recruitment Cockpit",
	"Shift & Attendance": "Attendance Cockpit",
	"Tenure": "People Cockpit",
	"HR Setup": "People Cockpit",
}

# shown on the coach-works-dashboard page, not on a workspace
COACH_WORKS_BLOCK = "Coach Works Cockpit"

_CO = "((window.__tboDash&&__tboDash.co)||'')"
_CUR = "((window.__tboDash&&__tboDash.cur)||frappe.boot.sysdefaults.currency||'')"

# company selector: set up once the shell exists, before the first refresh
_CO_SETUP = (
	"const TW=window.__tboDash=window.__tboDash||{};"
	"function tboSetCo(co){const L=TW.list||[];const c=L.find(x=>x.name===co)||L[0];TW.co=c?c.name:'';TW.cur=c?c.currency:'';LS.set('company',TW.co);}"
	"function tboFill(){const s=q('#co');if(!s)return;const L=TW.list||[];"
	"s.innerHTML=L.map(c=>'<option value=\"'+esc(c.name)+'\">'+esc(c.abbr||c.name)+'</option>').join('');"
	"s.value=TW.co||'';s.title=TW.co||'';s.style.display=L.length>1?'':'none';"
	"s.onchange=()=>{tboSetCo(s.value);window.dispatchEvent(new Event('tbo-dash-company'));};}"
	"function tboOnCo(){tboFill();refresh(true,true);}"
	"window.addEventListener('tbo-dash-company',tboOnCo);"
	"if(!TW.ready)TW.ready=frappe.xcall('coach_works.dashboards.cockpit.get_companies').then(r=>{TW.list=r.companies||[];tboSetCo(LS.get('company','')||r.default||'');}).catch(()=>{TW.list=[];});"
)

# (old, new, expected count); every block shares the same engine
PATCHES = [
	(
		"call('frappe.client.get_list',{doctype:d.dt,",
		"call('coach_works.dashboards.cockpit.get_list',{company:" + _CO + ",doctype:d.dt,",
		1,
	),
	("const k=JSON.stringify(d);", "const k=" + _CO + "+JSON.stringify(d);", 1),
	("'SAR '", "(" + _CUR + "+' ')", None),
	(
		'<div class="btns">',
		'<div class="btns"><select class="ib tbo-co" id="co" title="Company" aria-label="Company"></select>',
		1,
	),
	(
		"document.removeEventListener('visibilitychange',onVis);}",
		"document.removeEventListener('visibilitychange',onVis);window.removeEventListener('tbo-dash-company',tboOnCo);}",
		1,
	),
	(
		"C=MK();shell();applyTheme();status();",
		"C=MK();shell();applyTheme();status();" + _CO_SETUP,
		1,
	),
	(
		"const REFRESH=60;",
		"try{HOST.classList.add('tbo-dash-host');}catch(e){}const REFRESH=60;",
		1,
	),
	(
		"refresh(false,false);\n})();",
		"TW.ready.then(()=>{tboFill();refresh(false,false);});\n})();",
		1,
	),
]

EXTRA_STYLE = (
	"\n.tb select.tbo-co{width:auto;max-width:150px;padding:0 26px 0 10px;cursor:pointer;"
	"font:inherit;font-weight:600;color:inherit;background-color:transparent}"
)


def _patch(name, script):
	for old, new, expected in PATCHES:
		count = script.count(old)
		if expected is not None and count != expected:
			frappe.log_error(
				f"Cockpit '{name}': expected {expected} of {old!r}, found {count}",
				"Cockpit sync",
			)
			continue
		script = script.replace(old, new)
	return script


def load_blocks():
	blocks = []
	for fname in sorted(os.listdir(BLOCKS_DIR)):
		if fname.endswith(".json"):
			# audited: only the app's own blocks folder, file names from os.listdir
			with open(os.path.join(BLOCKS_DIR, fname)) as f:  # nosemgrep
				blocks.append(json.load(f))
	return blocks


def sync_blocks():
	"""Create or update the cockpit Custom HTML Blocks from the app's files."""
	for block in load_blocks():
		values = {
			"html": block["html"],
			"style": block["style"] + EXTRA_STYLE,
			"script": _patch(block["name"], block["script"]),
			"private": 0,
		}
		if frappe.db.exists("Custom HTML Block", block["name"]):
			doc = frappe.get_doc("Custom HTML Block", block["name"])
			if any(doc.get(k) != v for k, v in values.items()):
				doc.update(values)
				doc.save(ignore_permissions=True)
		else:
			doc = frappe.new_doc("Custom HTML Block")
			doc.name = block["name"]
			doc.update(values)
			doc.insert(ignore_permissions=True, set_name=block["name"])
	frappe.cache.delete_value("coach_works_cockpit_blocks")


def after_migrate():
	try:
		sync_blocks()
	except Exception:
		frappe.log_error(title="Cockpit sync failed")


def _existing_blocks():
	names = frappe.cache.get_value("coach_works_cockpit_blocks")
	if names is None:
		names = frappe.get_all(
			"Custom HTML Block",
			filters={"name": ["in", list(set(WORKSPACE_BLOCKS.values()))]},
			pluck="name",
		)
		frappe.cache.set_value("coach_works_cockpit_blocks", names)
	return set(names)


def _block_for(workspace):
	block = WORKSPACE_BLOCKS.get(workspace)
	if block and block in _existing_blocks():
		return block


def _with_block(content, block):
	try:
		blocks = json.loads(content or "[]")
	except ValueError:
		return content
	if any(
		b.get("type") == "custom_block" and b.get("data", {}).get("custom_block_name") == block
		for b in blocks
	):
		return content
	blocks.insert(
		0,
		{
			"id": "tbo-dash-" + frappe.scrub(block)[:20],
			"type": "custom_block",
			"data": {"custom_block_name": block, "col": 12},
		},
	)
	return json.dumps(blocks)


def extend_bootinfo(bootinfo):
	"""Put each dashboard at the top of its workspace's layout."""
	if frappe.session.user == "Guest" or not frappe.has_permission("Custom HTML Block", throw=False):
		return
	for page in (bootinfo.get("workspaces") or {}).get("pages") or []:
		if not page.get("public"):
			continue
		block = _block_for(page.get("name"))
		if block:
			page["content"] = _with_block(page.get("content"), block)


@frappe.whitelist()
@frappe.read_only()
def get_desktop_page(page: str):
	"""Standard get_desktop_page plus the dashboard block's widget data."""
	result = _get_desktop_page(page)
	try:
		name = json.loads(page).get("name")
	except (ValueError, AttributeError):  # fmt: skip
		return result
	block = _block_for(name)
	if not (result and block) or not frappe.has_permission("Custom HTML Block", doc=block, throw=False):
		return result
	items = result.setdefault("custom_blocks", {}).setdefault("items", [])
	if not any(i.get("custom_block_name") == block for i in items):
		items.insert(0, frappe._dict(custom_block_name=block, label=block, doctype="Workspace Custom Block"))
	return result


def _allowed_companies():
	return frappe.get_list(
		"Company",
		filters={"is_group": 0},
		fields=["name", "abbr", "default_currency as currency", "country"],
		order_by="name asc",
	)


ALL = "__all__"


def _reporting_currency(companies):
	"""Currency for the 'All companies' view: the group company's, else the global default."""
	group = frappe.get_all("Company", filters={"is_group": 1}, pluck="default_currency", limit=1)
	return (
		(group and group[0])
		or frappe.db.get_default("currency")
		or (companies[0].currency if companies else "")
	)


@frappe.whitelist()
def get_companies():
	"""Companies for the selector: 'All companies' (converted) first, then each company."""
	companies = _allowed_companies()
	options = list(companies)
	if len(companies) > 1:
		currency = _reporting_currency(companies)
		options.insert(
			0,
			frappe._dict(name=ALL, abbr=frappe._("All companies") + f" ({currency})", currency=currency),
		)
	return {"companies": options, "default": options[0].name if options else ""}


def _rates(companies, to_currency):
	from erpnext.setup.utils import get_exchange_rate

	rates, today = {}, frappe.utils.nowdate()
	for c in companies:
		if c.currency == to_currency:
			rates[c.name] = 1.0
			continue
		key = f"coach_works_cockpit_rate:{c.currency}:{to_currency}:{today}"
		rate = frappe.cache.get_value(key)
		if rate is None:
			rate = frappe.utils.flt(get_exchange_rate(c.currency, to_currency, today)) or 1.0
			frappe.cache.set_value(key, rate, expires_in_sec=6 * 3600)
		rates[c.name] = rate
	return rates


@frappe.whitelist()
def get_list(
	doctype: str,
	fields: list | str | None = None,
	filters: list | str | None = None,
	limit_page_length: int = 0,
	order_by: str | None = None,
	company: str | None = None,
):
	"""frappe.client.get_list scoped to the selected company.

	One company: rows of that company. 'All companies': rows of every company the user
	may see, with Currency fields converted to the reporting currency so the totals add up.
	"""
	fields = frappe.parse_json(fields) if fields else ["name"]
	filters = frappe.parse_json(filters) if filters else []
	if isinstance(filters, dict):
		filters = [[k, "=", v] if not isinstance(v, list) else [k, *v] for k, v in filters.items()]
	meta = frappe.get_meta(doctype)
	convert = {}
	if company and meta.has_field("company"):
		companies = _allowed_companies()
		if company == ALL:
			filters = [*filters, ["company", "in", [c.name for c in companies]]]
			money = [
				f
				for f in fields
				if isinstance(f, str) and (df := meta.get_field(f)) and df.fieldtype == "Currency"
			]
			currencies = {c.currency for c in companies}
			if money and len(currencies) > 1:
				convert = _rates(companies, _reporting_currency(companies))
				if "company" not in fields:
					fields = [*fields, "company"]
		elif company in {c.name for c in companies}:
			filters = [*filters, ["company", "=", company]]
		else:
			frappe.throw(frappe._("Not permitted for company {0}").format(company), frappe.PermissionError)
	rows = frappe.get_list(
		doctype,
		fields=fields,
		filters=filters,
		limit_page_length=frappe.utils.cint(limit_page_length),
		order_by=order_by or "creation desc",
	)
	if convert:
		for row in rows:
			rate = convert.get(row.get("company"), 1.0)
			if rate != 1.0:
				for f in money:
					row[f] = frappe.utils.flt(row.get(f)) * rate
	return rows
