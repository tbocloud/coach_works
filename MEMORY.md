# coach_works

Frappe 16 app for Unicorn Coach Works (India), v2: estimate → quotation → sales order → manufacturing (Work Order and Job Cards) → QC → delivery → invoice and profitability. It is built on standard ERPNext 16 documents with a few custom DocTypes. Spec: `docs/superpowers/specs/2026-12-19-coach-works-v2-design.md`.

## Stack
- Frappe / ERPNext 16, with hrms and india_compliance on the demo site
- The local bench `/Users/sammishthundiyil/frappe-bench-tbo` runs Frappe **15**, which has no `Sidebar` or `Dock`. Use `~/frappe-bench-16` to read v16 source.
- Demo site `https://coachworks-demo.tbocloud.in`: company `Unicorn Coach Works` (abbr `UCW`), INR

## Deploy
- The app is installed on the demo site from `tbocloud/coach_works`, branch `main`.
- To deploy: push to `main`, then click **Update** on the site in the TBO Cloud dashboard. That runs migrate.
- There is no REST deployment anymore. The old `deploy_remote.py` and seed scripts are gone.

## Desk layout (Frappe 16.5x)
- One sidebar, `Coach Works` (module `Job Work`), with Dashboard first. Regenerate it with `python3 scripts/gen_desk.py`; its `SPEC` is the source of truth for the sidebar, dock and desktop tile.
- A sidebar title may not be another module's name. That is why the empty `Coach Works` module was removed.
- Migrate reaps orphaned standard Workspaces, Sidebars, Dashboards, Pages and Reports, and orphaned DocTypes. It does not reap Dashboard Charts or Number Cards.
- An app's sidebar JSON is imported with `ignore_validate`, so title rules are not enforced at import.

## Domain model (v2)
- Custom DocTypes in module `Job Work`:
  - **Coach Job** (with Coach Job Issue): the record every document of a build links to.
  - **Build Estimate** (Operation, Material and Quote Line children) and **Build Template** (the same tables).
  - **Customer Vehicle** (with Vehicle Registration Log), **Work Stage**, **Vehicle Type** and the single **Coach Works Settings**.
  - The v1 doctypes (Coach Work Order and friends) are removed.
- Standard documents carry a read-only `coach_job` link (custom field). They are Quotation, Sales Order, Work Order, Job Card, Stock Entry, Quality Inspection, Delivery Note, Sales Invoice and Payment Entry.
  - All custom fields are declared in `setup/custom_fields.py` and applied in `after_migrate`.
- Logic lives in `coach_works/services/`, one module per step: `estimate`, `selling`, `production`, `subcontract`, `quality`, `delivery`, `warranty`, `stage`, `projects` and `items`. Form buttons call their whitelisted functions, and `events.py` holds the `doc_events`.
- Stages: Enquiry, Estimating, Quoted, Ordered, In Work, Quality Check, Ready, Delivered and Cancelled.
  - Only `stage.set_stage` and `advance_stage` write `Coach Job.stage`. `advance_stage` never moves a job back.
  - A Coach Manager corrects a stage with `change_stage`.
- Items:
  - `BW-<job>` is the build, `BW-<job>-OP<n>` the output of each step, and `BW-<job>-A<n>` additional work.
  - They live in item group "Coach Works Build". Only closing a warranty job disables them (`warranty.close_warranty_job`); a normal delivered job keeps them enabled.
  - Subcontract service items are named `Subcontract - <Operation>`.
- Manufacturing:
  - One Work Order per build, with Track Semi Finished Goods.
  - There is one main BOM plus one small BOM per operation (ERPNext 16 needs `bom_operation.bom_no`).
  - Each Job Card has its own WIP: the workstation's warehouse.
- Selling:
  - A price that includes GST is entered as `round(price / 1.18, 2)`, and taxes come from the default template.
  - Orders use the payment terms "Coach Works 60-20-20".
  - An Additional estimate is added to the job's order with Update Items.
- QC: the paper checklist is a Quality Inspection Template (`setup/qc_templates.py`, sections A–J).
  - PASS sets status Accepted, and FAIL or REWORK REQUIRED set Rejected.
  - PASS is refused while any point is NOT OK.
  - REWORK REQUIRED makes a corrective Job Card per operation with NOT OK points (`services/rework.py`) and sets the stage to In Work. The last one finished brings back Quality Check. FAIL only leaves a comment.
  - A Delivery Note (or an invoice that updates stock) is refused without a current PASS.
- Roles (`setup/roles.py`):
  - Coach Manager has everything.
  - Coach Office has estimates, quotations, orders, invoices and payments.
  - Coach Supervisor has jobs, Job Cards, materials and QC, but no costs.
  - Coach Worker has only their own Job Cards.
  - Cost and margin fields are permlevel 1.
- Reads shown to users use `frappe.get_list`. `get_all` is used only after an explicit permission check, or for internal gates.

## Key rulings (from the v2 build ledger)
- R1/R7/R8/R18: CI runs on every branch push. Tests run on GitHub Actions only (there is no local v16 site). Pushes need the user's OK, and commits use plain commit messages.
- R2: the `coach_job` link fields were added together with the Coach Job DocType.
- R3: v1 `fill_and_total` was ported to `services/taxes.py`.
- R4: v1 code was stripped as the v1 doctypes were removed. The stubs (dashboard, demo) were refilled later.
- R5: `issue_materials` came first in a basic form. `subcontract.create_orders` was a stub until the subcontract task.
- R6: the QC template is the Build Template's `qc_template`, else "Coach Works Food Cart QC" for Job Work, else "Coach Works Vehicle QC".
- R9: the body-work line and subcontract suppliers are not checked on a draft save. They are enforced at Make Quotation and at Start Work.
- R10: Coach Job was built before Build Estimate (link order).
- R11: Make Estimate reopens the job's open Initial draft and never makes a second one.
- R12: the quotation print footer comes from the Quotation's own totals. `-A<n>` follows the highest existing item code.
- R13: a step whose only input is the previous step's output skips the material transfer and backflushes from its WIP.
- R14 (open with the user): the first operation must have materials, because ERPNext 16 needs inputs on step 1.
- R15: the Job Card mixin (`overrides/manufacturing.py`) counts transferred quantity net of returns. There is no site-wide excess-transfer setting.
- R16: for subcontracting, the mappers alone run as Administrator in a scoped helper after the Coach checks. Supervisors never see PO rates.
- R17: unsent subcontract materials become supplier-sourced on the job's own sub-BOM. The backflush mode is checked at Start Work and never changed automatically.
- Other rulings:
  - A submitted QI is final. The latest submitted QI after the job last entered Quality Check decides.
  - The invoice keeps ERPNext's "include unallocated advances" default.
  - A warranty write-off needs perpetual inventory and is refused without it.
- Frappe 16 `get_list` / `get_all` `order_by` takes plain fields only (`"creation desc"`), never SQL expressions.

## Gotchas
- `india_compliance` enforces GSTIN check digits and a mandatory HSN/SAC code on sales Items.
- Never hand-write GL or Stock Ledger entries. Post through the standard documents.
- HRMS 16 resolves holidays through a submitted `Holiday List Assignment`.
- `ERPNextTestSuite` boots `_Test Company` (`_TC`) and rolls back after each test. Shared builders are in `coach_works/tests/factory.py`.

## Demo data
- `coach_works.demo.load_demo_data` is for System Managers only.
  - Run it with `bench --site <site> execute coach_works.demo.load_demo_data`: over the web it may time out.
  - If a run stops half way, delete the half-built demo job and run it again.
  - It runs on the Coach Works Settings company, else the default company.
  - A user other than Administrator needs create rights on every document it makes. It refuses up front otherwise.
- It makes what is missing:
  - stores, 3 workstations with WIP warehouses, the 7 QC operations with work-done options and materials
  - 3 workers and a supervisor with an hourly cost
  - 3 Build Templates and one Material Receipt
  - one job per stage, driven through the real services
- A job is found again by customer name plus job type, so a re-run adds nothing.
- The warranty job is skipped, with a note, when perpetual inventory is off.
- A warranty job needs, on the company: `enable_perpetual_inventory`, `default_inventory_account`, `stock_adjustment_account` and `default_operating_cost_account`; and in Coach Works Settings: `warranty_expense_account`.
- Customers end in "(Demo)" and vehicle numbers look like `KL-07-DEMO-1002`.
