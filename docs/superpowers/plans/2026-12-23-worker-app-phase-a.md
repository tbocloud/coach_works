# Worker App, Phase A: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a phone page at `/cw` where a Coach Worker logs in with phone + PIN, picks a job at their place, and presses Start and Stop. A supervisor can log the same work for workers who are allowed it. All of this keeps working offline.

**Architecture:** A new package `coach_works/worker_app/` contains:
- `auth.py`: login and keeping workers out of the desk.
- `queue.py`: idempotency and phone-clock correction.
- `api.py`: the worker API.
- `supervisor.py`: the supervisor API.
- The DocType Worker App Action.

The page itself is a Frappe `www` page with one JS bundle and one CSS bundle, a web app manifest and a service worker. Time logs are always written through `Job Card.save()` as the logged-in user, so ERPNext's checks and the existing `job_card_validate` (events.py) still run.

**Tech Stack:** Frappe 16, ERPNext 16, plain JavaScript (no framework), IndexedDB and a Service Worker.

**Spec:** `docs/superpowers/specs/2026-12-23-coach-works-worker-app-design.md` (phase A only; the "Phase B" section is out of scope)

## Global Constraints

- Everything new lives under `coach_works/worker_app/`, `coach_works/www/` and `coach_works/public/`. The exceptions are the listed edits to `services/access.py`, `setup/custom_fields.py`, `hooks.py` and `setup/roles.py`.
- Every API runs as the logged-in user. Never use `ignore_permissions` on Job Card. The only exception is writing the Worker App Action log record.
- No API in this app returns a price, cost, rate, amount or `hourly_cost`.
- Worker-only user = has Coach Worker and none of Coach Supervisor, Coach Office, Coach Manager or System Manager (the existing `services/access.py::_is_worker_only`).
- PIN: 4 digits, stored in the existing `Employee.app_pin` (Password).
  - 5 failures in 15 minutes per phone, or per IP, blocks further tries for 15 minutes.
  - 10 failures in one day sets `Employee.app_pin_locked = 1` until a new PIN is saved.
- Phone number = `Employee.cell_number`. Compare the last 10 digits after removing everything that is not a digit.
- Phone clock: every send carries `phone_now`. Corrected time = `at + (server_now − phone_now)`. It is refused if it is more than 120 s in the future or more than 48 h in the past.
- Idempotency: each action carries a `client_id` (UUID). The same client_id returns the stored result and never acts twice.
- One running time log per employee across all Job Cards. A start closes the employee's running log at the new start time.
- Only draft (docstatus 0) Job Cards whose status is not Completed are listed or written.
- Worker App Action rows are deleted after 30 days, by the daily scheduler.
- UI is Malayalam by default with an English switch, and tap targets are at least 48 px.
- Repo rules:
  - No references to AI coding tools in commits, PRs or files.
  - ruff, prettier, eslint and Frappe semgrep must pass.
  - Tests use `erpnext.tests.utils.ERPNextTestSuite` and the helpers in `coach_works/tests/factory.py` (`make_ordered_job`, `make_worker`, `setup_coach_settings`). Job Cards come from `services.production.start_work`, as in `services/test_access.py`.
  - No local v16 site exists. Tests run in CI on push. The branch is `feat/worker-app`; Task 0 opens a draft PR so CI runs.

## Review Focus

1. A double-tapped Start, or a queue replayed after a network drop, must create exactly one log. Pinned in Task 2 and Task 3.
2. A phone whose clock is 5 hours wrong must still record the right times. Pinned in Task 2.
3. A worker who starts card B while a log on card A is running (perhaps started by their supervisor) gets A closed at B's start time, not an overlap error. Pinned in Task 3.
4. A Stop that arrives after that log was already closed elsewhere is refused with a plain reason. It must not crash or create a second log. Pinned in Task 3.
5. A worker-only user calling supervisor endpoints, or `log_for`, is refused. Pinned in Task 4.

---

### Task 0: Worker place, wider card access, workers kept out of the desk

**Files:**
- Modify: `coach_works/setup/custom_fields.py`. On Employee, add `coach_workstation` (Link Workstation, label "Workplace", after `supervisor_may_log`) and `app_pin_locked` (Check, read_only, label "App PIN Locked", after `app_pin`).
- Modify: `coach_works/services/access.py`.
- Create: `coach_works/worker_app/__init__.py`, `coach_works/worker_app/auth.py` (only `keep_workers_out_of_desk` in this task).
- Modify: `coach_works/hooks.py` (`before_request`).
- Test: `coach_works/services/test_access.py` (extend), `coach_works/worker_app/test_auth.py`.

**Interfaces:**
- Produces:
  - `access.worker_place(user: str) -> str | None`: the `coach_workstation` of the user's Employee.
  - `access.job_card_query` and `access.job_card_has_permission`: a worker-only user now gets cards where (they have a time-log or employee row) OR (`workstation` = their place AND docstatus = 0).
  - `auth.keep_workers_out_of_desk() -> None` (a before_request hook).

- [ ] **Step 1: Failing tests in test_access.py.**
  - `test_worker_sees_open_cards_at_their_place`: set the worker's `coach_workstation` to the first card's workstation. `frappe.get_list("Job Card")` as the worker includes that card, and `frappe.has_permission("Job Card", "write", card)` is True.
  - `test_worker_without_place_sees_only_own_cards`: the list is empty before any log.
  - `test_submitted_card_at_place_is_not_visible`: set docstatus = 1 with db.set_value. The card is absent from the list.
- [ ] **Step 2: Failing tests in test_auth.py.** These call `keep_workers_out_of_desk` with `frappe.local.request` patched to the path `/app/job-card`:
  - As a worker-only user it raises `frappe.Redirect`, and `frappe.local.flags.redirect_location == "/cw"`.
  - As a supervisor it returns None.
  - Path `/cw` as a worker returns None.
- [ ] **Step 3: Implement.** Keep the existing "has a row" rule. Replace the `doc.is_new()` open door with the place rule: a new card is allowed only when its workstation is the worker's place. `before_request = ["coach_works.worker_app.auth.keep_workers_out_of_desk"]`.
- [ ] **Step 4: Lint.** Run pre-commit and semgrep, then push to `feat/worker-app`.
- [ ] **Step 5: Open a draft PR**, titled "Worker app (phase A) — WIP, do not merge". CI must be green on the head.
- [ ] **Step 6: Commit.** Use small commits, for example `feat(worker-app): workplace field and card access by place`.

### Task 1: Phone + PIN login

**Files:**
- Modify: `coach_works/worker_app/auth.py`, `coach_works/hooks.py` (doc_events Employee `validate`).
- Test: `coach_works/worker_app/test_auth.py`.

**Interfaces:**
- Consumes: the Task 0 fields.
- Produces:
  - `auth.login(phone: str, pin: str) -> dict`: `@frappe.whitelist(allow_guest=True, methods=["POST"])`. Returns `{"ok": True, "role": "worker" | "supervisor", "name": employee_name}`. On failure it throws `frappe.AuthenticationError` with one of the messages below.
  - `auth.app_role(user: str) -> str | None`: "worker" for a worker-only user; "supervisor" for a user with Coach Supervisor, Coach Manager or System Manager and a linked Employee; otherwise None.
  - `auth.employee_of(user: str) -> str | None`.
  - `auth.reset_lock_on_new_pin(doc, method=None)`: an Employee validate hook. When `app_pin` is set to a new value, it sets `app_pin_locked = 0` and clears that phone's fail counters.

Exact failure messages (use `_()`):
- "Wrong phone number or PIN."
- "Too many wrong tries. Try again after 15 minutes."
- "This PIN is locked. Ask the office for a new PIN."
- "This app is for workshop staff."

- [ ] **Step 1: Failing tests.**
  - `test_login_ok`: create an Employee with cell_number "+91 98470 12345", app_pin "4321", a user and is_coach_worker 1. `login("9847012345", "4321")` returns ok, role "worker", and `frappe.session.user` is the worker.
  - `test_wrong_pin`: raises with "Wrong phone number or PIN.".
  - `test_inactive_employee_refused`: status Left gives the same message.
  - `test_five_failures_block`: after 5 wrong tries, the 6th try with the right PIN says "Too many wrong tries…".
  - `test_ten_failures_lock`: clear the 15-minute counter between tries to simulate time passing. After 10 failures in the day, `app_pin_locked == 1`, and the right PIN says "This PIN is locked…".
  - `test_new_pin_unlocks`: save a new app_pin on the Employee. `app_pin_locked == 0` and login works.
  - `test_no_coach_role`: an Employee whose user has no Coach role gets "This app is for workshop staff.".
- [ ] **Step 2: Implement.**
  - Counters live in `frappe.cache` with expiry: `cw:fail:phone:<last10>` and `cw:fail:ip:<ip>` for 900 s, and `cw:faild:<last10>:<date>` for 86400 s.
  - The PIN check uses `get_decrypted_password("Employee", name, "app_pin", raise_exception=False)` and a constant-time compare (`hmac.compare_digest`).
  - On success call `frappe.local.login_manager.login_as(user)`.
- [ ] **Step 3: CI green, then commit.**

### Task 2: Worker App Action, idempotency and clock correction

**Files:**
- Create: DocType `Worker App Action` in module "Job Work" (`coach_works/job_work/doctype/worker_app_action/`).
  - `autoname: field:client_id`.
  - Fields:
    - client_id (Data, unique)
    - user (Link User)
    - employee (Link Employee)
    - action (Select: start, stop, log, photo)
    - job_card (Link Job Card)
    - status (Select: done, refused)
    - reason (Small Text)
    - result (Code, JSON)
  - Permissions: System Manager and Coach Manager full; Coach Supervisor read. Not submittable. Track changes off.
- Create: `coach_works/worker_app/queue.py`.
- Modify: `hooks.py` scheduler daily `coach_works.worker_app.queue.delete_old_actions`. Modify: `setup/roles.py` only if role permissions are synced there for new DocTypes.
- Test: `coach_works/worker_app/test_queue.py`.

**Interfaces:**
- Produces:
  - `queue.corrected(at: str, phone_now: str) -> datetime`. It throws `frappe.ValidationError` with "The phone time is wrong. Ask your supervisor." when the corrected time is more than 120 s in the future or more than 48 h in the past.
  - `queue.once(client_id: str, action: str, job_card: str | None, fn: Callable[[], dict]) -> dict`:
    - If the client_id exists for this user, it returns the stored result.
    - If it exists for another user, it throws PermissionError.
    - Otherwise it runs `fn()`. On success it stores status done and the result, and returns `{"ok": True, **result}`.
    - On `frappe.ValidationError` (which includes PermissionError) it rolls back fn's changes to a savepoint, stores status refused with the message as reason, and returns `{"ok": False, "refused": True, "reason": msg}`.
  - `queue.delete_old_actions() -> None` removes rows whose `creation` is older than 30 days.

- [ ] **Step 1: Failing tests.**
  - `test_corrected_shifts_by_offset`: the phone is 5 h behind (`phone_now = now − 5h`, `at = now − 5h − 10min`), so the result is about now − 10 min, within 2 s.
  - `test_corrected_refuses_future` and `test_corrected_refuses_too_old`: a corrected time of now + 10 min, and one of now − 49 h.
  - `test_once_runs_once`: call twice with the same id. fn's counter is 1 and the results are equal.
  - `test_once_refusal_is_stored_and_rolled_back`: fn inserts a ToDo and then throws. There is no ToDo, the row status is refused, and `result["refused"]` is True.
  - `test_once_other_users_id_refused`.
  - `test_delete_old_actions`: back-date one row by 31 days; only that row goes.
- [ ] **Step 2: Implement.** Use `frappe.db.savepoint` / `rollback(save_point=…)` around fn. Insert the log row with `ignore_permissions=True`; this is allowed by the Global Constraints.
- [ ] **Step 3: CI green, then commit.**

### Task 3: Worker API

**Files:**
- Create: `coach_works/worker_app/api.py`.
- Test: `coach_works/worker_app/test_api.py`.

**Interfaces:**
- Consumes: `queue.once`, `queue.corrected`, `auth.employee_of`, `auth.app_role`, and `access.worker_place`.
- Produces. Every function is `@frappe.whitelist(methods=["POST"])` and refuses users with `app_role(user) is None`:
  - `my_cards() -> dict`, returning `{"employee": str, "name": str, "place": str | None, "cards": list[CardView]}`. CardView is `{"job_card", "job", "vehicle", "operation", "workstation", "running_since": str | None, "minutes_today": int, "work_done_options": list[str]}`. Order: running first, then cards with time today, then by `modified` descending. Get it with `frappe.get_list("Job Card", …)` as the user, filtered to docstatus 0 and status != "Completed". `vehicle` is the Coach Job's vehicle registration, or its title when there is none.
  - `running_log(employee: str) -> tuple[str, str] | None`: (job_card, time-log row name) of the employee's log with `from_time` set and `to_time` empty, on a draft card.
  - `start(job_card: str, client_id: str, at: str, phone_now: str) -> dict` returns `{"ok": True, "stopped": str | None}`:
    - It closes any running log of this employee at the corrected `at`.
    - It then appends `{"employee", "from_time": corrected at, "completed_qty": 0}` and saves.
    - The card's status must become "Work In Progress". Set it if ERPNext does not.
  - `stop(job_card: str, client_id: str, at: str, phone_now: str, work_done: str, remark: str | None = None) -> dict` returns `{"ok": True, "log": row_name}`. It sets `to_time`, `work_done` and `remarks` on this employee's running row on this card. With no running row it is refused with "This job was already stopped.".
  - `attach_photo(stop_client_id: str) -> dict`:
    - The file is in `frappe.request.files["file"]`, at most 2 MB, image only.
    - It is saved as a private File attached to the Job Card, and that row's `photo` is set to the file URL.
    - The row is found through the Worker App Action of `stop_client_id`, whose result holds `log`.
    - It goes through `once()` with client_id `stop_client_id + ":photo"`.

- [ ] **Step 1: Failing tests.** Use setUp like test_access.py, with the worker's place = the first card's workstation.
  - `test_my_cards_lists_place_cards_without_money`: the card is present, and no key in the JSON response contains rate, cost, amount, price or hourly.
  - `test_start_creates_running_log`: one row with no to_time, and status "Work In Progress".
  - `test_start_twice_same_client_id_one_log`.
  - `test_start_other_card_closes_running`: start A, then start B at +30 min. A's row has to_time equal to B's from_time, and the response has `"stopped": A`.
  - `test_running_log_started_by_supervisor_is_closed`: the supervisor (with may_log on the worker) logs an open row for the worker on A. The worker starts B, and A is closed.
  - `test_stop_sets_details`: work_done comes from the operation's options. Check to_time, work_done and remarks.
  - `test_stop_without_running_refused`: `ok False`, reason "This job was already stopped.".
  - `test_stop_bad_work_done_refused`: the existing validation message, stored as refused.
  - `test_attach_photo_sets_row_photo`: post a small PNG through a patched `frappe.request`. The row photo starts with "/private/files/".
  - `test_non_app_user_refused`: PermissionError.
- [ ] **Step 2: Implement.** Confirm in CI that v16 accepts a time-log row with no to_time. If it does not, use ERPNext's Job Card timer methods instead, and record that in the report.
- [ ] **Step 3: CI green, then commit.**

### Task 4: Supervisor API

**Files:**
- Create: `coach_works/worker_app/supervisor.py`.
- Test: `coach_works/worker_app/test_supervisor.py`.

**Interfaces:**
- Consumes: Task 2 and Task 3 (`running_log`, CardView building, `once`, `corrected`).
- Produces. Every function is `@frappe.whitelist(methods=["POST"])` and refuses unless `app_role(user) == "supervisor"`:
  - `supervisor_cards() -> dict` returns `{"places": [{"workstation": str, "cards": [CardView + {"running": [{"employee", "employee_name", "since"}], "today": [{"employee_name", "from_time", "to_time", "work_done", "logged_by"}]}]}], "workers": [{"employee", "employee_name"}], "refused": [{"client_id", "employee_name", "action", "job_card", "reason", "creation"}]}`.
    - Cards: draft and not Completed, with `Job Card.coach_supervisor` = the supervisor's Employee. For System Manager or Coach Manager: all such cards.
    - Workers: active Employees with is_coach_worker = 1 and supervisor_may_log = 1.
    - Refused: Worker App Action rows with status refused in the last 7 days, on those cards.
  - `log_for(job_card: str, employee: str, from_time: str, to_time: str, work_done: str, client_id: str, phone_now: str, remark: str | None = None) -> dict` returns `{"ok": True, "log": row_name}`. Both times are corrected, and from < to is required ("End time must be after start time."). The row is saved through Job Card, so the existing `_check_may_log` decides who may be logged.

- [ ] **Step 1: Failing tests.**
  - `test_supervisor_sees_own_job_cards_by_place`.
  - `test_running_and_today_shown`.
  - `test_log_for_allowed_worker`: the row's logged_by is the supervisor.
  - `test_log_for_not_allowed_worker_refused`: the existing may_log message, `ok False`.
  - `test_worker_cannot_call_supervisor_api`: both endpoints raise PermissionError for a worker-only user.
  - `test_refused_list_shows_worker_refusals`.
  - `test_end_before_start_refused`.
- [ ] **Step 2: Implement.**
- [ ] **Step 3: CI green, then commit.**

### Task 5: The `/cw` page (PWA)

**Files:**
- Create: `coach_works/www/cw.html` and `coach_works/www/cw.py`.
  - get_context sets `no_cache = 1`, the app role, and `csrf_token` when logged in.
  - It renders the shell, and includes `cw.bundle.js` and `cw.bundle.css`.
- Create: the manifest and service worker, served so that the worker's scope covers `/cw`. For example `coach_works/www/cw-sw.js` and `coach_works/www/cw.webmanifest`, registered with `scope: "/cw"`.
  - Manifest: name "Coach Works", short_name "CW", start_url "/cw", display "standalone", a placeholder icon of 192 and 512 px under `public/images/`.
- Create: `coach_works/public/js/cw.bundle.js`, which imports the modules in `coach_works/public/js/worker_app/`:
  - `strings.js`: ml and en text, with the language kept in localStorage.
  - `store.js`: IndexedDB for the queue and the cached card list.
  - `queue.js`: `enqueue(method, args, photoBlob?)` and `flush()`.
  - `photo.js`: resize to at most 1280 px, JPEG quality 0.7.
  - `screens.js`: the login, worker and supervisor screens.
- Create: `coach_works/public/css/cw.bundle.css`.
- Test: `coach_works/worker_app/test_page.py`.

**Interfaces:**
- Consumes: Tasks 1, 3 and 4. Use the exact method paths `coach_works.worker_app.auth.login`, `coach_works.worker_app.api.*` and `coach_works.worker_app.supervisor.*`.
- Behaviour (from the spec):
  - **Login:** phone and PIN fields, number keypad (`inputmode="numeric"`), and the server's message shown as-is.
  - **Worker list:** card tiles with Start or Stop and a live timer on the running one. A Start on another card asks "Stop the other job?" first.
  - **Stop sheet:** the work-done dropdown (required), an optional camera photo (`<input type=file accept=image/* capture=environment>`), and an optional remark.
  - **Supervisor:** cards by place showing who is running and today's logs, a "Log work" form, and a refused list.
  - **Offline:**
    - Every action goes to the queue first with `client_id = crypto.randomUUID()` and `at = new Date().toISOString()`.
    - `flush()` sends `phone_now` at send time, in order. A photo is sent after its stop.
    - The banner shows "will send" or "not sent" states, and a refused item shows its reason with a Dismiss button.
    - The card list is cached for offline opening.
  - The menu has the language switch and Log out (`/api/method/logout`, then reload).
- [ ] **Step 1: Failing tests (Python).**
  - `test_cw_renders_login_for_guest`: `frappe.website.serve.get_response("/cw")` as Guest returns status 200, and the HTML contains `cw.bundle.js`.
  - `test_cw_renders_for_worker`.
  - `test_manifest_served`: start_url is "/cw".
- [ ] **Step 2: Implement.** Run prettier and eslint, and `bench build --app coach_works` if available. Otherwise rely on CI's build step.
- [ ] **Step 3: Manual check list** in the report. The controller runs it on the demo after deploy:
  - Install to the home screen.
  - Log in.
  - Start, then Stop with a photo.
  - Switch to airplane mode, do Start and Stop, then go back online so the queue sends.
  - As a supervisor, log work for a worker.
  - Check the Malayalam text.
- [ ] **Step 4: CI green, then commit.**
