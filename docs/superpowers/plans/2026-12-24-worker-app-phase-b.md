# Worker App Phase B Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** In the `/cw` phone app, supervisors can issue and return materials, change place, finish an operation, fill the QC checklist, and add a photo to Log work.

**Architecture:**
- Two new whitelisted modules, `worker_app/supervisor_actions.py` and `worker_app/qc.py`. They are thin wrappers over the existing desk services (`services/production.py`, `services/quality.py`) and are guarded by phase A's `_supervisor()` and a scope check.
- The stock moves and the QC save/submit are online-only calls. Each goes through phase A's `once()` with a fresh client_id per tap.
- The front end adds two plain JS modules that `screens.js` calls.

**Tech Stack:** Frappe/ERPNext v16, Python 3.11+, FrappeTestCase, plain JS bundled by Frappe (`cw.bundle.js`).

**Spec:** `docs/superpowers/specs/2026-12-24-worker-app-phase-b-design.md`. Its section "Decisions settled after the builder check" is binding. The phase A spec `2026-12-23-coach-works-worker-app-design.md` still holds.

## Global Constraints

- **Reads and writes:**
  - Every read and write runs as the session user with normal permissions.
  - Never `ignore_permissions` in the new modules.
  - No raw SQL at runtime. `frappe.db.sql` is allowed only in tests.
- **No money:**
  - No price, rate, valuation, cost or amount is ever returned by a new API or shown in the app.
  - Material lines carry only `item_code`, `item_name`, `qty` and `uom`.
- **Who may call:**
  - Every new API starts with `supervisor._supervisor()`. Workers get "Only a supervisor can do this."
  - Card scope is phase A's `supervisor_cards` rule. For a non-manager the card must have `docstatus == 0`, `company ==` the supervisor Employee's company, and `coach_supervisor ==` their Employee.
  - Managers (`ALL_CARDS_ROLES`) are limited only by company.
  - QC scope: `Coach Job.supervisor ==` their Employee (managers: any), same company.
  - Out of scope raises `frappe.PermissionError` with "This job is not yours."
- **Double taps:**
  - Stock and state changes go through `queue.once(client_id, action, job_card, fn)`.
  - The `action` values are exactly `issue`, `return`, `place`, `finish`, `qc_save`, `qc_submit`. Add them to the Worker App Action `action` Select options (`coach_works/job_work/doctype/worker_app_action/worker_app_action.json`), keeping the existing `start`, `stop`, `log`, `photo`.
  - The phone makes a new client_id per tap. It reuses the id only on a network resend.
- **Desk behaviour:** the desk services are called, never copied. Desk behaviour must not change.
- **Online only:** Materials, Place, Finish, QC Save and QC Submit need the network. Offline, the app shows `strings` key `needs_network` (Malayalam "നെറ്റ്‌വർക്ക് വേണം", English "Needs network") and sends nothing.
- **UI text:**
  - All new UI text goes into `coach_works/public/js/worker_app/strings.js` with Malayalam and English, in the phase A style.
  - Tap targets are at least 48 px.
  - Text is set with `textContent` (the `h()` helper), never `innerHTML`, for server text.
- **Commits:** no mention of AI tools or assistants in commits or files.
- **Branch and tests:** branch `design/worker-app-b`. CI on GitHub is the only test runner.

## Review Focus

1. **Double tap or resend:** a double-tap on Issue, or a resend after a dropped connection, posts one Stock Entry. → Task 1 `test_issue_resend_posts_once`.
2. **Shortage, then retry:** after a shortage refusal, a new tap with a new id can succeed once stock is there. → Task 1 `test_refused_issue_does_not_block_new_tap`.
3. **Out-of-scope supervisor:** another supervisor's card or job gives "This job is not yours." for every action. → Task 1 `test_actions_refuse_other_supervisors_card`, Task 2 `test_qc_refuses_other_supervisors_job`.
4. **No amounts:** material lines never carry an amount key. → Task 1 `test_card_materials_has_no_money_keys`.
5. **PASS with a NOT OK point:** submitting PASS with a NOT OK point is refused, and the marks stay saved on the draft. → Task 2 `test_submit_pass_with_not_ok_is_refused_marks_kept`.

---

### Task 1: Supervisor card actions (server)

**Files:**
- Create:
  - `coach_works/worker_app/supervisor_actions.py`
  - `coach_works/worker_app/test_supervisor_actions.py`
- Modify:
  - `coach_works/job_work/doctype/worker_app_action/worker_app_action.json` (the options in Global Constraints)
  - `coach_works/worker_app/api.py`: `CARD_FIELDS` gains `is_subcontracted`, `skip_material_transfer`, `transferred_qty`. `card_view` returns them as `is_subcontracted`, `skip_material_transfer` and `materials_issued` (bool, `transferred_qty > 0`).

**Interfaces:**
- Produces, in `supervisor_actions.py`:
  - `scoped_card(job_card: str) -> Document`: loads the card and checks scope (Global Constraints). Task 2 reuses the company and role logic through `scope_filters(employee) -> dict`.
  - Whitelisted, POST:
    - `card_materials(job_card) -> {"issue": [ {item_code,item_name,qty,uom} ], "return": [ {item_code,item_name,qty,uom} ]}`. The return lines come from `production.wip_rows` without `job_card_items`.
    - `issue(job_card, rows, client_id, phone_now=None) -> {"entry": name}`. It calls `production.issue_materials(job_card, rows=rows)` (default store) inside `once(client_id, "issue", job_card, ...)`.
    - `return_items(job_card, rows, client_id, phone_now=None) -> {"entry": name}`, via `production.return_materials`, action `return`.
    - `places(job_card) -> {"current": workstation, "places": [ {name, workstation_name} ]}`: Workstations the user can read. If Workstation has a `company` field, filter by the card's company; otherwise list all.
    - `move(job_card, workstation, client_id, phone_now=None) -> {"workstation": ...}`:
      - Takes `wip = production.get_wip(card.company, workstation)`.
      - If `wip` is empty, throws "This place has no work store. Ask the office."
      - Otherwise calls `production.change_wip(job_card, workstation, wip)`. Action `place`.
    - `finish(job_card, client_id, phone_now=None) -> {"entry": name}`, via `production.finish_operation`, action `finish`.
  - `phone_now` is accepted and ignored, as in `log_for`.

- [ ] **Step 1: Write failing tests** in `test_supervisor_actions.py`. Build fixtures the way `worker_app/test_supervisor.py` and `services/test_production.py` do (reuse their helpers by import).
  - `test_card_materials_lists_issue_and_return`
  - `test_card_materials_has_no_money_keys`: no key in any line contains "rate", "amount", "valuation" or "cost".
  - `test_issue_resend_posts_once`: the same client_id twice gives one Stock Entry and the same `entry`.
  - `test_refused_issue_does_not_block_new_tap`: an empty store gives a refusal. After a Material Receipt, a new client_id succeeds.
  - `test_return_items_moves_back`
  - `test_move_sets_workstation_and_wip`
  - `test_move_without_work_store_refused`: the message is exactly "This place has no work store. Ask the office."
  - `test_finish_submits_card`
  - `test_actions_refuse_other_supervisors_card`: every action raises PermissionError "This job is not yours."
  - `test_worker_cannot_call`: "Only a supervisor can do this."
  - `test_card_view_has_material_flags`
- [ ] **Step 2: Implement** until the tests pass. Pre-commit, commit, push, and get CI green.

### Task 2: QC on the phone (server)

**Files:**
- Create:
  - `coach_works/worker_app/qc.py`
  - `coach_works/worker_app/test_qc.py`
- Modify: `coach_works/setup/custom_fields.py`. Add to Quality Inspection Reading: `{"fieldname": "photo", "label": "Photo", "fieldtype": "Attach Image", "insert_after": "responsible_employees"}`.

**Interfaces:**
- Consumes: `supervisor_actions.scope_filters`, `supervisor._supervisor`, `queue.once`, `api._photo_upload`.
- Produces, whitelisted POST:
  - `qc_jobs() -> {"jobs": [ {job, vehicle, inspection|None, marked:int|None, total:int|None} ]}`:
    - Lists Coach Jobs with `stage == "Quality Check"` in scope.
    - `inspection` is the newest draft QI (`coach_job`, `docstatus 0`) or None. It never creates one.
    - `marked` counts readings with status in (Accepted, Rejected). `total` counts all readings.
  - `open_qc(job) -> {"inspection", "job", "vehicle", "sections": [ {"section": group or "", "points": [ {"reading": row name, "point": specification, "status": ""|"OK"|"NOT OK", "photo": url|None} ]} ]}`:
    - Calls `quality.start_qc(job)`.
    - The section is the parameter's `parameter_group`, in reading order.
    - Status maps Accepted to OK and Rejected to NOT OK. Any other value is "".
  - `save_qc(inspection, marks, client_id, phone_now=None) -> {"saved": n}`:
    - `marks` is `[ {reading, status: "OK"|"NOT OK"|""} ]`.
    - Each status is set on that reading (OK to Accepted, NOT OK to Rejected, "" leaves it as is).
    - Flipping to OK clears `photo`.
    - The doc is saved. Action `qc_save`.
  - `submit_qc(inspection, marks, result, client_id, phone_now=None) -> {"status", "result"}`:
    - Applies the marks as in save and refuses any blank point: "Mark every point first."
    - Sets `overall_result = result` and `qc_approved_by =` the supervisor's Employee.
    - It saves first (outside `once` rollback, so the marks survive a refusal), then submits inside `once(client_id, "qc_submit", ...)`.
    - `result` must be one of `PASS`, `FAIL`, `REWORK REQUIRED`.
  - `attach_qc_photo(inspection, reading) -> {"photo": url}`:
    - Uploads through `api._photo_upload()` and stores a private File attached to the Quality Inspection.
    - Sets the reading's `photo` and saves.
    - Refused unless the reading is NOT OK and the inspection is a draft in scope. Not run through `once()`, because a resend just replaces the photo.

- [ ] **Step 1: Write failing tests** in `test_qc.py`. Reuse the fixtures of `services/test_quality.py`.
  - `test_qc_jobs_lists_quality_check_jobs_without_creating_drafts`
  - `test_open_qc_groups_points_by_section`
  - `test_save_qc_sets_statuses_and_clears_photo_on_ok`
  - `test_submit_pass_with_not_ok_is_refused_marks_kept`
  - `test_submit_fail_tags_people_and_sets_approver`
  - `test_submit_pass_moves_job_to_ready`
  - `test_submit_refuses_blank_points`
  - `test_attach_qc_photo_on_not_ok_only`
  - `test_qc_refuses_other_supervisors_job`
  - `test_qc_resend_submit_once`
- [ ] **Step 2: Implement** until the tests pass. Pre-commit, commit, push, and get CI green.

### Task 3: Log work photo (server)

**Files:**
- Modify: `coach_works/worker_app/api.py` (`attach_photo`)
- Test: `coach_works/worker_app/test_supervisor.py`

**Interfaces:**
- `attach_photo(stop_client_id)` also accepts a done `log` action of the same user. The stored result's `log` is the row name, so the same path sets that row's `photo`. The argument name stays the same for the phone.

- [ ] **Step 1: Write failing tests:**
  - `test_log_photo_sets_row_photo`
  - `test_log_photo_of_other_user_refused`
- [ ] **Step 2: Implement.** Pre-commit, commit, push, and get CI green.

### Task 4: Supervisor card actions and Log work photo (phone)

**Files:**
- Create: `coach_works/public/js/worker_app/supervisor_actions.js`
- Modify:
  - `screens.js`: the supervisor card gets the button row, and the log sheet gets a photo.
  - `queue.js`: METHODS gains the Task 1 to 3 methods. Add `callOnline(method, args)`, which refuses at once when offline with `needs_network`, never queues, and keeps one client_id across its own network retries.
  - `strings.js`
  - `coach_works/public/css/cw.bundle.css`
- Test: `coach_works/worker_app/test_page.py`. Add a check that the bundle source contains the new method paths, following that file's existing style.

**Interfaces:**
- Consumes: `card_view` flags `is_subcontracted`, `skip_material_transfer`, `materials_issued`, and the Task 1 APIs.

- [ ] **Step 1: Supervisor card buttons.** Show **Materials**, **Place** and **Finish**.
  - Materials is hidden when `is_subcontracted` or `skip_material_transfer`.
  - Place is hidden when `is_subcontracted` or `materials_issued`.
  - Finish is hidden when `is_subcontracted`.
- [ ] **Step 2: Materials sheet.**
  - Two lists, Issue and Return. Each line shows name, qty and uom, a decimal number box that starts at qty (`step="any"`), and a tick.
  - One button for each list. The button is disabled while its call runs, and each tap gets a fresh client_id.
  - After a call, the sheet reloads `card_materials` and shows `done`.
  - A refusal shows the server text.
- [ ] **Step 3: Place sheet.** A choice list from `places`, with the current place marked, then **Move**.
- [ ] **Step 4: Finish confirm.** The confirm text is the strings key `finish_confirm`:
  - English: "Finish {operation} for {vehicle}? Running timers on this card will be stopped."
  - Malayalam: "{vehicle} — {operation} തീർക്കട്ടെ? ഈ കാർഡിൽ ഓടുന്ന ടൈമറുകൾ നിർത്തും."
  - On success the list reloads.
- [ ] **Step 5: Log work photo.** Add the Stop sheet's optional photo to the Log work sheet. The photo is queued after the log, in the same way as after a stop.
- [ ] **Step 6: Pre-commit (prettier, eslint), commit, push, and get CI green.**

### Task 5: QC tab (phone)

**Files:**
- Create: `coach_works/public/js/worker_app/qc.js`
- Modify: `screens.js` (a tab switch on the supervisor screen: Cards / QC), `store.js` (keep marks and photos per inspection), `queue.js` METHODS, `strings.js`, `cw.bundle.css`
- Test: `coach_works/worker_app/test_page.py` (the method paths are in the bundle)

**Interfaces:**
- Consumes: the Task 2 APIs, `photo.js`, and `queue.callOnline`.

- [ ] **Step 1: QC list.** One row per job showing the vehicle and either "marked / total" or `qc_not_started`.
- [ ] **Step 2: Checklist.**
  - Sections, each with an **All OK** button.
  - Each point has big **OK** (green) and **NOT OK** (red) buttons.
  - A NOT OK point shows a camera button for one photo.
  - Marks and photo blobs are kept in IndexedDB under the inspection name the moment they are tapped, and they survive closing the app.
  - Flipping to OK drops the kept photo.
- [ ] **Step 3: Save.**
  - Calls `save_qc` with every kept mark, then uploads each kept photo with `attach_qc_photo`.
  - Clears the kept data only after every call succeeds.
- [ ] **Step 4: Submit.**
  - The result picker offers PASS / FAIL / REWORK REQUIRED. PASS is disabled while any point is NOT OK or blank.
  - Submit first runs Save (marks + photo uploads, while the inspection is still a draft), then calls `submit_qc`.
  - The result shown is the server's answer.
  - On a refusal the sheet stays open with the server text, and the marks stay kept.
- [ ] **Step 5: Pre-commit, commit, push, and get CI green.**
