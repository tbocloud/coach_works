# Coach Works AI Assistant, phase 1.1: Design

Date: 2026-12-23. Builds on phase 1 (`2026-12-20-coach-works-ai-assistant-design.md`, merged in PR #11).

## Intent

Phase 1 answers questions from live data. Office staff now need to **trust** those answers and
**find things faster**. Staff with little computer skill cannot tell a right number from a wrong
one, so each answer must say what it is based on and link to the list behind it. When the
assistant cannot answer, it must say why in plain words, not "Not permitted" or a raw field error.

The ideas come from frappe_mcp (`frappe-bench-15/apps/frappe_mcp`, MIT). The owner offered it on
2026-12-23 and the backlog was agreed then. Ideas are re-written for our tools. If any code is
copied, it carries the header "Adapted from frappe_mcp (MIT)".

## Goals

1. **Answer basis.** Under an answer that used a list or count tool, the panel shows one small grey line:
   `Based on: Sales Invoice · Status is Unpaid · Company is UCW · 12 of 40 shown · Open list`.
   - **Open list** opens the desk list with the same filters.
   - Child-table filters are described but left out of the link.
   - Up to 3 basis lines appear per answer, one per tool call, de-duplicated.
2. **Helpful errors.**
   - An unknown field in a filter returns "No field X on Y. Did you mean A, B?", using the closest readable field names.
   - Fields the user may not read are dropped with a note ("left out: rate — not allowed") instead of disappearing silently.
3. **Plain refusals.** The tool result "Not permitted" becomes one of these:
   - "You cannot see {DocType} records."
   - "You cannot open this {DocType}."
   - "{DocType} is not available to the assistant."

   The model is told to repeat the reason, not to guess around it.
4. **`global_search` tool.** It finds any record by name or words, the way the desk search bar does.
   - Every hit is re-checked with `frappe.has_permission(doctype, "read", name)`.
   - DocTypes the assistant cannot read (the same rule as `_check_read`) and system DocTypes are skipped.
   - Masters (Customer, Customer Vehicle, Coach Job, Employee, Item, Supplier) come first.
   - At most 20 hits.
   - **The snippet is dropped for users with money hidden**, because index text can contain amounts.
5. **`why_outstanding` tool.** It takes a Sales Invoice or a Coach Job (meaning its invoices) and explains, in rows, why money is still due:
   - invoice total, then paid by Payment Entry (with names), then advances allocated, then credit notes, then outstanding;
   - customer advances that are **not yet allocated** ("₹X advance on PE-… could be allocated");
   - overdue days.

   Not for users with money hidden (the same rule as `balance_to_collect`).
6. **`my_day` tool and a "My day" chip.** On demand only; no email or scheduled digest. It gives, for the user's companies:
   - late jobs (count plus the top 5);
   - deliveries promised in the next 7 days;
   - jobs at each workstation;
   - QC failures in the last 7 days;
   - for users allowed money, the top 5 balances to collect.

   The panel's empty state shows a "My day / എന്റെ ഇന്ന്" chip that sends that question.
7. **Accuracy tests.** About 10 test cases build known data. Each checks `late_jobs`, `deliveries`, `balance_to_collect`, `why_outstanding`, `my_day` and `count_by` against an independent `frappe.db.sql` query in the test. This runs in CI only.

## Non-goals

- Any write, draft or confirm flow. That is phase 2 (HMAC confirm, drafts only, amount cap). It is designed later.
- An email or scheduled digest.
- frappe_mcp's MCP/OAuth layer, `run_action`, raw SQL at runtime, its 40 domain tools, and docs fetch.
- New providers.

## Anti-goals

- Leaking money to a supervisor through any new path: search snippets, basis totals or the explainer.
- A basis line that disagrees with the rows the model saw.
- Raising the number of model rounds or tokens per question noticeably.

## Constraints

- Every read runs as the session user (`frappe.get_list` / `has_permission`). No `ignore_permissions`.
- The money rule is the existing `tools.money_hidden()` / `is_money()`.
- The basis total uses a permission-checked count (`frappe.get_list` with `count`). It is added only to `find_records` and `count_by`, and it is skipped when the count would take more than one extra query.
- UI text is English labels plus Malayalam fixed messages in `assistant/messages.py`, in the same style as phase 1.
- The existing result cap (`MAX_RESULT_CHARS` 12000, `MAX_LIMIT` 100) already covers frappe_mcp's size-cap idea. **Nothing new is needed there.**

## Approaches

- **A. Add to our own assistant: `tools.py`, `skills/coach_works.py`, `agent.py` and the panel JS (chosen).** Our tools already hold the permission and money rules and the link building. The new pieces sit next to them and reuse those rules.
- B. Install frappe_mcp and call it. Rejected:
  - it is an MCP/OAuth server with write tools, built for v15;
  - it has its own guards that do not know our money rule;
  - it brings 40 tools we do not want.
- C. Copy frappe_mcp modules whole. Rejected: they depend on its `guards`/`utils`/`ToolError` stack, and the copy would be larger than the features.

## Decisions settled after the builder check (my calls)

1. **Basis goes through a side channel, not the model.** Tools add basis entries to a list held for the current request, such as `tools.collect_basis()`. `agent.answer()` returns that list as a new `basis` field, and the panel renders it. The model never sees basis.
   - The "left out: rate — not allowed" note is the exception: it goes into the tool result (`"left_out": [...]`) so the model can tell the user.
   - The test for "the basis line agrees with the rows" compares the basis `shown` with the length of the rows the tool returned.
2. **Total:**
   - `find_records` runs a second permission-checked count only when the rows returned equal the limit. Otherwise `total = shown`. "x of y shown" therefore appears only when the list was cut.
   - `count_by`'s total is the sum of its groups, with no extra query.
3. **Open list:**
   - Built from parent-DocType filters only. `=` becomes `?field=value`; other operators use the desk's JSON route option `field=["op",value]`.
   - If any filter cannot be put in the URL (a child-table filter or an unknown operator), **no Open list link is shown**. A wider list would mislead.
   - The route is `/app/<doctype-slug>`.
4. **Refusals:**
   - `_check_read` and `_get_record` raise a small `Refused(kind, doctype)` error. The kind is one of `blocked`, `no_read` or `no_record`.
   - `tools.run` turns it into the English sentence for the model, and `prompt.py` tells the model to pass it on in the user's language.
   - These are not added to `messages.py`; that file stays for fixed UI text.
5. **`global_search`:**
   - Uses `frappe.utils.global_search.search(text, start=0, limit=over_fetch, doctype=...)`, then `has_permission` on each hit, so user permissions and company rules apply. It over-fetches 4× and stops at 20.
   - The skip list is File, DocType, Report, Page, Web Page, Comment, Version, Communication, plus anything `_check_read` refuses.
   - **Our DocTypes must be in the index.** The `show_in_global_search` flag is added to Coach Job, Customer Vehicle, Build Estimate and Build Template in their JSON, and the fields to search (`in_global_search`) are set: title, registration number, customer, chassis number.
   - Deploy note: run a one-time rebuild after migrate (`frappe.utils.global_search.rebuild_for_doctype`), called from after_migrate when the flag is new.
6. **`why_outstanding`:**
   - A Coach Job means all submitted Sales Invoices with `coach_job` equal to the job.
   - Sources:
     - Payment Entry Reference rows against the invoice (paid);
     - the invoice's `advances` child rows (allocated advances);
     - submitted Sales Invoices with `is_return=1` and `return_against` equal to the invoice (credit notes);
     - Journal Entry Account rows with `reference_name` equal to the invoice.
   - Unallocated advances are submitted Payment Entries for the same customer and **same company** with `unallocated_amount > 0`.
   - Each source is read as the user. If one source is not readable, that section shows "not shown — no access" and the others still appear.
7. **`my_day`:**
   - It is one tool call. Each section is computed on its own, and a section that fails shows "no access" without stopping the rest.
   - Definitions:
     - **late**: the same rule as `late_jobs`;
     - **deliveries due**: open Coach Jobs with `promised_date` between today and today+7;
     - **workstation load**: open Coach Jobs grouped by current stage or workstation, the same as `job_status` uses;
     - **QC failures**: Quality Inspection with `overall_result`/status Rejected, modified in the last 7 days, with its `coach_job`;
     - **collections**: the top 5 from `api.unpaid_invoices`, money users only.
   - Companies: the same as the other skills, meaning all companies the user can see, or the `company` argument.
8. **Accuracy tests:**
   - Normal Frappe tests (`test_accuracy.py`) that run in CI with the rest.
   - Data is made as Administrator. The independent figure comes from `frappe.db.sql` in the test, and the skills run as a test user with the right role.
   - One case runs as a supervisor to prove money is hidden.
9. **Prompt:** `prompt.py` gets short lines:
   - prefer `global_search` when the user gives a name or number without a type;
   - use `my_day` for "my day / today / എന്റെ ഇന്ന്";
   - use `why_outstanding` for "why still due";
   - repeat refusal reasons plainly.

## What is left to the builder

- The exact wording of the English messages, beyond the patterns above.
- How the panel lays out the basis line. It should be small and grey, under the answer and above the links.
- Which `frappe.utils.global_search` call to use, and the over-fetch factor.
- Test data shapes.
