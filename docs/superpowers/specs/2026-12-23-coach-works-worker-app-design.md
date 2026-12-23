# Coach Works worker and supervisor app (project 2): design

Project 2 of 3. Project 1 (the desk, v2 design `2026-12-19-coach-works-v2-design.md`) prepared the data this app uses. Project 3 is the AI assistant.

## Why

Unicorn Coach Works needs to know **which worker and which supervisor did each piece of work**, so that it can:
- trace QC failures and warranty issues back to the people who did the work (the Worker Quality report);
- know the real labour cost of each job (time logs × the worker's `hourly_cost`, in Job Profitability).

That only works if time is recorded on the shop floor, as the work happens. The labourers have low computer skills, and the desk is too complex for them, so they need a phone page with a few big buttons in Malayalam.

## Users

- **Coach Worker** (labourer): uses only this app, and sees only their own Job Cards.
- **Coach Supervisor**: uses the app on the floor, and the desk where needed. Records time for workers who have no phone (`Employee.supervisor_may_log`).
- Office staff and managers keep using the desk. This app is not for them.

## Goals

1. A worker opens the app, sees their jobs for today, presses **Start** and later **Stop**, picks what they did, and can add a photo and a remark. Nothing more is asked of them.
2. A supervisor records the same thing for any worker in their place (Workstation) who is allowed to be logged by a supervisor.
3. Nothing is lost when the shop's network drops. Actions wait on the phone and are sent when the network is back.
4. No prices, costs or amounts appear anywhere in the app.

## Non-goals (this phase)

- QC checklist on the phone, material issue/return, Change Place, delivery and anything else from the desk. These are phase B and are listed at the end.
- Native Android/iOS apps or app-store publishing.
- Attendance, payroll or leave.
- Any AI features.

## Anti-goals (it has failed even if it works)

- A worker needs help from the office to use it after the first day.
- Time is recorded against the wrong worker, or a worker can record time for someone else.
- A time log can be made to look like it happened earlier or later than it really did, beyond the small offline window.
- Money becomes visible to a worker or supervisor.

## Approaches considered

1. **A separate page inside coach_works, installable to the home screen (PWA)**: **chosen.** It is served by the same site, so there is no separate server or app store. It works on any Android phone with Chrome, and updates ship with a normal deploy.
2. **Frappe's own mobile desk:** works today with no new code, but the desk is far too complex for labourers, and it has no offline support.
3. **A native Android app:** best camera and offline support, but it needs Play Store publishing and a second codebase to update. Too heavy for this need.

## Design

### Where it lives
- Route `/cw`, a website page in coach_works. It serves one small HTML shell, a JS bundle, a CSS bundle, a web app manifest (name "Coach Works", Malayalam short name, icon) and a service worker, so it can be added to the home screen and opens full screen.
- Plain JavaScript and CSS built with Frappe's bundler. No new frontend framework (builder's call within that).
- UI text is in Malayalam, with an English switch in the menu. Labels are short words.
- Big tap targets (at least 48 px), high contrast, readable outdoors.

### Login
- **Phone number + 4-digit PIN.**
  - The phone number is the Employee's `cell_number`.
  - The PIN is the Employee's `app_pin` (an existing Password field), set by the office in the desk.
  - The Employee must have `is_coach_worker` checked, an active status, and a linked User (`user_id`).
- The server checks both, then logs the session in as that User. Wrong attempts are rate-limited per phone number and per IP: after 5 failures in 15 minutes, further tries are refused for 15 minutes with a plain message.
- Supervisors log in the same way, or with their normal desk login. Either works, because `/cw` uses the normal Frappe session.
- The session stays logged in as long as the site's session expiry allows. The office should set a long expiry for these users. "Log out" is in the menu.
- A User without the Coach Worker or Coach Supervisor role gets a plain "This app is for workshop staff" page.

### Worker screen
```
┌──────────────────────┐
│ നമസ്കാരം, രാജു    ☰  │
│ ഇന്നത്തെ ജോലി         │
│ ┌──────────────────┐ │
│ │ KL-07 Food Truck │ │
│ │ Fabrication      │ │
│ │ Fabrication Shed │ │
│ │   [ ▶ തുടങ്ങി ]    │ │
│ └──────────────────┘ │
│ ┌──────────────────┐ │
│ │ KL-11 Hearse Van │ │
│ │ Electrical  ● 1:20│ │
│ │   [ ■ നിർത്തി ]    │ │
│ └──────────────────┘ │
└──────────────────────┘
```
- **The worker picks their own job (decided by the user).** No one assigns work in advance.
  - Each worker has a place: a new Employee custom field `coach_workstation` (Link Workstation), set by the office.
  - The list shows:
    - every open draft Job Card at that Workstation;
    - any other card the worker already has a time log on.
  - Cards with my running log come first, then cards I worked on today, then the rest.
  - The Coach Worker permission rule (services/access.py, the list query and has_permission) is widened to match. A worker may read and write a card at their own Workstation, or one they have a time log on. This also closes the "new document" gap noted in has_permission.
  - A worker with no place set sees only cards they are already on, plus "Ask the office to set your place".
  - A wrong pick is fixed by the supervisor in the desk. The supervisor screen shows today's logs per card, so mistakes are easy to spot.
- Each card shows the vehicle (registration or job title), the operation and the place (Workstation).
- **Start** opens a time log for this worker on this Job Card from the current time. Only one log can be running per worker at a time: starting a second card first stops the running one, after a "stop the other job?" confirmation.
- **Stop** closes the running log and opens a short sheet:
  - **What did you do**: a required dropdown from the operation's `work_done_options`.
  - **Photo**: optional, from the camera. It is resized on the phone to at most 1280 px JPEG before upload and stored as a private file on the Job Card.
  - **Remark**: optional, one line.
- A running log shows a live timer on its card.
- The worker never sees quantities, materials, prices or other workers' logs.

### Supervisor screen
- The same list, for every open Job Card of the jobs where they are the supervisor (`Coach Job.supervisor`), grouped by place.
- On a card, **Log work** opens: worker (only Employees with `supervisor_may_log`), start time, end time, what was done, photo and remark. The saved row gets `logged_by` = the supervisor. The server already enforces this (events.py time-log validation).
- A supervisor can also see who is working right now on each card (the running logs).

### Offline
- Every action (start, stop with its details, supervisor log) is saved first in the phone's storage (IndexedDB), with a unique id and the phone's time. It is then sent to the server.
- When the network is down, the card shows "will send" (സേവ് ചെയ്യും), and the queue is retried when the network returns or the app opens.
- The server treats the id as idempotent: sending the same action twice does not create two logs.
- The server accepts the phone's time only if it is not in the future (2 minutes of slack) and not older than 48 hours. Anything else is refused with a message, and the item stays visible as "not sent" so the supervisor can fix it in the desk.
- Photos queued offline are sent after their action.
- The Job Card list is cached so the app opens offline and shows the last known list.

### Server side
- New whitelisted module `coach_works/worker_app/api.py`:
  - `login(phone, pin)`: allow_guest, POST, rate limited.
  - `my_cards()`
  - `start(job_card, client_id, at)`
  - `stop(job_card, client_id, at, work_done, remark)`
  - `upload_photo(...)`
  - `supervisor_cards()`
  - `log_for(job_card, employee, from_time, to_time, work_done, remark, client_id)`
- All of them run as the logged-in user with normal permissions. No `ignore_permissions` except where the existing desk flow already does the same.
- Time logs go through the Job Card document (save), so ERPNext's own checks and coach_works' existing time-log validation both run.
- The only new data is a small idempotency record: a new DocType **Worker App Action**, holding client_id (unique), user, action, job card, result and time. It is kept for 30 days.
- No money fields are ever read or returned.

### Settled during review (designer's calls)
- **Cards in the app:**
  - Only draft Job Cards (docstatus 0) that are not Completed are shown. A submitted card is finished work and is done in the desk (the existing Finish button). Workers never submit.
- **Start and Stop:**
  - Start follows ERPNext's own pattern: it adds a time-log row with only `from_time` and the employee, and sets the card to Work In Progress. Stop fills `to_time`.
  - The builder confirms in CI that v16 accepts a row with no `to_time`. If it does not, use ERPNext's own Job Card timer methods instead.
- **One running log per worker** is enforced on the server, not only on the phone. When a start arrives while that employee has a running log anywhere, the server closes the old log at the new start time first. Replays are idempotent by client_id.
- **Photo:**
  - It is uploaded as a private File attached to the Job Card, and its URL is set in that time-log row's `photo` field.
  - Offline, the upload follows the stop. The server links it to the row through the stop's client_id.
  - At most one photo per log.
- **Phone clock:**
  - Every send includes the phone's current time. The server computes offset = server now − phone now, and corrects every queued time by that offset before the checks.
  - A wrong phone clock therefore shifts nothing. The 48-hour and 2-minute checks apply to corrected times.
- **Refused actions:**
  - The server keeps them in Worker App Action with result "refused" and a reason.
  - The worker sees "not sent, tell your supervisor" and can dismiss it.
  - The supervisor screen has a "refused" list for their workers, so they can fix those in the desk.
- **PIN security:**
  - 4 digits, because these users find longer PINs hard.
  - 5 failures in 15 minutes per phone or per IP blocks tries for 15 minutes. 10 failures in a day locks the PIN until the office sets a new one.
- **No desk for workers:** a user whose only Coach role is Coach Worker is redirected from `/app` to `/cw`. `hourly_cost` is permlevel 1, and the app's APIs never return it or any money field.
- **What the APIs return:** small projections only (my card, my logs). The app never fetches whole Job Card documents.
  - Known limit: a worker who calls the standard `/api/resource` on a card they are on can still read other workers' rows (names and times, no money). This is the same as today's desk permission and is accepted.
- **Supervisor scope:** cards of jobs where they are `Coach Job.supervisor`, in every company. Company user permissions apply through normal list queries.

## Phase B (later, separate design)

- QC checklist on the phone, with OK/NOT OK points and photos (uses quality.py and the Quality Inspection).
- Issue and return materials (production.py `issue_materials` / `return_materials`).
- Change Place, and Finish.
- Push notifications.

## Constraints

- Frappe 16 and ERPNext 16. No local v16 site, so tests run in GitHub CI.
- No references to AI coding tools in commits, PRs or files. ruff, prettier, eslint and semgrep must pass.
- Works on low-end Android phones with Chrome. iPhone (Safari) should work, but is not the target.
- Must not change how the desk works for office staff.

## Left to the builder

- File layout inside `coach_works/worker_app/`, and the bundle names.
- Exact Malayalam strings. These are to be checked with the office staff before release.
- The icon. A simple placeholder is fine until the user gives one.
