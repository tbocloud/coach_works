# AI Assistant Phase 1.1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the Coach Works assistant's answers checkable and its failures plain, and add global search, a "why still outstanding" explainer and an on-demand "my day". Everything stays read-only.

**Architecture:**
- New tools sit beside the phase 1 tools: generic ones in `coach_works/assistant/tools.py`, shop ones in `coach_works/assistant/skills/coach_works.py`. They reuse `_check_read`, `_readable_fields`, `money_hidden` and `is_money`.
- The answer basis travels in a side channel: a per-request list in `tools.py`. `agent.answer()` returns it, `api.run` stores it on the AI Message, and the panel renders it. The model never sees it.

**Tech Stack:** Frappe/ERPNext v16, Python 3.11+, FrappeTestCase, jQuery panel (`coach_works/public/js/coach_works_assistant.bundle.js`).

**Spec:** `docs/superpowers/specs/2026-12-23-ai-assistant-phase-1-1-design.md`. Read its "Decisions settled after the builder check" section; it is binding.

## Global Constraints

- Every read runs as the session user (`frappe.get_list`, `frappe.get_doc`, `frappe.has_permission`). Never use `ignore_permissions`, and never use raw SQL at runtime. `frappe.db.sql` is allowed only inside tests.
- The money rule is `tools.money_hidden()` and `tools.is_money(df)`. No new path may show an amount to a money-hidden user: snippets, basis totals, the explainer and my_day.
- Nothing writes business data. There are no draft or confirm flows; those are phase 2.
- The existing caps stay as they are: `MAX_RESULT_CHARS = 12000`, `MAX_LIMIT = 100`, `agent.MAX_ROUNDS = 6`, `agent.MAX_LINKS = 5`.
- Refusal sentences, exactly:
  - `"You cannot see {doctype} records."` (kind `no_read`)
  - `"You cannot open this {doctype}."` (kind `no_record`)
  - `"{doctype} is not available to the assistant."` (kind `blocked`)
- The unknown-field message is exactly `"No field {field} on {doctype}. Did you mean {a}, {b}?"`. List up to 3 closest readable fieldnames from `difflib.get_close_matches(field, readable, n=3, cutoff=0.5)`. If none match, use `"No field {field} on {doctype}."`
- The "left out" note is a tool-result key: `"left_out": ["<field> — not allowed"]`.
- Code copied from frappe_mcp carries the header comment `# Adapted from frappe_mcp (MIT)`.
- Do not mention AI tools or assistants (Claude and similar) in commits or files. Commits go on branch `design/ai-1-1`, and CI on GitHub is the test runner, since there is no local v16 site.
- UI labels are English. New fixed panel text gets a Malayalam form in `assistant/messages.py`, in the phase 1 style.

## Review Focus

1. A supervisor (money hidden) runs global_search for a customer whose invoice text holds amounts. The hits must have no `snippet`. → Task 3 test `test_snippet_dropped_when_money_hidden`.
2. find_records returns exactly `limit` rows. The basis must say "x of y shown", with y counted as the user (user permissions apply). → Task 2 test `test_total_counted_as_user_when_list_is_cut`.
3. A filter on a child table or with an unknown operator. The basis is shown but `open` must be `None`, never a wider list. → Task 2 test `test_no_open_link_when_filter_cannot_be_put_in_url`.
4. why_outstanding where the user can read Sales Invoice but not Payment Entry. The paid section says no access, and the other sections still return. → Task 4 test `test_section_without_access_degrades`.
5. my_day for a user who has no QC (Quality Inspection) read. The QC section is `{"no_access": true}` and the rest still return. → Task 5 test `test_my_day_degrades_per_section`.

---

### Task 1: Plain refusals, did-you-mean and left-out fields

**Files:**
- Modify: `coach_works/assistant/tools.py`, `coach_works/assistant/prompt.py`
- Test: `coach_works/assistant/test_tools.py`

**Interfaces:**
- Produces:
  - `class Refused(frappe.PermissionError)` with `__init__(self, kind: str, doctype: str)`. `kind` is one of `"blocked" | "no_read" | "no_record"`, and the class has a `.sentence() -> str` method.
  - `_check_read(doctype)` raises `Refused("no_read", doctype)`.
  - `_get_record` raises `Refused("no_record", doctype)`.
  - `tools.run` returns `{"error": <sentence>}` for `Refused`. A bare `frappe.PermissionError` keeps `"Not permitted"`.
  - `_find_records` adds `left_out` when requested fields were dropped. When `left_out` exists, the return shape becomes `{"rows": [...], "left_out": [...]}`; otherwise it stays a plain list, for compatibility.
- `"blocked"`: `_check_read` raises it for a DocType in `BLOCKED_DOCTYPES = {"User", "AI Assistant Provider", "Coach Works AI Settings", "AI Usage Log"}`. A DocType listed there is refused even for Administrator.

- [ ] **Step 1: Write failing tests** in `test_tools.py`:
  - `test_refusal_no_read`: a test user without Sales Invoice read calls `tools.run("find_records", {"doctype": "Sales Invoice"})`. The result's error must be `"You cannot see Sales Invoice records."`
  - `test_refusal_no_record`: the user can read the DocType but not the record (a user permission on Company). `get_record` must give `"You cannot open this Sales Invoice."`
  - `test_refusal_blocked`: `find_records` on `"AI Assistant Provider"` as Administrator must give `"AI Assistant Provider is not available to the assistant."`
  - `test_unknown_field_did_you_mean`: a filter `{"custmer": "X"}` on Coach Job must give an error that starts with `"No field custmer on Coach Job. Did you mean customer"`.
  - `test_left_out_fields`: a money-hidden supervisor asks for `fields=["name","grand_total"]` on Sales Invoice. The result has `left_out == ["grand_total — not allowed"]` and no `grand_total` in the rows.
- [ ] **Step 2: Push the branch and confirm in CI that these fail.** CI is the runner. You may implement in the same commit if you prefer; the tests must then pass in CI.
- [ ] **Step 3: Implement.** Make the `_check_filters` unknown-field branch use the message above. Make the unreadable-field `ValueError("Cannot filter on X")` use the same helper, but say `"You cannot filter on {field}."` when the field exists and is not readable.
- [ ] **Step 4: In `prompt.py`, add one line:** "When a tool returns an error sentence, tell the user that reason plainly in their language; do not guess around it."
- [ ] **Step 5: Run pre-commit, commit, push, and wait for green CI** (`gh run list --branch design/ai-1-1 --json headSha,name,status,conclusion`; the headSha must equal the branch head).

### Task 2: Answer basis

**Files:**
- Create: `coach_works/assistant/basis.py`, adapted from frappe_mcp `basis.py`, with the header comment.
- Modify:
  - `coach_works/assistant/tools.py`
  - `coach_works/assistant/agent.py`
  - `coach_works/assistant/api.py` (in `run` and `conversation`)
  - `coach_works/assistant/doctype/ai_message/ai_message.json`: add field `basis`, Long Text, read-only.
  - `coach_works/public/js/coach_works_assistant.bundle.js`
- Test: `coach_works/assistant/test_basis.py`, plus additions to `test_agent.py`.

**Interfaces:**
- Consumes: `_check_filters` rows from Task 1.
- Produces:
  - `basis.answer_basis(doctype: str, rows: list, *, shown: int, total: int | None) -> dict` with the keys `doctype`, `filters` (list[str] in words), `shown`, `total`, `as_of` ("YYYY-MM-DD HH:MM") and `open` (str | None).
  - `basis.list_url(doctype, rows) -> str | None`.
  - `tools.start_basis()` resets the per-request list. `tools.collect_basis() -> list[dict]` returns it, de-duplicated and capped at 3.
  - `agent.answer()` calls `tools.start_basis()` first and adds `"basis": tools.collect_basis()` to its return dict.
  - `api.run` stores `json.dumps(basis)` on the row. `conversation()` returns `basis` parsed, as it does for `links`.
- Operator words (from frappe_mcp): `= is`, `!= is not`, `> after`, `< before`, `>= from`, `<= up to`, `like contains`, `not like does not contain`, `in is one of`, `not in is not one of`, `between between`, `is is set/is not set`.
- URL rules:
  - The URL is `/app/<doctype lower, spaces→->`.
  - An `=` filter becomes `field=value`.
  - Other operators among `!=,>,<,>=,<=,like,not like,in,not in,between,is` become `field=<json ["op", value]>`.
  - Any child-table filter (the row's doctype is not the parent) or any other operator gives `None`.
- Total rules: in `_find_records`, if `len(rows) == limit`, set `total = len(frappe.get_list(doctype, filters=..., pluck="name", limit_page_length=0))`. If that is too heavy, use `frappe.get_list(..., fields=[{"COUNT": "name", "as": "n"}])`; either way it must be permission-checked. Otherwise `total = len(rows)`. In `_count_by`, `total = sum(r["count"])`, and `shown` is the number of groups.
- `_describe_doctype` and `_get_record` add no basis.

- [ ] **Step 1: Write failing tests:**
  - `test_basis_words`: `[["Sales Invoice","status","=","Unpaid"]]` gives `filters == ["Status is Unpaid"]`.
  - `test_open_link_equals`: the same filter gives `open == "/app/sales-invoice?status=Unpaid"`.
  - `test_no_open_link_when_filter_cannot_be_put_in_url`: a child-table row gives `open is None`.
  - `test_total_counted_as_user_when_list_is_cut`: create 3 Coach Jobs. A user restricted to one company runs `find_records` with `limit=1`. The basis is `shown == 1` and `total` equals the count visible to that user.
  - `test_basis_not_in_tool_result`: the `tools.run` JSON has no `basis` key.
  - In `test_agent.py`, `test_answer_returns_basis`: with a mocked provider that calls `find_records` once, `result["basis"]` has 1 entry.
- [ ] **Step 2: Implement** `basis.py`, then the tools, agent and api changes. Add the AI Message field, which needs a migrate.
- [ ] **Step 3: Panel.** In `add_assistant(text, links, basis)`, render each basis entry under the text and above the links as one small grey line: `Based on: {doctype} · {filters joined by " · "} · {shown} of {total} shown · Open list`.
  - The "x of y shown" part appears only when `total > shown`.
  - "Open list" is an `<a>` only when `open` is set and starts with `/app/`.
  - All text is escaped, in the same way as the existing links code.
- [ ] **Step 4: Pre-commit, commit, push, green CI.**

### Task 3: global_search tool and search index

**Files:**
- Modify:
  - `coach_works/assistant/tools.py`: register `global_search`.
  - `coach_works/assistant/prompt.py`
  - The JSON of `coach_job`, `customer_vehicle`, `build_estimate` and `build_template` under `coach_works/job_work/doctype/`.
  - `coach_works/install.py`: `after_migrate`.
- Test: `coach_works/assistant/test_tools.py`.

**Interfaces:**
- Produces: tool `global_search(text: str, doctype: str | None = None, limit: int = 20) -> {"text", "results": [{"doctype","name","title","snippet"?}], "note"}`.
- Rules:
  - `text.strip()` must be at least 2 characters, otherwise raise `ValueError("Type at least 2 characters.")`.
  - `MAX_RESULTS = 20`, over-fetch `×4`, using `frappe.utils.global_search.search(text, start=0, limit=want*4, doctype=doctype or "")`.
  - `SEARCH_SKIP = {"File","DocType","Report","Page","Web Page","Comment","Version","Communication"}` plus `BLOCKED_DOCTYPES`.
  - Each hit is kept only if `frappe.has_permission(dt, "read", doc=name)`, inside try/except, which counts as False.
  - Sort order: `["Customer","Customer Vehicle","Coach Job","Employee","Item","Supplier"]` first, then the rest.
  - `snippet` is the content collapsed to 160 characters with "…". **Omit `snippet` entirely when `money_hidden()`.**
  - The note when there are no results: `"Nothing found. Try one distinctive word."`
- Index:
  - Set `"show_in_global_search": 1` on the 4 DocTypes.
  - Set `"in_global_search": 1` on Coach Job `title, customer, customer_vehicle`; Customer Vehicle `title, registration_no, chassis_no, customer`; Build Estimate `coach_job`; Build Template `template_name`.
  - `after_migrate` calls `rebuild_global_search()`, which runs `frappe.utils.global_search.rebuild_for_doctype(dt)` for the 4 DocTypes. It runs only when the site's `__global_search` has no row for that doctype, so it happens once.
- Link building: `agent._links_from` adds the hits as links, up to `MAX_LINKS`.

- [ ] **Step 1: Write failing tests:**
  - `test_global_search_finds_vehicle_by_registration`: create a Customer Vehicle with `registration_no="KL07AB1234"`, then call `rebuild_for_doctype`. A search for `"KL07AB1234"` gives a result with doctype `Customer Vehicle`.
  - `test_global_search_drops_unreadable_hits`: a user without Customer read gets no Customer hits.
  - `test_snippet_dropped_when_money_hidden`.
  - `test_global_search_short_text`.
- [ ] **Step 2: Implement, then add a prompt line:** "If the user gives a name, number or registration without saying what it is, call global_search first."
- [ ] **Step 3: Pre-commit, commit, push, green CI.**

### Task 4: why_outstanding

**Files:**
- Modify: `coach_works/assistant/skills/coach_works.py`, `coach_works/assistant/prompt.py`
- Test: `coach_works/assistant/test_skills.py`

**Interfaces:**
- Produces: tool `why_outstanding(invoice: str | None = None, job: str | None = None) -> dict`.
  - Exactly one of `invoice` or `job` is given; otherwise raise `ValueError("Give an invoice or a job.")`.
  - A money-hidden user gets `Refused`-style `ValueError("Not available for your role")`, the same as `balance_to_collect`.
  - Return:
    - `{"invoices": [ {invoice, customer, company, grand_total, paid: {rows:[{payment_entry, amount, date}], total} | {"no_access": True}, advances: {...}, credit_notes: {...}, journal_entries: {...}, outstanding, due_date, days_overdue} ], "unallocated_advances": [{payment_entry, unallocated_amount, posting_date}] | {"no_access": True}}`
  - Sources:
    - `Payment Entry Reference`: parent Payment Entry, docstatus 1, `reference_doctype="Sales Invoice"`, `reference_name=inv`. Read with `frappe.get_list("Payment Entry", filters=[["Payment Entry Reference","reference_name","=",inv], ["docstatus","=",1]], fields=["name","posting_date",{"SUM":"`tabPayment Entry Reference`.allocated_amount"...}])`, or two-step, as the user.
    - The invoice's own `advances` child rows, read from the doc the user can read.
    - Sales Invoice with `is_return=1, return_against=inv, docstatus=1` (credit notes).
    - `Journal Entry` with child `Journal Entry Account.reference_name=inv`, docstatus 1.
    - Unallocated advances: Payment Entry with `party=customer`, `company=company`, `docstatus=1` and `unallocated_amount>0`.
  - With `job`: invoices are Sales Invoice `coach_job=job, docstatus=1, is_return=0`.
  - Each source is in its own try/except `frappe.PermissionError`, which gives `{"no_access": True}`.

- [ ] **Step 1: Write failing tests:**
  - `test_why_outstanding_explains_partial_payment`: an invoice of 1000 with a Payment Entry of 400 gives paid.total 400, outstanding 600, and a days_overdue integer.
  - `test_unallocated_advance_listed`: a customer advance Payment Entry of 200 left unallocated, in the same company, is listed; one in another company is not.
  - `test_section_without_access_degrades`: a user with Sales Invoice read and no Payment Entry read gets `paid == {"no_access": True}`, and outstanding is still present.
  - `test_why_outstanding_hidden_for_supervisor`.
- [ ] **Step 2: Implement and register it.** Use this description: "Why money is still due on a job invoice: total, paid, advances, credit notes, journal entries, outstanding, and customer advances not yet allocated. Not for supervisors." Add a prompt line: "For 'why is this still due / pending', use why_outstanding."
- [ ] **Step 3: Pre-commit, commit, push, green CI.**

### Task 5: my_day tool and chip

**Files:**
- Modify:
  - `coach_works/assistant/skills/coach_works.py`
  - `coach_works/assistant/prompt.py`
  - `coach_works/assistant/messages.py`: chip label.
  - `coach_works/public/js/coach_works_assistant.bundle.js`: empty-state chip.
- Test: `coach_works/assistant/test_skills.py`

**Interfaces:**
- Produces: tool `my_day(company: str | None = None) -> {"date", "company", "late": {count, jobs[:5]}, "due_7_days": {count, jobs[:5]}, "by_stage": [{stage, count}], "qc_failed_7_days": {count, rows[:5]} | {"no_access": True}, "to_collect": {count, rows[:5]} | omitted when money_hidden}`.
  - Late uses the same logic as `late_jobs`; reuse it, do not copy it.
  - `due_7_days`: Coach Job with `status="Open"` and `promised_date` between today and today+7.
  - `by_stage`: open Coach Jobs grouped by `stage`, through `tools._count_by`.
  - `qc_failed_7_days`: Quality Inspection with `status="Rejected"` and `modified >= today-7`, with fields `name, coach_job, reference_name, modified`.
  - `to_collect`: the top 5 by outstanding from `api.unpaid_invoices(...)`.
  - Each section is in its own try/except `frappe.PermissionError`, which gives `{"no_access": True}`.
- Chip: the panel's empty state shows a button. Its label is `messages.text("my_day_chip")`, with English "My day" and Malayalam "എന്റെ ഇന്ന്". Clicking it sends "My day" as the question, in the user's panel language.

- [ ] **Step 1: Write failing tests:**
  - `test_my_day_sections`: data with 1 late job, 1 job due in 3 days and 1 rejected QI gives counts of 1, 1 and 1.
  - `test_my_day_degrades_per_section`.
  - `test_my_day_no_money_for_supervisor`: there is no `to_collect` key.
- [ ] **Step 2: Implement, then register it** with the description "The user's day on demand: late jobs, deliveries due in 7 days, open jobs by stage, QC failures in 7 days, and money to collect (not for supervisors)." Add a prompt line: "For 'my day', 'today', 'എന്റെ ഇന്ന്', call my_day."
- [ ] **Step 3: Pre-commit, commit, push, green CI.**

### Task 6: Accuracy tests

**Files:**
- Create: `coach_works/assistant/test_accuracy.py`

**Interfaces:**
- Consumes: the skills `late_jobs`, `deliveries`, `balance_to_collect`, `why_outstanding`, `my_day`, and `tools._count_by`.

- [ ] **Step 1: Write about 10 cases.** Each one builds data as Administrator, computes the expected figure with `frappe.db.sql` inside the test, then runs the skill as a Coach Manager test user and compares:
  - the late_jobs count;
  - the deliveries count for a date range;
  - the `balance_to_collect` total;
  - why_outstanding's outstanding and paid totals;
  - my_day `due_7_days.count`;
  - `count_by` on Coach Job status;
  - `balance_to_collect` per company;
  - multi-company isolation: a company filter excludes the other company;
  - one case as Coach Supervisor proving `balance_to_collect` raises and `my_day` has no `to_collect`;
  - a basis `total` equal to the SQL count.
- [ ] **Step 2: Push, and get CI green.** If a case exposes a real bug in a skill, fix the skill in the same task and say so in the report.
