# Coach Works v2 (desk) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace v1 (Coach Work Order) with the estimate → quotation → sales order → manufacturing → QC → delivery → profitability flow, built on standard ERPNext 16 documents with five custom DocTypes.

**Architecture:**
- **Custom DocTypes** live in the existing `Job Work` module: `coach_works/job_work/doctype/`.
- **Business logic** lives in small service modules under `coach_works/services/`, one per stage of the flow. Each one exposes whitelisted functions that the form buttons call.
- **Standard DocTypes** are extended with custom fields created in code (`coach_works/setup/custom_fields.py`, applied in `after_migrate`), and with `doc_events` hooks in `coach_works/events.py`.
- **The job's manufacturing** is one ERPNext Work Order per build (or additional build). The BOM has *Track Semi Finished Goods* on, so each operation has its own Job Card and its own WIP warehouse.

**Tech Stack:** Frappe 16 / ERPNext 16 (Python 3.14, Frappe JS form scripts), india_compliance on the live site, `erpnext.tests.utils.ERPNextTestSuite` for tests.

**Spec:** `docs/superpowers/specs/2026-12-19-coach-works-v2-design.md`

## Global Constraints
- Use the normal Frappe look and normal-size buttons. Give every form one obvious primary button for the next step. Keep ERPNext words (BOM, Work Order, Stock Entry) out of button labels.
- Custom DocTypes: only Build Template, Build Estimate (children Build Estimate Operation, Build Estimate Material, Build Estimate Quote Line), Coach Job (child Coach Job Issue), Customer Vehicle (child Vehicle Registration Log) and Coach Works Settings. Keep Vehicle Type and Work Stage. Remove Coach Work Order, Coach Work Vehicle, Job Work Charge, Job Work Stage Log and Coach Work Settings.
- Spec correction: Track Semi Finished Goods in v16 needs a small BOM per operation (`bom_operation.bom_no`) as well as the main BOM. See ERPNext's `test_job_card.py` around line 1450. The spec's "one BOM" therefore means one main BOM plus one sub-BOM per operation. All of them are generated.
- Item codes:
  - finished good: `BW-<job name>`
  - semi-finished good per operation: `BW-<job name>-OP<n>`
  - additional work: `BW-<job name>-A<n>`
  - All are created under the item group "Coach Works Build" and disabled when the job closes.
- Subcontract service items are named `Subcontract - <Operation>`.
- GST: a quote line whose price includes GST gets rate = `round(price / 1.18, 2)`. Taxes come from the default Sales Taxes and Charges Template, applied the same way as v1's `fill_and_total`.
- Payment Terms Template "Coach Works 60-20-20": 60% advance, 20% equipment within 20 days, 20% on delivery.
- Quotation print terms: 30-day validity, 60% advance, 20% for equipment within 20 days, 40–45 working days.
- QC result mapping: PASS → `status` Accepted. FAIL and REWORK REQUIRED → `status` Rejected. PASS is refused while any reading is NOT OK.
- Roles:
  - Coach Manager: everything, including costs.
  - Coach Office: estimates, quotations, orders, invoices and payments.
  - Coach Supervisor: jobs, Job Cards, materials and QC. No costs or margins.
  - Coach Worker: only their own Job Cards.
  - Cost and margin fields are `permlevel: 1`, readable by Coach Manager and Coach Office only.
- Server code must use `frappe.get_list` (permission-checked) for anything a user reads. `get_all` is allowed only inside a whitelisted function after an explicit `frappe.has_permission` check.
- Never put the demo API token in a file or commit.
- Deploy means merge to `main`, then click Update in the TBO Cloud dashboard. Do not merge until the user approves.

## How to run tests
There is no local v16 site, so tests run on GitHub Actions. Task 1 makes CI install ERPNext version-16.
- If a v16 test site is available: `bench --site <site> run-tests --app coach_works --module <dotted.test.module>`.
- Otherwise push the branch, then run `gh run watch` and `gh run view --log-failed`.
- Every test class subclasses `erpnext.tests.utils.ERPNextTestSuite`. It boots `_Test Company` (abbreviation `_TC`) with "Stores - _TC", "Work In Progress - _TC" and "Finished Goods - _TC", and rolls back after each test.
- Shared builders live in `coach_works/tests/factory.py` (Task 1). Tests never call the demo site.

## Review Focus
1. **A job with only some operations subcontracted and only some materials sent.** Expected: un-sent lines stay in the store. In-house operations still transfer and consume normally. The Work Order can still be completed. Test: `test_partial_material_subcontract` (Task 12).
2. **Issue Materials when stock is short.** Expected: nothing is posted, and the message names each item with the quantity missing. Test: `test_issue_materials_reports_shortage` (Task 10).
3. **Changing an operation's WIP after its materials were issued.** Expected: refused with a plain message. Before issue it is allowed and the Job Card follows. Test: `test_change_wip_only_before_issue` (Task 10).
4. **A Quotation re-accepted after a revision, or a second Accept click.** Expected: one Sales Order per job for the initial work, and a clear message on the second click. Test: `test_accept_twice_is_refused` (Task 8).
5. **A Delivery Note made from the Sales Order list, bypassing the job button, before QC PASS.** Expected: refused in validate. Test: `test_dn_without_qc_pass_is_refused` (Task 15).

---

### Task 1: CI on ERPNext 16 and the test factory

**Files:**
- Modify: `.github/workflows/ci.yml`
- Create: `coach_works/tests/__init__.py`, `coach_works/tests/factory.py`, `coach_works/tests/test_smoke.py`

**Interfaces:**
- Produces, in `coach_works/tests/factory.py`:
  - `make_operation(name: str, workstation: str) -> str`
  - `make_workstation(name: str, warehouse: str, hour_rate: float = 100) -> str`
  - `make_stock_item(code: str, rate: float = 100, qty: float = 0, warehouse: str = "Stores - _TC") -> str` (receipts `qty` at `rate` when qty > 0)
  - `make_customer(name: str = "_Test Coach Customer") -> str`
  - `setup_coach_settings() -> Document` (fills Coach Works Settings for `_Test Company`; filled in by Task 2)

- [ ] **Step 1:** In `ci.yml`, replace the Setup and Install steps:
  - `bench init --frappe-branch version-16 ...`
  - `bench get-app erpnext --branch version-16` before `get-app coach_works`
  - `bench --site test_site install-app erpnext` before coach_works
- [ ] **Step 2:** Write `test_smoke.py::TestSmoke.test_app_installed`, asserting `"coach_works" in frappe.get_installed_apps()` and `frappe.db.exists("Company", "_Test Company")`.
- [ ] **Step 3:** Write the factory functions above. Leave `setup_coach_settings` as `raise NotImplementedError` until Task 2.
- [ ] **Step 4:** Push the branch, then run `gh run watch`. Expected: the Server job passes and `test_app_installed` runs.
- [ ] **Step 5:** Commit: `ci: test on ERPNext 16 with a shared factory`.

### Task 2: Settings, roles, custom fields, and removal of v1

**Files:**
- Create: `coach_works/job_work/doctype/coach_works_settings/` (single)
- Create: `coach_works/setup/__init__.py`, `coach_works/setup/custom_fields.py`, `coach_works/setup/roles.py`
- Create: `coach_works/patches/v2_0/__init__.py`, `coach_works/patches/v2_0/remove_v1.py`
- Modify: `coach_works/install.py`, `coach_works/hooks.py`, `coach_works/patches.txt`, `coach_works/fixtures/role.json`
- Delete: `coach_works/fixtures/custom_field.json`, `coach_works/public/js/quotation.js`, the doctype folders `coach_work_order`, `coach_work_vehicle`, `job_work_charge`, `job_work_stage_log`, `coach_work_settings`, and the three v1 reports (rebuilt in Task 17)
- Test: `coach_works/setup/test_setup.py`

**Interfaces:**
- **Coach Works Settings fields:**
  - `company`
  - `store_warehouses` (Table MultiSelect → Warehouse)
  - `default_store` (Warehouse)
  - `fg_warehouse`
  - `warranty_months` (Int, default 12)
  - `warranty_expense_account` (Link Account)
  - `overhead_percent` (Percent, default 10)
  - `quotation_print_format`
  - `body_work_item_group` (default "Coach Works Build")
- **`coach_works.setup.custom_fields.CUSTOM_FIELDS: dict[str, list[dict]]`** and `apply() -> None`, which calls `frappe.custom.doctype.custom_field.custom_field.create_custom_fields(CUSTOM_FIELDS, update=True)`. It holds every custom field in the spec:
  - `coach_job` (Link Coach Job, read-only, `no_copy` except on Quotation) on Quotation, Sales Order, Delivery Note, Sales Invoice, Payment Entry, Work Order, Job Card, Stock Entry, Purchase Order, Subcontracting Order, Quality Inspection and Project
  - `price_display` (Select: Priced / To Be Supplied / At Actual) on Quotation Item, Sales Order Item and Sales Invoice Item
  - Lead: `vehicle_type` (Link Vehicle Type) and `chassis_model` (Data)
  - Operation: `work_done_options` (Small Text, one per line)
  - Job Card Time Log: `work_done` (Data), `remarks` (Small Text), `photo` (Attach Image), `logged_by` (Link User, read-only)
  - Job Card: `coach_supervisor` (Link Employee, fetched from the job)
  - Employee: `is_coach_worker` (Check), `app_pin` (Password), `supervisor_may_log` (Check), `hourly_cost` (Currency, permlevel 1)
  - Quality Inspection: `overall_result`, `qc_approved_by` (Link Employee), `customer_accepted_by` (Data), `customer_acceptance_date` (Date)
  - Quality Inspection Reading: `responsible_operation` (Link Operation), `responsible_employees` (Small Text, read-only)
  - Quality Inspection Parameter Group: `operation` (Link Operation)
  - Customer Vehicle has no custom fields; it is created in Task 3.
- **`coach_works.setup.roles.ROLES = ["Coach Manager", "Coach Office", "Coach Supervisor", "Coach Worker"]`**
- `install.after_migrate()` calls `sync_roles()`, `custom_fields.apply()`, `sync_work_stages()`, `sync_vehicle_types()`, `sync_item_group()`, `sync_payment_terms()` and `sync_settings()`.
- **Work Stage records**, in order:
  - Enquiry, Estimating, Quoted, Ordered, In Work, Quality Check, Ready, Delivered — job status Open, except Delivered which is Closed
  - Cancelled — job status Cancelled
  - Drop the field `requires_quotation` from Work Stage.

- [ ] **Step 1:** Write the failing tests in `test_setup.py`:
  - `test_custom_fields_exist`: for each (doctype, fieldname) in `CUSTOM_FIELDS`, `frappe.get_meta(dt).has_field(fn)`
  - `test_roles_exist`
  - `test_payment_terms_template`: "Coach Works 60-20-20" has three terms with `invoice_portion` [60, 20, 20]
  - `test_stages_in_order`: the Work Stage names sorted by `sequence` equal the list above
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement the settings DocType, `custom_fields.py`, `roles.py` and the `install.py` syncs. In `hooks.py`:
  - Remove `doctype_js` Quotation and the old `doc_events`.
  - Set fixtures to the Role filter on `ROLES`.
- [ ] **Step 4:** Write `patches/v2_0/remove_v1.py` and register it in `[post_model_sync]`. It:
  - deletes all records of the removed DocTypes, then the DocTypes themselves (`frappe.delete_doc("DocType", …, force=1)`)
  - deletes the Custom Fields named `coach_work_order`
  - gives every holder of Job Work Manager the role Coach Manager, and every holder of Job Work User the role Coach Office, then deletes the old roles
  - uses `frappe.db.exists` checks, so running it twice does nothing
- [ ] **Step 5:** Fill in `factory.setup_coach_settings()`:
  - company `_Test Company`
  - default_store "Stores - _TC"
  - fg_warehouse "Finished Goods - _TC"
  - warranty_expense_account: the first Expense-type account of `_TC`
- [ ] **Step 6:** Run the tests. Expected: PASS.
- [ ] **Step 7:** Commit: `feat: settings, roles and custom fields for v2; remove v1 doctypes`.

### Task 3: Customer Vehicle

**Files:**
- Create: `coach_works/job_work/doctype/customer_vehicle/` (py, js, json, test), `coach_works/job_work/doctype/vehicle_registration_log/`

**Interfaces:**
- **Customer Vehicle:**
  - autoname `CV-.#####`
  - fields: `customer` (reqd), `vehicle_type`, `make_model`, `chassis_no` (unique when set), `engine_no`, `registration_status` (None/Temporary/Permanent, default None), `registration_no` (read-only), `title` (read-only), `registration_log` (Table)
  - `title` is `registration_no` or `chassis_no` or `name`, set in validate
- `CustomerVehicle.update_registration(self, status: str, number: str | None, date: str | None = None) -> None` is whitelisted. It appends to the log, sets the status and number, and saves. It refuses a Permanent status without a number. Status None clears the number.

- [ ] **Step 1:** Write the failing tests:
  - `test_update_registration_logs_each_change`: Temporary "KL-TEMP-1", then Permanent "KL-07-AB-1234" gives 2 log rows, `registration_no == "KL-07-AB-1234"` and `title == "KL-07-AB-1234"`
  - `test_permanent_needs_number`: raises `frappe.ValidationError`
  - `test_title_falls_back_to_chassis`
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement the DocType and the method. The form JS shows an **Update Registration** button that opens a dialog with status, number and date.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: Customer Vehicle with registration history`.

### Task 4: Build Template and the estimate child tables

**Files:**
- Create the doctype folders `build_template`, `build_estimate_operation`, `build_estimate_material` and `build_estimate_quote_line`, plus `build_template/test_build_template.py`.

**Interfaces:**
- **Build Estimate Operation** (child, used by Build Template and Build Estimate):
  - `operation` (reqd), `workstation` (reqd), `planned_hours` (Float), `labour_rate` (Currency, permlevel 1, fetched from `workstation.hour_rate`), `labour_cost` (permlevel 1)
  - `execution` (In-house / Subcontract, default In-house), `supplier`, `subcontract_rate` (permlevel 1)
- **Build Estimate Material:**
  - `operation` (reqd; must be an operation present in the parent), `item_code`, `qty`, `uom`, `rate` (permlevel 1), `amount` (permlevel 1), `send_to_subcontractor` (Check, default 1)
- **Build Estimate Quote Line:**
  - `item_code`, `description`, `qty`, `rate`, `price_includes_gst` (Check), `price_display` (Priced / To Be Supplied / At Actual), `is_body_work` (Check)
  - A parent must have exactly one `is_body_work` line.
- **Build Template:**
  - autoname `field:template_name`
  - fields: `template_name`, `vehicle_type`, `chassis_model`, `standard_price` (Currency), `qc_template` (Link Quality Inspection Template), `operations`, `materials`, `quote_lines`, `disabled`
- `coach_works.services.estimate.validate_lines(doc) -> None` is shared by Template and Estimate. It:
  - checks that each material's operation is in `doc.operations`
  - checks that there is exactly one body-work quote line
  - checks that subcontract rows have a supplier when `doc.doctype == "Build Estimate"`

- [ ] **Step 1:** Write the failing tests: `test_material_operation_must_exist`, `test_one_body_work_line`, `test_template_saves_with_valid_lines`.
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement the DocTypes and `validate_lines`.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: Build Template and estimate line tables`.

### Task 5: Build Estimate

**Files:**
- Create: `coach_works/job_work/doctype/build_estimate/` (py, js, json, test)
- Modify: `coach_works/services/estimate.py`

**Interfaces:**
- **Build Estimate:**
  - autoname `BE-.YYYY.-.####`
  - fields: `coach_job` (reqd), `estimate_type` (Initial / Additional), `build_template`, `status` (Draft / Quoted / Accepted / Rejected, read-only), `reject_reason`, the three tables
  - totals, all permlevel 1: `material_cost`, `labour_cost`, `subcontract_cost`, `overhead_percent`, `overhead_amount`, `total_cost`, `quoted_price` (sum of quote lines at the GST-exclusive rate), `margin`, `margin_percent`
- `estimate.compute_totals(doc) -> None`:
  - `labour_cost` is the sum of planned_hours × labour_rate for In-house rows
  - `subcontract_cost` is the sum of subcontract_rate
  - `overhead_amount = (material + labour + subcontract) × overhead% / 100`
  - `quoted_price` sums `qty × net_rate(line)`, where `net_rate = round(rate / 1.18, 2) if price_includes_gst else rate`
- `estimate.fill_from_template(doc, template: str) -> None` is called in `before_insert` when `build_template` is set and the tables are empty.
- `@frappe.whitelist() estimate.copy_from_job(estimate: str, source_job: str) -> None` copies the latest Accepted estimate of `source_job` into an unsaved draft estimate.
- `estimate.net_rate(line) -> float` is used by Task 7.
- Supervisors have no permission on Build Estimate.

- [ ] **Step 1:** Write the failing tests:
  - `test_totals`: one in-house operation of 10 h at 200; one subcontract at 5000; material 3 × 1000; overhead 10%; one body-work line of 59000 with includes-GST. Expected: labour 2000, subcontract 5000, material 3000, overhead 1000, total_cost 11000, quoted_price 50000.0, margin 39000.
  - `test_fill_from_template`
  - `test_copy_from_job`
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement the DocType. Validate calls `validate_lines` and `compute_totals`. The form JS:
  - shows totals with margin colour-coded
  - has a **Copy from previous job** menu item
  - has the primary button **Make Quotation** (Task 7)
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: Build Estimate with internal costing`.

### Task 6: Coach Job, the hub

**Files:**
- Create: `coach_works/job_work/doctype/coach_job/` (py, js, json, list js, test), `coach_works/job_work/doctype/coach_job_issue/`
- Create: `coach_works/services/stage.py`
- Create: `coach_works/public/js/lead.js` (`doctype_js` for Lead, which adds a **Start Job** button)

**Interfaces:**
- **Coach Job:**
  - not submittable; autoname `CJ-.YYYY.-.#####`; title `<customer> – <vehicle title or what_is_built>`
  - fields:
    - `job_type` (New Build / Job Work / Warranty Service / Paid Rework), `customer`, `lead`
    - `customer_vehicle` (required unless Job Work), `what_is_built` (required for Job Work), `build_template`
    - `supervisor` (Employee), `priority` (Urgent / High / Normal / Low), `promised_date`
    - `stage` (Link Work Stage, read-only), `status` (fetched from the stage's `job_status`)
    - `original_job` (required for Warranty and Paid Rework), `project`, `sales_order`, `fg_item`, `issues` (Table Coach Job Issue)
    - read-only: `advance_received`, `balance_due`, `delivered_on` (Date), and permlevel 1 `estimate_cost`, `actual_cost` (filled by Task 17's report query on refresh)
  - Connections (`get_dashboard_data` in `coach_job_dashboard.py`): Build Estimate, Quotation, Sales Order, Work Order, Job Card, Stock Entry, Quality Inspection, Delivery Note, Sales Invoice, Payment Entry, Purchase Order, Subcontracting Order
- **Coach Job Issue:**
  - `problem_area` (Link Operation), `description`
  - read-only, filled in validate from the original job's Job Cards for that operation: `original_job_card`, `original_workers`, `original_supervisor`, `original_date`, `original_hours`
- `lead.js`: **Start Job** on a Lead calls `@frappe.whitelist() coach_job.make_job_from_lead(lead: str) -> str`. It makes the Customer with ERPNext's `erpnext.crm.doctype.lead.lead.make_customer` when the lead has none, and copies `vehicle_type` and `chassis_model` into a new draft Customer Vehicle.
- `stage.set_stage(job: str | Document, stage: str) -> None` is the only writer of `stage`. Stages move forward automatically from events (Tasks 7–16). A Manager-only **Change Stage** menu item calls `@frappe.whitelist() stage.change_stage(job, stage)`.
- `@frappe.whitelist() coach_job.make_estimate(job: str, estimate_type: str = "Initial") -> str` returns a new Build Estimate name. It sets the stage to Estimating on Initial.
- Warranty: in validate, `original_job` must have a delivered date within `warranty_months`, otherwise `frappe.msgprint` a warning (not a throw).

- [ ] **Step 1:** Write the failing tests:
  - `test_job_work_needs_what_is_built`
  - `test_warranty_needs_original_job`
  - `test_issue_fills_original_workers`: original job → Work Order → Job Card for "Fabrication" with a time log by employee E1 and supervisor S1. A warranty job issue with problem_area "Fabrication" gets `original_workers` containing E1's name and `original_supervisor == S1`.
  - `test_new_job_starts_at_enquiry`
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement. The form JS shows:
  - a stage track headline, as in v1
  - one primary button chosen by stage: Enquiry/Estimating → **Make Estimate**; Ordered → **Start Work**; In Work → **Issue Materials**; Quality Check → **Quality Check**; Ready → **Deliver**; Delivered without an invoice → **Make Invoice**
  - secondary buttons under a "Job" group
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: Coach Job hub with stages and warranty issue tracing`.

### Task 7: Make Quotation and the Unicorn print format

**Files:**
- Create: `coach_works/services/selling.py`, `coach_works/services/items.py`
- Create: `coach_works/job_work/print_format/unicorn_quotation/`
- Test: `coach_works/services/test_selling.py`

**Interfaces:**
- `items.ensure_job_item(job: str, suffix: str = "", item_name: str | None = None) -> str` creates the stock item `BW-<job><suffix>` if it is missing and returns it. Settings:
  - `is_stock_item=1`, `include_item_in_manufacturing=1`
  - group from Settings
  - `stock_uom` "Nos"
  - `valuation_rate` 0
- `@frappe.whitelist() selling.make_quotation(estimate: str) -> str` returns a draft Quotation name.
  - Party is the job's customer; it sets `coach_job`.
  - For each quote line:
    - the body-work line uses `ensure_job_item(job, suffix)`, where suffix is "" for Initial and `-A<n>` for the nth Additional estimate
    - other lines use their own item_code
    - `rate = net_rate(line)`, with `rate = 0` when display is not Priced
    - `price_display` is copied
  - Default taxes are applied (port v1's `fill_and_total`). The estimate status is set to Quoted and the job stage to Quoted.
- The print format shows:
  - "To be supplied" or "Actual" in place of the amount
  - an inclusive amount for includes-GST lines
  - the header, bank details, GSTIN, signatory, and the terms from Global Constraints
- The print format pulls the bank and GSTIN details from the Company. It must not hard-code them.

- [ ] **Step 1:** Write the failing tests:
  - `test_make_quotation_net_rate`: a 59000 includes-GST body line gives a Quotation item rate of 50000.0 and item_code `BW-<job>`
  - `test_to_be_supplied_line_is_zero`
  - `test_second_quotation_reuses_item`: two Make Quotation calls on the same estimate both use `BW-<job>`, and only one Item exists
  - `test_additional_estimate_gets_A1`
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement. On the estimate form the button is **Make Quotation**; it routes to the new Quotation.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: quotation from estimate with GST-inclusive lines and Unicorn print`.

### Task 8: Accept → Sales Order, Project and proforma

**Files:**
- Modify: `coach_works/services/selling.py`, `coach_works/events.py`, `coach_works/hooks.py`
- Create: `coach_works/public/js/quotation.js` (**Accept** / **Reject** buttons on submitted Quotations that carry `coach_job`)
- Create: `coach_works/job_work/print_format/proforma_invoice/` (Sales Order)
- Test: `test_selling.py`

**Interfaces:**
- `@frappe.whitelist() selling.accept_quotation(quotation: str) -> str` returns the Sales Order name.
  - It uses `erpnext.selling.doctype.quotation.quotation.make_sales_order` and sets `payment_terms_template = "Coach Works 60-20-20"`, `delivery_date = job.promised_date or today + 45`, and `coach_job`. Then it inserts and submits.
  - It marks the estimate Accepted and the other Quoted estimates of the same type Rejected ("Another revision accepted").
  - For an **Initial** quotation it refuses with "This job already has an order: <SO>" when `job.sales_order` is set.
  - An **Additional** quotation goes to Task 13.
- `@frappe.whitelist() selling.reject_quotation(quotation: str, reason: str) -> None` sets the estimate to Rejected with the reason.
- `events.sales_order_on_submit(doc, method)`: when `coach_job` is set, it calls `projects.ensure_project(job) -> str` and sets the job's `sales_order`, `project` and stage Ordered. It also sets the SO's `project`.
- `projects.ensure_project(job: str) -> str` (new file `coach_works/services/projects.py`):
  - When the job has an `original_job`, it returns the original job's project.
  - Otherwise, when the job's vehicle has a project on an earlier job, it returns that.
  - Otherwise it creates a Project named after the job title with `coach_job` set.
- `events.payment_entry_on_submit/on_cancel`: recompute `advance_received` and `balance_due` on the job from Payment Entry references to its Sales Order and Sales Invoices.

- [ ] **Step 1:** Write the failing tests:
  - `test_accept_creates_submitted_so_with_terms`
  - `test_accept_twice_is_refused` (Review Focus 4)
  - `test_project_reused_for_same_vehicle`
  - `test_advance_updates_job`: a 60% Payment Entry against the SO gives `advance_received == 0.6 × grand_total`
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement. Register `doctype_js` for Quotation and the SO and PE `doc_events`.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: accept quotation into sales order with project and proforma`.

### Task 9: Start Work (BOMs, Work Order and Job Cards)

**Files:**
- Create: `coach_works/services/production.py`
- Test: `coach_works/services/test_production.py`

**Interfaces:**
- `@frappe.whitelist() production.get_start_plan(job: str, estimate: str | None = None) -> list[dict]` returns one row per estimate operation: `{idx, operation, workstation, wip_warehouse, execution, supplier, subcontract_rate}`. It uses the latest Accepted Initial estimate by default. The dialog edits these rows.
- `@frappe.whitelist() production.start_work(job: str, plan: str | list, store: str, estimate: str | None = None) -> str` returns the Work Order name. In one transaction it:
  1. Creates an SFG item `BW-<job>[-A<n>]-OP<idx>` for every operation except the last, with `item_name` "<Operation> – <job title>".
  2. Creates a sub-BOM per operation: the item is that SFG, or for the last operation the FG; items are that operation's estimate materials plus the previous operation's SFG (qty 1); submitted.
  3. Creates the main BOM for the FG with `with_operations=1` and `track_semi_finished_goods=1`. One operation row per plan row: `finished_good`, `bom_no` (sub-BOM), `workstation`, `wip_warehouse`, `source_warehouse=store`, `fg_warehouse = settings.fg_warehouse if last else wip of the next operation`, `is_subcontracted`, `time_in_mins = planned_hours × 60`, `sequence_id = idx`, `is_final_finished_good` on the last row. Submitted.
  4. Creates the Work Order: qty 1, `sales_order` and `sales_order_item` when present, `project`, `coach_job`, `source_warehouse=store`, `fg_warehouse`. Submitted, so Job Cards are created. Each Job Card gets `coach_job`, `project` and `coach_supervisor`.
  5. Calls `issue_materials` (Task 10) for the first In-house operation.
  6. Calls `subcontract.create_orders` (Task 12) for the Subcontract rows.
  7. Sets the stage to In Work.
- Warranty jobs (no SO) run the same way using their estimate.
- BOMs use `rm_cost_as_per = "Valuation Rate"`. SFG and FG items take their value from the Manufacture entries, so no Item Price is needed.

- [ ] **Step 1:** Write the failing tests:
  - `test_start_work_creates_chain`: 3 operations (Fabrication in WS-A, Electrical in WS-B, Paint in WS-A), each with 1 material in stock. Expected:
    - 2 SFG items
    - a main BOM with `track_semi_finished_goods`
    - a submitted Work Order linked to the SO and project
    - 3 Job Cards whose `wip_warehouse` values match the plan
    - one submitted Material Transfer for Manufacture for Fabrication
    - stage In Work
  - `test_start_work_twice_is_refused` (a job with an open Work Order for the same FG)
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement. The Coach Job form's **Start Work** dialog:
  - is a table of the plan rows with editable workstation, WIP, In-house/Subcontract and supplier
  - has a store select defaulting to `settings.default_store`
  - shows a short sentence above the table: "Check where each job will be done, then press Start."
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: start work builds BOMs, work order and job cards from the estimate`.

### Task 10: Issue Materials, Return Materials, Change WIP and Finish Operation

**Files:**
- Modify: `coach_works/services/production.py`
- Create: `coach_works/public/js/job_card.js` (the same buttons on the Job Card)
- Test: `test_production.py`

**Interfaces:**
- `@frappe.whitelist() production.issue_materials(job_card: str, store: str | None = None, rows: str | list | None = None) -> str`
  - It uses `erpnext.manufacturing.doctype.job_card.job_card.make_stock_entry(job_card)` and overrides `s_warehouse` with the store. `rows` may reduce quantities.
  - **Before** inserting, it checks `get_stock_balance(item, store)` for every row. On a shortage it throws one message listing "<item name>: need X, have Y" per short item, and posts nothing.
  - It submits the entry and returns its name.
- `@frappe.whitelist() production.return_materials(job_card: str, rows: str | list) -> str` makes a Material Transfer from the Job Card's WIP back to the store for the given qty, with `job_card`, `work_order` and `coach_job` set.
- `@frappe.whitelist() production.change_wip(job_card: str, workstation: str | None, wip_warehouse: str) -> None`. It refuses with "Materials are already in <WIP>. Return them first." when `transferred_qty > 0` on the card. Otherwise it sets the card's (and the Work Order operation row's) workstation and `wip_warehouse`.
- `@frappe.whitelist() production.finish_operation(job_card: str) -> str`:
  - It needs at least one time log.
  - It sets `completed_qty` on the last log to `for_quantity` when the total is short, then submits the card.
  - Then `job_card.make_stock_entry_for_semi_fg_item(auto_submit=True)`.
  - When this was the final operation, the stage becomes Quality Check.
  - It returns the manufacture entry name.

- [ ] **Step 1:** Write the failing tests:
  - `test_issue_materials_moves_store_to_wip`: store qty goes down by the BOM qty and WIP qty goes up
  - `test_issue_materials_reports_shortage` (Review Focus 2): the message contains the item name and both numbers, and no Stock Entry exists
  - `test_return_materials`
  - `test_change_wip_only_before_issue` (Review Focus 3)
  - `test_finish_last_operation_moves_to_qc`: finishing all 3 cards leaves FG qty 1 in `fg_warehouse` and stage Quality Check
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement. Coach Job **Issue Materials** opens a dialog listing operations not yet issued, each with its WIP; picking one shows the material rows with qty. Job Card form buttons: **Issue Materials**, **Return Materials**, **Change Place**, **Finish**.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: one-click material issue, return, place change and finish per operation`.

### Task 11: Work logging rules and worker access

**Files:**
- Modify: `coach_works/events.py`, `coach_works/hooks.py`
- Create: `coach_works/services/access.py`
- Test: `coach_works/services/test_access.py`

**Interfaces:**
- `events.job_card_validate(doc, method)`: for each new time log row, `logged_by = session user`.
  - When the row's employee has a `user_id` different from the session user, and the session user holds Coach Supervisor but not Coach Manager, it refuses unless `employee.supervisor_may_log`. The message is "<Worker> logs their own work. Ask the manager to allow supervisor logging for them."
  - `work_done` must be one of the operation's `work_done_options` when that list is set.
- `access.job_card_query(user: str) -> str | None` is registered as `permission_query_conditions["Job Card"]`. For users with only Coach Worker, it returns the cards where their employee is in `tabJob Card Time Log` or in the Job Card `employee` table. `access.job_card_has_permission(doc, ptype, user) -> bool` is the matching rule for single documents.
- Role permissions (DocPerm in JSON plus Custom DocPerm via `setup/roles.py` for standard doctypes). These follow Global Constraints:
  - Coach Worker: read/write Job Card only
  - Coach Supervisor: Coach Job, Job Card, Stock Entry, Quality Inspection, Work Order (read)

- [ ] **Step 1:** Write the failing tests:
  - `test_supervisor_cannot_log_for_self_logging_worker`
  - `test_supervisor_can_log_when_allowed`
  - `test_worker_sees_only_own_cards`
  - `test_work_done_must_be_an_option`
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement and register the hooks.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: worker tagging rules and worker-only job card access`.

### Task 12: Subcontracting

**Files:**
- Create: `coach_works/services/subcontract.py`
- Test: `coach_works/services/test_subcontract.py`

**Interfaces:**
- `subcontract.ensure_service_item(operation: str) -> str` returns `Subcontract - <Operation>`, creating it as a non-stock purchase item (`is_stock_item=0`, `is_purchase_item=1`, `is_sales_item=0`).
- `subcontract.ensure_subcontracting_bom(fg_item: str, service_item: str, bom: str) -> str` creates the standard Subcontracting BOM.
- `subcontract.create_orders(job: str, work_order: str, rows: list[dict]) -> list[str]`. For each subcontracted Job Card:
  - `job_card.make_subcontracting_po(card)`, with supplier and rate from the plan row, `coach_job` and `project`; submit
  - then `erpnext.buying.doctype.purchase_order.purchase_order.make_subcontracting_order(po)`, with `coach_job` set; submit
  - It returns the Subcontracting Order names. A whole-job subcontract is every row Subcontract.
- `@frappe.whitelist() subcontract.send_materials(subcontracting_order: str, rows: str | list | None = None) -> str | None` uses the standard `make_rm_stock_entry`.
  - `rows` lets the user untick or reduce lines.
  - Lines whose estimate material has `send_to_subcontractor = 0` are left out by default.
  - When nothing is left to send, it returns None and posts nothing.
- `@frappe.whitelist() subcontract.receive(subcontracting_order: str) -> str` uses `make_subcontracting_receipt`, which sets `rejected_qty` 0 and submits, then marks the Job Card done the same way as `finish_operation`.

- [ ] **Step 1:** Write the failing tests:
  - `test_whole_job_subcontract`
  - `test_partial_material_subcontract` (Review Focus 1): 2 of 3 materials sent, the third still in the store, and the in-house operation still completes
  - `test_no_material_subcontract`: `send_materials` returns None and the receipt still works
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement. On the Job Card and the Coach Job, subcontracted operations show **Send Materials** and **Received from Subcontractor**.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: subcontract whole job or operations with all, some or no material`.

### Task 13: Additional Work

**Files:**
- Modify: `coach_works/services/selling.py`, `coach_works/services/production.py`
- Test: `coach_works/services/test_additional.py`

**Interfaces:**
- On the Coach Job, **Additional Work** calls `make_estimate(job, "Additional")`. The flow then follows Tasks 5 and 7, which create the `-A<n>` item.
- `selling.accept_quotation` for an Additional quotation calls `erpnext.controllers.accounts_controller.update_child_qty_rate("Sales Order", trans_items, job.sales_order)`. `trans_items` holds the existing rows unchanged plus the new rows: item_code, qty, rate, delivery_date and `price_display`.
- After accepting, `production.start_work(job, plan, store, estimate=<additional>)` builds the second Work Order.
- An additional quotation without a job Sales Order is refused.

- [ ] **Step 1:** Write the failing test `test_additional_work_extends_so_and_adds_work_order`. Expected: the SO now has the `BW-<job>-A1` row and the job has 2 Work Orders, both on the same project.
- [ ] **Step 2:** Run the test. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the test. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: additional estimate extends the order and adds a work order`.

### Task 14: Quality Inspection from the paper checklist

**Files:**
- Create: `coach_works/services/quality.py`, `coach_works/setup/qc_templates.py` (seed data for checklist sections A–J, called from `after_migrate`; it only creates what is missing)
- Modify: `coach_works/events.py`
- Test: `coach_works/services/test_quality.py`

**Interfaces:**
- `qc_templates.SECTIONS: dict[str, tuple[str, list[str]]]` maps a section letter to (group name, parameters), transcribed from the checklist photo. The photo is in the conversation transcript and in the user's paper form; ask the user for a clean copy when the photo is unreadable.
- Templates:
  - "Coach Works Vehicle QC" (A–H)
  - "Coach Works Food Cart QC" (A–H + I)
  - "Coach Works Food Truck QC" (A–H + J)
  - Each parameter group carries its `operation`.
- `@frappe.whitelist() quality.start_qc(job: str) -> str` returns a draft Quality Inspection. It sets:
  - `inspection_type` "In Process"
  - `reference_type` "Job Card", with `reference_name` the final operation's card
  - `item_code` the job FG
  - the template from the job's Build Template `qc_template`, or the default template for the vehicle type
  - `coach_job`
- `events.quality_inspection_validate(doc, method)`:
  - Maps `overall_result` to `status` as in Global Constraints.
  - PASS with any reading Rejected throws "Point <parameter> is NOT OK, so the result cannot be PASS."
  - For each Rejected reading, it sets `responsible_operation` from the parameter group, and `responsible_employees` from that operation's Job Card time logs on this job, plus the supervisor.
- `events.quality_inspection_on_submit`: PASS sets the stage to Ready. FAIL or REWORK keeps Quality Check and adds a comment on the job listing the NOT OK points with names.

- [ ] **Step 1:** Write the failing tests:
  - `test_templates_seeded`
  - `test_pass_with_not_ok_is_refused`
  - `test_not_ok_tags_workers`
  - `test_pass_moves_job_to_ready`
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement. The **Quality Check** button opens the new inspection.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: QC checklist templates with PASS gate and worker tagging`.

### Task 15: Deliver and Make Invoice

**Files:**
- Create: `coach_works/services/delivery.py`
- Modify: `coach_works/events.py`
- Test: `coach_works/services/test_delivery.py`

**Interfaces:**
- `delivery.has_qc_pass(job: str) -> bool`
- `events.delivery_note_validate(doc, method)`: when `coach_job` is set, or any item's `against_sales_order` belongs to a job, and `not has_qc_pass(job)`, it throws "Quality check has not passed for <job title>." `coach_job` is copied from the SO in `before_validate` when it is missing, which covers DNs made from the SO list (Review Focus 5).
- `@frappe.whitelist() delivery.deliver(job: str) -> str` uses `sales_order.make_delivery_note`. It sets the FG items' warehouse to `settings.fg_warehouse`, submits, sets the stage to Delivered and stores `delivered_on` on the job.
- `@frappe.whitelist() delivery.make_invoice(job: str) -> str` uses `sales_order.make_sales_invoice` with `allocate_advances_automatically = 1` and default taxes, and returns a **draft** for the office to check. Port v1's credit-note skip in `sales_invoice_on_submit`.

- [ ] **Step 1:** Write the failing tests:
  - `test_dn_without_qc_pass_is_refused` (Review Focus 5): a DN made by `make_delivery_note(so)` directly
  - `test_deliver_after_pass`: FG stock goes to 0 and the stage is Delivered
  - `test_invoice_allocates_advance`
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: QC-gated delivery and invoice with advances`.

### Task 16: Warranty service write-off

**Files:**
- Create: `coach_works/services/warranty.py`
- Test: `coach_works/services/test_warranty.py`

**Interfaces:**
- `@frappe.whitelist() warranty.close_warranty_job(job: str) -> str`:
  - It needs every Work Order of the job completed.
  - It makes a Material Issue of the job's FG from `fg_warehouse`, with `expense_account = settings.warranty_expense_account`, `project = job.project` (the original's) and `coach_job`, and submits it.
  - It sets the stage to Delivered and disables the job's items.
- On a Warranty job, the Deliver button calls this instead of `deliver`, and there is no Make Invoice.

- [ ] **Step 1:** Write the failing test `test_warranty_cost_lands_on_original_project`. Expected: GL entries on the warranty expense account with `project == original.project`, FG stock 0, and no Sales Invoice.
- [ ] **Step 2:** Run the test. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the test. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: warranty jobs write off to the original project`.

### Task 17: Reports

**Files:**
- Create the script reports `job_profitability`, `worker_quality`, `jobs_in_progress`, `ready_for_delivery` and `vehicle_history` in `coach_works/job_work/report/`
- Test: `coach_works/job_work/report/test_reports.py` (uses `erpnext.tests.utils.execute_script_report` where it fits, otherwise calls `execute(filters)` directly)

**Interfaces:**
- **Job Profitability** (Coach Manager only):
  - filters: from/to date, customer, job type
  - one row per project with these columns:
    - estimate_cost: total_cost of the Accepted estimates of non-warranty jobs
    - material: raw-material outgoing value on Manufacture and Material Issue entries of those jobs. Exclude items in the Coach Works Build group, so SFG passing between operations is not counted twice.
    - labour: Σ time-log hours × `employee.hourly_cost`, or the card's workstation `hour_rate` when that is 0
    - subcontract: net amount of Purchase Invoice items whose PO `is_subcontracted`, plus subcontractor-supplied material value, for the project
    - revenue: Sales Invoice net total for the jobs, with returns netted
    - profit and margin %, computed at delivery
    - warranty_cost: the same material + labour + subcontract on Warranty jobs
    - margin after warranty
- **Worker Quality:**
  - filters: dates, employee, supervisor
  - per employee and as supervisor: jobs, hours, QC NOT OK points (count of readings that list them), warranty issues traced to them (Coach Job Issue rows), and repeat issues by operation (operations with more than one)
- **Jobs In Progress**: open jobs with stage, supervisor, priority, promised date and days late.
- **Ready for Delivery**: jobs at stage Ready, with balance due.
- **Vehicle History**: filter vehicle. Every job, its type, dates, and the workers and supervisor per operation.

- [ ] **Step 1:** Write the failing tests. Build one full job and one warranty job with known amounts (material 3000, 10 h at hourly_cost 150, revenue 50000, warranty material 500). Then:
  - `test_profitability_numbers`: material 3000, labour 1500, margin_at_delivery 45500, after warranty 45000
  - `test_worker_quality_counts_qc_and_warranty`
  - `test_vehicle_history_lists_workers`
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement using `frappe.qb`. Each report's `prepared_report` stays off.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: profitability, worker quality and job reports`.

### Task 18: Dashboard, workspace and sidebar

**Files:**
- Modify: `coach_works/api.py`, `coach_works/job_work/page/coach_works_dashboard/coach_works_dashboard.js`, `scripts/gen_desk.py`, and the generated sidebar, dock and desktop icon JSON
- Test: `coach_works/test_api.py`

**Interfaces:**
- `api.get_dashboard_data() -> dict` returns these keys:
  - `stages`: [{stage, color, count}]
  - `late`: jobs past their promised date
  - `advance_pending`: SOs whose advance is below 60%
  - `to_collect`: unpaid job invoices
  - `this_month`: {delivered, invoiced, received}
  - `margin_this_month`: only for Coach Manager, else None
  - Reads use `get_list` with `limit_page_length=0`.
- The sidebar follows the spec, in this order:
  - Dashboard, Leads, Estimates, Quotations, Jobs, Vehicles, Sales Orders, Invoices, Payments
  - Work section: Work Orders, Job Cards, Material Transfers (Stock Entry filtered to purpose Material Transfer for Manufacture), Subcontracting Orders, Quality Inspections
  - Reports: the five reports
  - Setup: Build Templates, Vehicle Types, Operations, Workstations, QC Templates, Items, Settings
  - Remove `RENAMED`. Regenerate with `python scripts/gen_desk.py`.

- [ ] **Step 1:** Write the failing tests: `test_dashboard_keys` and `test_margin_hidden_for_supervisor`.
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement. The dashboard keeps v1's look; tiles link to filtered lists.
- [ ] **Step 4:** Run the tests, then `python scripts/gen_desk.py`. Expected: tests PASS and the generator prints "wrote …" for the sidebar, dock and icon.
- [ ] **Step 5:** Commit: `feat: v2 dashboard and Coach Works sidebar`.

### Task 19: Demo data, docs and deploy

**Files:**
- Rewrite: `coach_works/demo.py`, `README.md`, `MEMORY.md`

**Interfaces:**
- `demo.load_demo_data()`, System Manager only, idempotent. It creates:
  - 3 workstations, each with its WIP warehouse (Fabrication Shed, Paint Shed, Electrical Bay)
  - 3 store warehouses
  - the operations with `work_done_options`
  - 3 workers and 1 supervisor
  - the Build Templates "Food Truck – Tata Ace", "LED Truck – Veero 10 ft" and "Food Cart 6 ft"
  - one job at each stage, driven through the real service functions above so the data is consistent

- [ ] **Step 1:** Run the whole suite on CI: `gh run watch`. Expected: all tests pass.
- [ ] **Step 2:** Write the demo and docs. README is for office users, in plain words, with the flow and one line per button.
- [ ] **Step 3:** Commit, push the branch, and open a PR against `main` with `gh pr create`. Do **not** merge.
- [ ] **Step 4:** Ask the user to approve the merge. After the merge and the TBO Cloud Update, check the demo through the API with GET calls only:
  - the Coach Works Settings doctype exists
  - the custom field `coach_job` exists on Job Card
  - there are 9 Work Stage records
- [ ] **Step 5:** Run `load_demo_data` on the demo site only after the user says yes, then walk the user through one job end to end.
