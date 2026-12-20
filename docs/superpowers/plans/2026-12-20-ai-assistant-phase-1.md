# AI Assistant, Phase 1 ("Ask") Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A right-hand "Coach Works Assistant" panel on Desk that answers questions about live data (in Malayalam or English) through permission-checked tools, using OpenAI-compatible providers (GPT, DeepSeek), with Frappe's Flow assistant switched off while it is enabled.

**Architecture:**
- A new Frappe module **Assistant** at `coach_works/assistant/`. It holds the settings and log doctypes, a provider client with tool calling, generic metadata-driven read tools, Coach Works skills, an agent loop with a number guard, and whitelisted APIs.
- Questions run in a background job as the asking user and stream back over realtime.
- A desk bundle draws the panel.

**Tech Stack:** Frappe 16 / ERPNext 16, Python 3 with `requests` (no AI SDK), Frappe realtime and RQ, vanilla JS desk bundle.

**Spec:** `docs/superpowers/specs/2026-12-20-coach-works-ai-assistant-design.md`

## Global Constraints

- Everything lives under `coach_works/assistant/`. It imports nothing from the rest of coach_works except inside `coach_works/assistant/skills/coach_works.py`.
- No AI SDK. Use HTTP via `requests` to an OpenAI-compatible `POST {base_url}/chat/completions` with `tools`.
- **Tools always run as the user:** `frappe.get_list`, `frappe.get_doc` and `frappe.has_permission`. Never use `ignore_permissions` in a tool.
- **The AI never writes.** Phase 1 has no write tools at all.
- **API keys:** only in Password fields. Never in the browser, a log, an error or AI Usage Log.
- **Money:** a user whose only Coach role is Coach Supervisor gets no Currency fields from generic tools, and no money from skills.
- **Number guard:** an answer number not present in the question or tool results triggers one retry. If it still fails, the number is replaced with "—" and this note is added: "Some numbers were removed because they were not in the data."
- **Answer language:** the language of the question (Malayalam or English).
- **Tool rounds:** at most 6 per question.
- **Allowed roles by default:** Coach Manager, Coach Office, Coach Supervisor, System Manager.
- **Conversations** are kept 30 days. Stored: user messages, final answers, links, tool names. Raw tool results are never stored.
- **Repo rules:**
  - No references to AI coding tools in commits, PRs or files.
  - ruff, prettier, eslint and Frappe semgrep must pass.
  - Tests use `erpnext.tests.utils.ERPNextTestSuite`.
  - Run tests with: `bench --site test_site run-tests --app coach_works --module <dotted.module>`.
  - No local v16 site exists. Tests run in CI on push (`gh pr checks`).

## Review Focus

1. A question on a site with no provider configured must return the "not set up" answer without raising. Pinned in Task 6.
2. A Coach Supervisor asking "what is the balance on this job?" must get no amount. Pinned in Tasks 3 and 4.
3. Indian-format and Malayalam-digit numbers that are in the data ("1,20,000", "൩") must not be flagged by the guard. Pinned in Task 2.
4. A provider returning 401, 402 or a timeout must fail over to the fallback, and the key must not appear in the logged error. Pinned in Task 1.
5. With the assistant enabled and then disabled, Flow Session permissions must be exactly as before. Pinned in Task 7.

---

### Task 0: Module and doctypes

**Files:**
- Modify: `coach_works/modules.txt` (add `Assistant`)
- Create: `coach_works/assistant/__init__.py`, `coach_works/assistant/doctype/...`, one folder per doctype below.
- Test: `coach_works/assistant/test_doctypes.py`

**Interfaces:**
- Produces:
  - **`Coach Works AI Settings`** (Single, module Assistant):
    - `enabled` (Check)
    - `primary_provider`, `fallback_provider` (Data: a provider_name from the table)
    - `providers` (Table → `AI Assistant Provider`)
    - `daily_limit` (Int, default 50)
    - `allowed_roles` (Table MultiSelect → `Has Role`)
    - Permissions: System Manager only.
  - **`AI Assistant Provider`** (child table):
    - `provider_name` (Data, reqd)
    - `base_url` (Data, reqd; e.g. `https://api.openai.com/v1`, `https://api.deepseek.com`)
    - `chat_model` (Data, reqd)
    - `image_model` (Data)
    - `api_key` (Password)
    - `input_price`, `output_price` (Float, per 1M tokens)
  - **`AI Conversation`**:
    - Fields: `title` (Data), `context_doctype` (Link DocType), `context_name` (Dynamic Link), `last_used` (Datetime), `messages` (Table → `AI Message`).
    - Permissions: if_owner read/write/delete for the four allowed roles; System Manager read.
  - **`AI Message`** (child table):
    - `role` (Select: user, assistant)
    - `content` (Long Text)
    - `links` (JSON)
    - `tools_used` (Small Text)
    - `draft` (JSON, unused in phase 1)
    - `tokens` (Int)
  - **`AI Usage Log`**:
    - Fields: `user`, `provider_name`, `model`, `input_tokens`, `output_tokens`, `cost` (Currency), `outcome` (Select: ok, failed, guarded), `error` (Small Text), `duration_ms` (Int).
    - Permissions: System Manager read; created with `ignore_permissions` by the server only.

- [ ] **Step 1:** Write `test_doctypes.py`:
  - `test_settings_key_is_password`: the meta field type of `AI Assistant Provider.api_key` is `"Password"`.
  - `test_conversation_owner_only`: a user with role Coach Office cannot read another Coach Office user's AI Conversation (`frappe.has_permission(..., user=other)` is False).
- [ ] **Step 2:** Create the module and the doctype JSONs as above. Run `bench --site test_site run-tests --module coach_works.assistant.test_doctypes` in CI; expect PASS.
- [ ] **Step 3:** Commit: `feat(assistant): module and doctypes`.

### Task 1: Provider client with tool calling and failover

**Files:**
- Create: `coach_works/assistant/providers.py`
- Test: `coach_works/assistant/test_providers.py`

**Interfaces:**
- Produces:
  - `class Provider` (dataclass: `name`, `base_url`, `model`, `api_key` (repr=False), `input_price`, `output_price`).
  - `get_providers() -> list[Provider]`: primary, then fallback; providers without a key or model are skipped.
  - `class NotConfigured(frappe.ValidationError)`.
  - `class ProviderError(frappe.ValidationError)`, with `.kind` in {billing, auth, config, rate_limit, server, timeout, invalid} and `.fails_over`.
  - `chat(messages: list[dict], tools: list[dict] | None) -> dict`. Returns `{"message": <assistant message dict with optional tool_calls>, "provider": name, "model": ..., "input_tokens": int, "output_tokens": int}`. Tries providers in order and fails over on `fails_over` kinds. Writes one AI Usage Log row per attempt.
  - `redact(text, key) -> str`.
- Adapt `classify`, `redact`, the 30-minute circuit and `estimate_cost` from tbo_smart `ai.py` (path in the spec). Drop the Anthropic slot and email alerts.

- [ ] **Step 1: Tests** (mock `requests.post`):
  - `test_returns_tool_calls`: a mocked 200 with `choices[0].message.tool_calls` comes back unchanged in `result["message"]`.
  - `test_fails_over_on_auth`: primary 401, fallback 200 → `result["provider"] == fallback`. Two AI Usage Log rows, outcomes `failed` and `ok`.
  - `test_key_not_logged`: primary 401 body echoing `sk-secret123456` → no AI Usage Log `error` contains `secret123456`.
  - `test_not_configured`: no providers → raises `NotConfigured`.
  - `test_timeout_fails_over`: `requests.Timeout` on the primary → the fallback is used.
- [ ] **Step 2:** Implement. POST JSON: `{"model", "messages", "tools"?, "tool_choice": "auto"?, "max_tokens": 2048}`. Header: `Authorization: Bearer <key>`. Timeout: 60 s.
- [ ] **Step 3:** CI tests pass; commit `feat(assistant): provider client`.

### Task 2: Number guard

**Files:**
- Create: `coach_works/assistant/guard.py`
- Test: `coach_works/assistant/test_guard.py`

**Interfaces:**
- Produces:
  - `known_numbers(*texts: str) -> set[str]`
  - `unknown_numbers(answer: str, known: set[str]) -> list[str]`
  - `strip_unknown(answer: str, unknown: list[str]) -> str` (each becomes "—")
- **Normalisation:**
  - Malayalam digits ൦–൯ become 0–9.
  - Remove `,` grouping, both Indian and Western.
  - Drop a trailing `.0`/`.00`.
  - Dates `dd-mm-yyyy`, `dd/mm/yyyy` and `yyyy-mm-dd` compare as the same date.
  - Every number is checked, single digits included. Only list markers "1."–"9." at the start of a line are ignored.

- [ ] **Step 1: Tests:**
  - `unknown_numbers("Balance ₹1,20,000", known_numbers('{"balance_due": 120000}')) == []`
  - `unknown_numbers("൩ വണ്ടി", known_numbers('[{"n": 3}]')) == []`
  - `unknown_numbers("Due 25-01-2027", known_numbers('"2027-01-25"')) == []`
  - `unknown_numbers("Total ₹5,02,900", known_numbers('{"a": 410000}')) == ["5,02,900"]`
  - `strip_unknown("Total ₹5,02,900", ["5,02,900"]) == "Total ₹—"`
- [ ] **Step 2:** Implement; tests pass; commit `feat(assistant): number guard`.

### Task 3: Generic read tools

**Files:**
- Create: `coach_works/assistant/tools.py`
- Test: `coach_works/assistant/test_tools.py`

**Interfaces:**
- Produces:
  - `TOOLS: dict[str, Tool]`, where `Tool` has `name`, `description`, `parameters` (JSON schema) and `run(**kwargs) -> dict | list`.
  - `schemas(user) -> list[dict]`: OpenAI `tools` format, including skills registered by Task 4.
  - `run(name: str, arguments: str | dict) -> str` (JSON, capped at 12,000 chars with a `"truncated": true` marker).
  - `register(tool: Tool)`: used by Task 4.
  - `money_hidden(user=None) -> bool`: True when the user's Coach roles are exactly {Coach Supervisor} and they are not System Manager.
  - The four tools:
    - `describe_doctype(doctype)`: the label, and fields the user can read (fieldname, label, type, options), with no Currency fields when `money_hidden()`.
    - `find_records(doctype, filters=None, fields=None, order_by=None, limit=20)`: limit capped at 100; fields filtered to those readable.
    - `get_record(doctype, name)`: `has_permission` read is checked; permlevel-unreadable fields and (if `money_hidden`) Currency fields are dropped, as are child tables of over 50 rows.
    - `count_by(doctype, group_by, filters=None, sum_field=None)`.
  - **Readable fields:** use `frappe.get_meta(dt).get_permlevel_access("read")` to drop fields above the user's permlevel.

- [ ] **Step 1: Tests:**
  - `test_find_records_respects_permissions`: a user with only Coach Supervisor cannot list `Sales Invoice` → the tool returns `{"error": "Not permitted"}` (no raise).
  - `test_supervisor_gets_no_currency`: supervisor `get_record("Coach Job", job)` has no `balance_due` and no `advance_received` keys.
  - `test_office_gets_currency`: a Coach Office user does get `balance_due`.
  - `test_limit_capped`: `find_records(..., limit=1000)` returns at most 100 rows.
  - `test_unknown_tool`: `run("nope", {})` returns JSON with an `error`.
- [ ] **Step 2:** Implement. Tool errors return `{"error": str}`; they never raise to the agent.
- [ ] **Step 3:** Commit `feat(assistant): generic read tools`.

### Task 4: Coach Works skills

**Files:**
- Create: `coach_works/assistant/skills/__init__.py`, `coach_works/assistant/skills/coach_works.py`
- Test: `coach_works/assistant/test_skills.py`

**Interfaces:**
- Consumes: `register`, `money_hidden` (Task 3); `coach_works.api` functions `late_jobs`, `unpaid_invoices`, `this_month`, `margin_this_month`, `stage_counts`.
- Produces (registered on import of `coach_works.assistant.skills`):
  - `job_status(job)`: stage, status, promised_date, days_left, and Job Card steps (operation, workstation, employee names, status). Includes the open jobs at each of those steps' workstations, so "paint shed has 3 vehicles" is a fact. `balance_due` only when not `money_hidden`.
  - `late_jobs()`
  - `deliveries(from_date, to_date)`: count and a list (job, title, vehicle, delivered_on, plus margin % when not `money_hidden`).
  - `balance_to_collect()`: refuses when `money_hidden`.
  - `template_price(template)`: the body price, GST and lines; refuses when `money_hidden`.
- Every skill returns ready-made totals and counts, so the model never adds up.

- [ ] **Step 1: Tests** (use `tests.factory`: `make_coach_job`, `make_ordered_job`, `make_user`):
  - `test_job_status_steps`: returns stage and at least the job's own fields for a factory job.
  - `test_late_jobs_lists_past_promise`: a job with promised_date yesterday is listed.
  - `test_supervisor_balance_refused`: a supervisor's `balance_to_collect()` returns `{"error": ...}`.
  - `test_deliveries_count`: `deliveries(month_start, today)["count"]` equals the jobs with `delivered_on` in the range.
- [ ] **Step 2:** Implement; commit `feat(assistant): coach works skills`.

### Task 5: Agent loop

**Files:**
- Create: `coach_works/assistant/agent.py`, `coach_works/assistant/prompt.py`
- Test: `coach_works/assistant/test_agent.py`

**Interfaces:**
- Consumes: `providers.chat`, `tools.schemas`, `tools.run`, the `guard` functions.
- Produces:
  - `answer(question: str, history: list[dict], context: dict | None) -> dict`, returning `{"content": str, "links": list[{"doctype", "name", "label"}], "tools_used": list[str], "guarded": bool, "tokens": int}`.
  - `system_prompt(user, context) -> str` in `prompt.py`. It covers:
    - Role: assistant for Unicorn Coach Works office and supervisors.
    - Language: answer in the question's language.
    - Numbers: use only numbers from tools, never compute.
    - Writing: you cannot change data.
    - Context: the open record.
    - Today's date.
    - The user's full name.
- **Loop:** call `chat`. While `tool_calls` and rounds < 6, run each tool, append the results, and call again. At 6 rounds, ask for a final answer with `tools=None`.
- **Guard:**
  - Known numbers = question + all tool results.
  - If anything is unknown, retry once with the message: "Your answer had numbers not in the data: X. Answer again using only numbers from the tool results."
  - If still unknown, call `strip_unknown`, append the note from Global Constraints, and set `guarded=True`.
- **Links:** collected from tool results' `name` and the doctype of `find_records`, `get_record` and skill rows (max 5).

- [ ] **Step 1: Tests** (patch `providers.chat` with scripted responses):
  - `test_runs_tool_then_answers`: the first response calls `late_jobs`, the second answers → `tools_used == ["late_jobs"]`.
  - `test_round_cap`: always calling a tool → exactly 6 tool rounds, then a final call with `tools=None`.
  - `test_guard_retry_then_strip`: two answers with an invented number → `guarded is True`, "—" in the content, and the note present.
  - `test_guard_retry_succeeds`: the second answer is clean → `guarded is False`.
- [ ] **Step 2:** Implement; commit `feat(assistant): agent loop`.

### Task 6: API, background run, limits, retention

**Files:**
- Create: `coach_works/assistant/api.py`
- Modify: `coach_works/hooks.py` (`scheduler_events["daily"]` += `coach_works.assistant.api.delete_old_conversations`)
- Test: `coach_works/assistant/test_api.py`

**Interfaces:**
- Consumes: `agent.answer`, `providers.NotConfigured`, `ProviderError`.
- Produces (whitelisted):
  - `status() -> {"enabled": bool, "allowed": bool, "configured": bool, "is_manager": bool}`
  - `ask(message: str, conversation: str | None = None, context_doctype: str | None = None, context_name: str | None = None) -> {"conversation": name, "job": job_id}`
    - Checks allowed role and the daily limit (today's AI Usage Log rows with outcome ok for this user ≥ `daily_limit` → `frappe.throw` with the message "Today's question limit is reached.").
    - Appends the user message, then enqueues `run(conversation, user)` on the `short` queue with `timeout=180`.
    - The job publishes `frappe.publish_realtime("coach_works_assistant", {...}, user=user)` with `{"conversation", "state": "thinking"|"done"|"error", "message"?}`.
  - `run(conversation: str)` (not whitelisted): runs as the enqueuing user, calls `agent.answer` and appends the assistant message. Errors map to plain sentences:
    - `NotConfigured` → "AI is not set up yet. Ask your administrator."
    - `ProviderError` → "The AI service is not answering right now. Please try again in a few minutes."
  - `conversations() -> list` (the user's own, last 30 days, newest first, max 20)
  - `conversation(name) -> dict` (owner check)
  - `delete_old_conversations()` (`last_used` older than 30 days)

- [ ] **Step 1: Tests:**
  - `test_not_allowed_role`: a user with no Coach role → `ask` raises `frappe.PermissionError`.
  - `test_daily_limit`: with `daily_limit=1` and one ok log row today → `ask` throws.
  - `test_run_not_configured_answers_plainly`: no providers → `run` stores an assistant message equal to the "not set up" sentence and raises nothing.
  - `test_run_stores_no_tool_results`: with the agent patched to return `tools_used=["late_jobs"]` → the AI Message has `tools_used == "late_jobs"` and no raw JSON.
  - `test_retention`: a conversation with `last_used` 31 days ago is deleted and one 29 days ago stays.
  - `test_job_runs_as_user`: assert inside the patched `agent.answer` that `frappe.session.user` equals the asker.
- [ ] **Step 2:** Implement; commit `feat(assistant): ask API, background run, limits`.

### Task 7: Switch Flow off and on

**Files:**
- Create: `coach_works/assistant/flow_switch.py`
- Modify: `coach_works/assistant/doctype/coach_works_ai_settings/coach_works_ai_settings.py` (`on_update` → `flow_switch.apply(self.enabled)`)
- Modify: `coach_works/hooks.py`:
  - `extend_bootinfo` becomes a list adding `coach_works.assistant.flow_switch.extend_bootinfo`
  - `after_request` = `["coach_works.assistant.flow_switch.after_request"]`
- Test: `coach_works/assistant/test_flow_switch.py`

**Interfaces:**
- Produces:
  - `apply(enabled: bool)`:
    - When enabled: for each role with a read Custom/standard DocPerm on `Flow Session`, write Custom DocPerms that keep everything except `read=0`. Remember the previous Custom DocPerm rows (JSON in the cache key `coach_works_assistant:flow_perms` and in a hidden Long Text field `flow_perm_backup` on the settings).
    - When disabled: restore exactly. If there were no Custom DocPerms before, delete ours so the standard perms apply.
    - Then call `frappe.clear_cache(doctype="Flow Session")`.
    - Does nothing if the `Flow Session` doctype does not exist.
  - `extend_bootinfo(bootinfo)`: sets `bootinfo.coach_works_assistant = status()` (from Task 6), so the panel and the Flow override read it.
  - `after_request(response, request)`: when enabled and the user is Administrator, remove the `<script ... flow_launcher.bundle.js ...></script>` tag from HTML GET responses.

- [ ] **Step 1: Tests:**
  - `test_enable_removes_read`: after `apply(True)`, `frappe.has_permission("Flow Session", "read", user=<System Manager test user>)` is False.
  - `test_disable_restores`: snapshot `frappe.get_all("Custom DocPerm", {"parent": "Flow Session"}, ["role","read","write","create","delete","if_owner"])` before; after `apply(True)` then `apply(False)`, it is equal.
  - `test_after_request_strips_launcher`: a fake HTML response containing the launcher script tag, with the user Administrator and enabled → the tag is gone and the rest is unchanged.
- [ ] **Step 2:** Implement; commit `feat(assistant): switch Flow off while the assistant is enabled`.

### Task 8: Panel (desk bundle)

**Files:**
- Create: `coach_works/public/js/coach_works_assistant.bundle.js`, `coach_works/public/css/coach_works_assistant.bundle.css`
- Modify: `coach_works/hooks.py` (`app_include_js` += `coach_works_assistant.bundle.js`; `app_include_css` += `coach_works_assistant.bundle.css`)

**Interfaces:**
- Consumes: `frappe.boot.coach_works_assistant` (Task 7), and the API in Task 6.

**Behaviour (from the spec's sketch; the mockup is `docs/superpowers/specs/assets/2026-12-20-ai-assistant-mockup.html`):**
- **When not `enabled && allowed`:** render nothing.
- **When enabled:** set `frappe.flow.can_offer = () => false` on `app_ready`, and hide any `.sidebar-flow` element.
- **Opening:** an **Ask AI** button next to the page title on every page (`frappe.ui.form.on` is not needed; add it on `page-change`). **Ctrl+J** toggles the panel too.
- **Layout:** a right-side panel 400 px wide (full screen under 640 px), in Frappe look (`var(--card-bg)`, `var(--border-color)`).
  - Header: "Coach Works Assistant", subtitle "മലയാളത്തിലോ ഇംഗ്ലീഷിലോ ചോദിക്കാം", a history button and a close button.
  - Context chip "Looking at: {doctype} {name}" from `frappe.get_route()` on a Form route. Removable with ×.
  - Suggestion chips:
    - On a Form of Coach Job: "ഈ ജോബ് എവിടെ എത്തി?", "What is left on this job?"
    - Elsewhere: "Late jobs", "ഈ മാസം എത്ര വണ്ടി deliver ചെയ്തു?"
  - Messages: user right, assistant left. Assistant text is rendered with `frappe.markdown`, then links as buttons (`frappe.set_route("Form", dt, name)`).
  - Input: a textarea, Enter sends, Shift+Enter adds a newline. The send button is disabled while waiting, with a "Thinking…" bubble.
  - Footer note: "AI ഒന്നും സ്വയം save ചെയ്യില്ല — ഓരോ മാറ്റവും നിങ്ങൾ confirm ചെയ്യണം."
- **Realtime:** `frappe.realtime.on("coach_works_assistant", …)` → on `done` or `error`, reload that conversation via `conversation(name)`.
- **When not `configured`:** the panel shows "AI is not set up yet. Ask your administrator." plus, when `is_manager`, a link to Coach Works AI Settings.
- **Phase 1 hides** the attach and mic buttons.
- **State:** open/closed and the current conversation are kept in `localStorage` key `coach_works_assistant`.

- [ ] **Step 1:** Implement; prettier and eslint pass.
- [ ] **Step 2: Manual check on the demo after deploy** (record the results in the PR):
  - With no provider: the panel shows the not-set-up message.
  - With a key: "Late jobs" answers.
  - On a Coach Job: the context chip shows and the job-status suggestion answers.
  - Ctrl+J toggles.
  - Flow's icon and Ctrl+I are gone; disabling restores them.
- [ ] **Step 3:** Commit `feat(assistant): desk panel`.

### Task 9: Wire-up and PR

- [ ] Add `import coach_works.assistant.skills` in `coach_works/assistant/__init__.py`, so skills register on load.
- [ ] Settings form buttons:
  - "Test connection" calls a whitelisted `providers.test(provider_name)`, which sends one 1-token chat with a System Manager check and returns ok or the error kind.
  - Add its test `test_connection_reports_kind` in `test_providers.py`, mocking a 401 → `{"ok": False, "kind": "auth"}`.
- [ ] Push the branch, open a PR, and wait for CI to be green.
