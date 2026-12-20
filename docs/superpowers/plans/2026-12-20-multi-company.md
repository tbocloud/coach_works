# Coach Works Multi-Company Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Put a Company on the Coach Job. Make every document made from a job use that company, with stores, warehouses and accounts taken from per-company settings rows.

**Architecture:**
- One helper module, `coach_works/services/company.py`, resolves a job's company settings and WIP stores.
- Every service that today reads `Coach Works Settings.company` or its store fields switches to that helper with the job's company.
- A patch moves existing data across.

**Tech Stack:** Frappe 16 / ERPNext 16, Python, desk JS.

**Spec:** `docs/superpowers/specs/2026-12-20-coach-works-multi-company-design.md`

## Global Constraints

- **Coach Job `company`:** Link Company, `reqd: 1`, read-only once `sales_order` is set (`read_only_depends_on: eval:doc.sales_order`, plus a server check in `validate`).
- **Unchanged and shared across companies:** Build Template, Vehicle Type, Customer Vehicle, the naming series.
- **Messages (exact text):**
  - "Set the stores for {0} in Coach Works Settings."
  - "Set the work store of {0} for {1} in Coach Works Settings."
- **Fallback:** a company with no Company Stores row falls back to the old single fields only when it equals Coach Works Settings `company` (relabelled "Default Company").
- **Repo rules:**
  - No references to AI coding tools in commits, PRs or files.
  - ruff, prettier, eslint and Frappe semgrep must pass.
  - Tests use `ERPNextTestSuite` and `coach_works/tests/factory.py`.
  - There is no local v16 site: tests run in CI on the PR (see the environment notes in the workspace).
- **Existing tests must keep passing.** They are single-company and rely on the fallback.

## Review Focus

1. A job of company B started with a workstation whose warehouse belongs to company A, and no Work Stores row: refused with the exact work-store message, and nothing is created. Pinned in Task 3.
2. Existing single-company jobs after the patch: every Coach Job has `company` set, and the quotation, start work and delivery flows still pass. Pinned in Task 5 and by the existing suite.
3. A user with a User Permission for company A lists Coach Jobs and sees none of company B. Pinned in Task 1.
4. Changing the company on a job that has a Sales Order: refused. Pinned in Task 1.
5. The warranty job of a company-B job: the warranty Stock Entry uses company B's FG store and expense account. Pinned in Task 4.

---

### Task 1: Company on Coach Job and Build Estimate

**Files:**
- Modify: `coach_works/job_work/doctype/coach_job/coach_job.json`, `coach_job.py`
- Modify: `coach_works/job_work/doctype/build_estimate/build_estimate.json` (read-only `company`, `fetch_from: coach_job.company`, `in_standard_filter: 1`)
- Modify: `coach_works/tests/factory.py`: `make_coach_job` accepts `company`, defaulting to the test company used today. Add `make_company(name, abbr) -> str` (a company with default accounts, as ERPNext tests do).
- Test: `coach_works/job_work/doctype/coach_job/test_coach_job_company.py`

**Interfaces:**
- Produces: `Coach Job.company`, `Build Estimate.company`.
- `CoachJob.before_insert`:
  - If no company: the user default `Company`, else `Coach Works Settings.company`.
  - For a warranty job: `original_job`'s company.
- `make_job_from_lead(lead)` copies `lead.company` when it is set.
- `CoachJob.validate` refuses a company change when `sales_order` is set, with: "The company cannot change after the order is made."

- [ ] **Tests:**
  - `test_defaults_to_user_company`
  - `test_from_lead_takes_lead_company`
  - `test_warranty_job_takes_original_company`
  - `test_company_locked_after_order`: uses `make_ordered_job`; setting another company and saving raises `frappe.ValidationError`.
  - `test_user_permission_limits_list`: a user with a User Permission on company A gets `frappe.get_list("Coach Job")` without the company-B job.
  - `test_estimate_fetches_company`
- [ ] Implement; lint; push; CI green; commit `feat: company on Coach Job`.

### Task 2: Per-company settings and the company helper

**Files:**
- Create the child doctypes `coach_works/job_work/doctype/coach_works_company/` (fields: `company` Link reqd, `default_store`, `fg_warehouse` Link Warehouse, `warranty_expense_account` Link Account) and `coach_works/job_work/doctype/coach_works_work_store/` (fields: `company` Link reqd, `workstation` Link reqd, `wip_warehouse` Link Warehouse reqd).
- Modify `coach_works_settings.json`:
  - Relabel `company` to "Default Company".
  - Add Table `company_stores` (→ Coach Works Company) and Table `work_stores` (→ Coach Works Work Store) in a "Companies" section.
- Modify `coach_works_settings.py`, `validate`:
  - At most one company_stores row per company, and one work_stores row per (company, workstation).
  - Every warehouse and account on a row belongs to the row's company. Error: "{0} belongs to {1}, not {2}."
- Create: `coach_works/services/company.py`
- Test: `coach_works/services/test_company.py`

**Interfaces:**
- Produces in `services/company.py`:
  - `get_company_settings(company: str) -> frappe._dict` with keys `company`, `default_store`, `fg_warehouse`, `warranty_expense_account`, `stores` (list).
    - Source: the matching row.
    - Else, if `company == settings.company`, the old single fields (`stores` from `store_warehouses` + `default_store`).
    - Else throw the exact "Set the stores for {0}…" message.
  - `wip_for(company: str, workstation: str | None) -> str | None`:
    1. the work_stores row;
    2. else the workstation's warehouse if that warehouse's company equals `company`;
    3. else, if `workstation` is set, throw the exact work-store message;
    4. None when `workstation` is None.
  - `job_company(job: str | Document) -> str`: the job's company.
- [ ] **Tests:**
  - `test_row_wins`
  - `test_default_company_falls_back_to_old_fields`
  - `test_other_company_without_row_throws` (assert the message text)
  - `test_wip_own_warehouse`
  - `test_wip_override_row`
  - `test_wip_other_company_throws`
  - `test_settings_rejects_foreign_warehouse`
- [ ] Implement; CI green; commit `feat: per-company Coach Works settings`.

### Task 3: Production uses the job's company

**Files:**
- Modify: `coach_works/services/production.py`, `coach_works/services/projects.py`
- Test: `coach_works/services/test_production_company.py`

**Interfaces:**
- Consumes: `get_company_settings`, `wip_for`, `job_company`.
- Changes:
  - `get_stores(job: str | None = None) -> dict`. With a job: that job company's `stores` and `default_store`. Without one: the Default Company, as today. Update the JS caller in `coach_works/public/js/coach_job.js` (or wherever `get_stores` is called) to pass the job.
  - `get_start_plan`: `wip_warehouse` from `wip_for(job.company, op.workstation)`.
  - `start_work`: `company = job.company`. Store, FG store and step WIPs come from the helper.
  - In `_get_or_make_plan` rows (line ~317), `_workstation_wip` is replaced by `wip_for(company, …)`.
  - `issue_materials` default store: the job company's `default_store`.
  - `ensure_project`: `company` = the job's company.
- [ ] **Tests** (a second company made with `make_company`, its own warehouses, and a Work Stores row):
  - `test_start_work_in_second_company`: the Work Order, BOM and Project have company B, and the WIPs are B's.
  - `test_start_work_refuses_foreign_wip`: no Work Stores row → raises with the exact message; no Work Order is created.
  - `test_get_stores_per_job`
- [ ] Implement; the full existing suite plus the new tests are green in CI; commit `feat: production follows the job's company`.

### Task 4: Selling, subcontracting, delivery and warranty use the job's company

**Files:**
- Modify: `coach_works/services/selling.py`, `subcontract.py`, `delivery.py`, `warranty.py`
- Test: `coach_works/services/test_flow_company.py`

**Interfaces:**
- `make_quotation`: `company = job.company`. Drop the "Set the company in Coach Works Settings first" path.
- `subcontract.create_orders`: the order company is the job's company. Supplier warehouses come from the job company's settings where they are used today.
- `delivery.deliver` and `_refuse_unbuilt`: the FG store comes from `get_company_settings(job.company)`.
- `warranty.close_warranty_job`: company, FG store and expense account come from the job's company. `is_write_off` (line ~179) reads the account of the entry's company.
- [ ] **Tests** (company B):
  - `test_quotation_in_job_company`
  - `test_delivery_uses_company_fg_store`
  - `test_warranty_entry_uses_company_accounts`
  - `test_subcontract_order_company`
- [ ] Implement; CI green; commit `feat: selling, subcontracting, delivery and warranty follow the job's company`.

### Task 5: Dashboard, report and migration patch

**Files:**
- Modify: `coach_works/api.py`. `get_dashboard_data(company: str | None = None)`: when set, it filters jobs (`company`), unpaid invoices and margin queries by company. When None, it uses the user's default company if they have one, else all.
- Modify: `coach_works/job_work/page/coach_works_dashboard/coach_works_dashboard.js`.
  - Add a Company field (`page.add_field`, Link Company, defaulting to `frappe.defaults.get_user_default("Company")`).
  - Pass it to the call, and refresh on change.
- Modify: `coach_works/job_work/report/job_profitability/job_profitability.py` and its `.js`: a Company filter.
- Create: `coach_works/patches/v2_1/set_job_company.py`, and add its line to `coach_works/patches.txt`.
  - For every Coach Job without a company: set it from the Sales Order's company, else from `Coach Works Settings.company` (`db_set`, `update_modified=False`).
  - If `company_stores` is empty and the settings have `company`, add one row from the old fields.
- Test: `coach_works/test_api_company.py`, `coach_works/patches/v2_1/test_set_job_company.py`
- [ ] **Tests:**
  - `test_dashboard_filters_by_company`: jobs of A and B; `get_dashboard_data(company=A)` counts only A's.
  - `test_patch_sets_company_from_order`
  - `test_patch_creates_settings_row`
- [ ] Implement; CI green; commit `feat: company filter on dashboard and report; migrate existing jobs`.

### Task 6: PR

- [ ] Push `feat/multi-company`, open a PR to main ("Multi-company Coach Works") describing the deploy: the bench deploy runs the patch. After deploy, each company needs its stores in Coach Works Settings.
- [ ] Ensure CI is green.
