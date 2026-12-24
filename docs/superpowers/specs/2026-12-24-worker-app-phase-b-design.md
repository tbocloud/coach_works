# Coach Works worker app phase B: design

Phase B of project 2, the `/cw` phone app. Phase A is merged as PR #14: login, worker Start/Stop, supervisor Log work, and offline sending. Its design is `2026-12-23-coach-works-worker-app-design.md`, and everything in it still holds unless this document says otherwise.

## Why

Supervisors live on the shop floor, but four of their daily steps still need the desk on a computer:
- issuing and returning materials;
- moving an operation to another place;
- finishing an operation;
- filling the paper QC checklist.

On the floor these get done late, or are typed in at the end of the day from memory. That makes stock, labour and QC records wrong. Phase B puts these steps on the supervisor's phone, as the same few big buttons.

## Users

- **Coach Supervisor**: every phase B action is theirs. Coach Manager and System Manager see the same screens with all cards, as in phase A.
- **Coach Worker**: nothing changes. Workers have no Stock Entry or Quality Inspection rights, and none are added.

## Goals

1. On a card in the supervisor screen, the supervisor can:
   - **Materials**: see what is still to be issued and issue it from the store; see what is in the work store and return the unused part.
   - **Change place**: pick another Workstation for an operation that has not started using materials yet.
   - **Finish**: close the operation, exactly as the desk's Finish button does.
2. A **QC** tab lists the supervisor's jobs that are at the Quality Check stage. The supervisor opens one and marks each checklist point OK or NOT OK, with an optional photo per NOT OK point. They pick the overall result and submit.
3. **Log work** gets the optional photo that phase A left out. The photo works the same way as the worker's Stop photo.
4. Still no prices, costs or amounts anywhere. Material lines show item name, quantity and unit only.

## Non-goals

- Push notifications. They need web-push keys, a subscription store and a sender job, which is a lot of moving parts for a small shop. They are deferred to a later phase; the supervisor screen's refresh is enough for now.
- Making new Job Cards, Work Orders, or starting a job's work (`start_work`). These stay in the desk.
- Worker-side changes.
- Customer acceptance fields on the Quality Inspection (`customer_accepted_by`, `customer_acceptance_date`). They are filled at delivery, in the desk.

## Anti-goals

- Stock moves happen that the supervisor did not mean, for example from a double tap or a resend.
- A supervisor sees a price or cost: item rates, valuation, or amounts on Stock Entries.
- The phone shows a QC result as passed when the server refused it.

## Approaches considered

1. **Online-only phase B actions, calling the existing desk services:** **chosen.**
   - Materials, Change place, Finish and QC submit check live stock and live card state. A queued offline version could fail hours later, after the supervisor has walked away.
   - So these buttons need the network. Without it they show "needs network" (നെറ്റ്‌വർക്ക് വേണം) and do nothing.
   - The app calls thin wrappers over `production.issue_materials`, `return_materials`, `change_wip`, `finish_operation` and `quality.start_qc`. The rules therefore stay in one place.
2. **Queue them offline like phase A.** Rejected. A stock entry refused later for a shortage is worse than a clear "needs network" now. The idempotency for stock moves would also be much harder.
3. **Open the desk form inside the app.** Rejected. The desk forms are what supervisors find too hard on a phone.

QC marking is the exception to online-only: the supervisor can mark points with no network. Marks are kept on the phone until **Save** or **Submit**, and both of those need the network.

## Design

### Supervisor card actions
The phase A card gets a row of three buttons: **Materials**, **Place**, **Finish**. They are hidden where they cannot apply:
- Materials is hidden on subcontracted cards and cards with `skip_material_transfer`.
- Place is hidden once materials are issued, or when the card is subcontracted.
- Finish is hidden on subcontracted cards.

The server re-checks everything and returns the desk's own plain message when it refuses.

**Materials sheet**
- An **Issue** list comes from `issue_rows(card)`: each line has item name, qty still needed and unit. Each line has a number box that starts at the full qty, can be lowered, and has a tick.
  - One **Issue** button sends the ticked lines to `issue_materials(job_card, rows=…)` with the company's default store.
  - A shortage returns the desk's one message listing every short item, shown as is.
- A **Return** list comes from `wip_rows(card)`, with lines in the same style. One **Return** button calls `return_materials`.
- After either, the sheet reloads both lists. The entry name is shown as "Done" with no link (supervisors have no Stock Entry list on the phone).
- Double-tap guard:
  - The button is disabled while the call runs.
  - Each call carries a `client_id`, and the server runs it through phase A's `once()`, so a resend after a dropped connection returns the first result instead of posting twice.
  - `once()` needs the action names `issue`, `return`, `place`, `finish` and `qc_submit` added to Worker App Action's `action` options.

**Place sheet**
- The sheet lists the Workstations of the card's company with the current one marked, and offers the same choices as the desk. The supervisor picks one and taps **Move**.
- The server takes the work store from `production.get_wip(company, workstation)` and calls `change_wip(job_card, workstation, wip)`.
- If that Workstation has no work store set, the sheet says "This place has no work store. Ask the office." and nothing moves.

**Finish**
- A confirm sheet asks "Finish <operation> for <vehicle>?". Then the server calls `finish_operation(job_card)`.
- On success the card leaves the list (it is submitted). If it was the last operation, the job moves to Quality Check, so it appears in the QC tab.

### QC tab
- The list holds jobs with `stage = "Quality Check"` where the user is `Coach Job.supervisor`. Managers see all of them, matching phase A's supervisor scope and company user permissions.
- Each row shows the vehicle and how many points are marked, for example "12 / 40".
- Opening a job:
  - The server calls `quality.start_qc(job)`, which returns the open draft or a new one.
  - The phone gets a projection: points grouped by section (parameter group), each point with its status (blank / OK / NOT OK) and photo URL. No other Quality Inspection fields are sent.
- Marking:
  - Each point has two big buttons, **OK** (green) and **NOT OK** (red). There is also **All OK in this section** for long sections.
  - A NOT OK point shows a camera button for one optional photo, resized on the phone exactly as in phase A.
  - Marks are kept in the phone's storage until sent, so a dropped network or a closed app loses nothing.
- **Save** sends the marks and photos to the draft. It needs the network.
  - Readings are set by row name. Photos go to a new **`photo`** field (Attach Image) on Quality Inspection Reading, as private files attached to the inspection.
- **Submit**:
  - The supervisor picks the result: PASS / FAIL / REWORK REQUIRED.
  - PASS is greyed out while any point is NOT OK or blank, matching `check_result`; blank points are not allowed on submit at all.
  - `qc_approved_by` is set to the supervisor's own Employee.
  - The server saves the marks, then submits. The existing events run unchanged: they set the status, tag NOT OK points with the responsible workers, and on PASS move the job to Ready (on fail they add the job comment).
  - The phone shows the result only from the server's answer.

### Log work photo
- The Log work sheet gets the same optional camera photo as Stop.
- It reuses `attach_photo` keyed on the log's `client_id` (`<client_id>:photo`). The server finds the row through the stored log result, the same way it does for a stop.
- Like phase A, this works offline, because Log work itself is queued.

### Server side
- New module `coach_works/worker_app/supervisor_actions.py`:
  - `card_materials(job_card)`
  - `issue(job_card, rows, client_id)`
  - `return_items(job_card, rows, client_id)`
  - `places(job_card)`
  - `move(job_card, workstation, client_id)`
  - `finish(job_card, client_id)`
- New module `coach_works/worker_app/qc.py`:
  - `qc_jobs()`
  - `open_qc(job)`
  - `save_qc(inspection, marks, client_id)`
  - `submit_qc(inspection, marks, result, client_id)`
  - `attach_qc_photo(inspection, reading)`
- All of them:
  - check `_supervisor()` and run as the user with normal permissions;
  - call the existing services, so the rules live in one place;
  - return only item names, quantities, units, operation, place and point names. No rates or amounts.
- Supervisor scope (phase A rule): a card or job is in scope when its job's supervisor is this Employee, or the user is a manager. The server checks this before any action. Out of scope gives "This job is not yours."
- New custom field: Quality Inspection Reading `photo` (Attach Image).
- Worker App Action `action` options gain `issue`, `return`, `place`, `finish`, `qc_save` and `qc_submit`.

### Text
- All new labels are in Malayalam first, with English as in phase A. They are added to the same strings file and checked with the office staff before release.

## Decisions settled after the builder check (designer's calls)

1. **One client_id per tap.** Every tap of Issue, Return, Move, Finish, Save or Submit makes a new `client_id`. A resend after a dropped connection reuses that same id. `once()` stores a refused result under its id. A shortage refusal therefore never blocks the next tap: the supervisor fixes the stock and taps again, and that tap gets a new id.
2. **Scope:**
   - Card actions use phase A's rule: `Job Card.coach_supervisor` (fetched from the job) is this Employee.
   - QC uses `Coach Job.supervisor`.
   - Coach Manager and System Manager see everything.
   - Company limits come from normal list permissions, as in phase A.
3. **Rights:** Coach Supervisor already has read on Workstation, Employee and the QC template, parameter and group DocTypes. It has read, write, create and submit on Job Card, Stock Entry and Quality Inspection (`setup/roles.py`). No new grants are needed, and nothing runs with `ignore_permissions`.
4. **Place:** the sheet lists every Workstation of the card's company. The server's refusals are shown as is. The Place button is hidden only on subcontracted cards and once `transferred_qty > 0`.
5. **QC marks and photos:**
   - **Marks:** a mark is keyed by the reading row name. If a mark and a desk edit collide, the last write wins.
   - **Photos:** each NOT OK photo is uploaded in its own call, `attach_qc_photo(inspection, reading)`, after Save or Submit has stored the marks. It replaces that reading's `photo`, so a resend does no harm, and it does not go through `once()`.
     - Flipping a point back to OK clears its photo.
     - A photo is kept on the phone until it is uploaded: one per NOT OK point, resized as in phase A.
   - **Submit** is one call: it saves the marks, then submits. If the submit is refused, the marks are still saved. The phone then shows the server's message and keeps the sheet open.
6. **Finish confirm** text: "Finish <operation> for <vehicle>? Running timers on this card will be stopped."
7. **Quantities:**
   - The number boxes keep the server's quantity exactly, with no rounding up, and accept decimals.
   - Return sends item totals, as `wip_rows` merges them.
8. **Freshness:** materials are fetched when the sheet opens (`card_materials`). The card list carries `is_subcontracted`, `skip_material_transfer` and `transferred_qty`, so the buttons can be hidden without an extra call.
9. **Worker App Action options:** `issue`, `return`, `place`, `finish`, `qc_save` and `qc_submit` are added in the DocType JSON. Migrate applies them, so no patch is needed.
10. **QC list counts:** the list never creates drafts. A job with no draft shows "not started". A job with a draft shows "marked / total" from the draft's readings.
11. **Malayalam strings:** checking them with the office staff is a deploy step, not a merge gate. English fallbacks ship.

## Constraints

- Frappe 16 and ERPNext 16. Tests run in GitHub CI only.
- No AI-tool references in commits, PRs or files. ruff, prettier, eslint and semgrep must pass.
- The desk's own buttons keep working exactly as now, and no desk behaviour changes.
- Low-end Android Chrome is the target.

## Left to the builder

- The exact layout of the sheets within the phase A look.
- Module split, and how the JS is split into files.
- Exact Malayalam strings.
