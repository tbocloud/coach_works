# Coach Works Multi-Company — Design

Date: 2026-12-20

## Intent

The customer runs several companies, and **every one of them builds bodies**: each takes jobs,
works in its own sheds, keeps its own stores and bills under its own GSTIN.

Coach Works v2 assumed one company. That company is fixed in Coach Works Settings, and every
document a job makes takes it: Quotation, Sales Order, Project, BOM, Work Order, Stock Entry,
Subcontracting, Delivery, warranty entries. This change makes the **Coach Job carry its company**,
and everything made from the job follows it.

## Goals

- **Company on the Coach Job** (required).
  - It defaults to the user's default company, else the settings' default company.
  - From a Lead, it is the Lead's company.
  - It cannot be changed once the job has a Sales Order.
- **Every document made from a job uses the job's company:** Quotation, Project, BOM, Work Order,
  stock transfers, subcontract orders, Delivery Note, warranty Stock Entry.
- **Per-company settings:** stores, finished-goods store, warranty expense account, and each
  workstation's WIP store.
- **Staff limited to one company** (User Permission on Company) see only that company's jobs.
  Frappe applies this through the new Link field.
- **Dashboard page and Job Profitability report:** a Company filter that defaults to the user's
  company. The Coach Works cockpit already scopes by company once Coach Job has the field.

## Non-goals

- Inter-company transfers or billing between the companies.
- Separate Build Templates, Vehicle Types or Customer Vehicles per company. These stay shared:
  one catalogue, one customer fleet.
- Separate naming series per company. Job numbers stay CJ-YYYY-#####.

## Anti-goals

- A job's documents landing in two different companies.
- A warehouse of company B used on a job of company A. Today's `_check_warehouse` check must keep
  refusing this, with a message that names the setting to fix.
- Breaking existing single-company sites. Existing jobs and settings migrate as they are, to the
  current settings company.

## Approaches considered

1. **Company on the Job; settings rows per company (chosen, owner: "Job-ൽ company വേണം").**
2. One site per company. This was rejected: shared customers, catalogue and reporting would split.
3. A company on Build Template, too. This was rejected: the owner says every company builds
   bodies, and the price list is shared.

## Design

### Coach Job

- New field **Company** (Link Company, required, in the header next to Customer).
- **Default:** the user's default Company, else Coach Works Settings' **Default Company**.
- **Read-only once `sales_order` is set.** Changing the company while estimates exist is allowed;
  the estimates simply follow the job.
- `make_job` from a Lead copies `lead.company` when it is set.
- A warranty job copies the original job's company.
- Build Estimate gets a read-only **Company** field (`fetch_from: coach_job.company`), so lists can
  be filtered by it.

### Coach Works Settings

- **Kept, global:** body-work item group, default HSN code, quotation print format, warranty
  months, overhead percent.
- **Default Company:** the existing `company` field, relabelled "Default Company".
- **New table "Company Stores"** (child doctype **Coach Works Company**), one row per company:
  - `company` (Link, unique per table)
  - `default_store`
  - `fg_warehouse`
  - `warranty_expense_account`
  - The per-company store list moves here too: `store_warehouses` stays a Table MultiSelect; its
    rows are filtered by company where they are used.
- **New table "Work Stores"** (child doctype **Coach Works Work Store**):
  - `company`, `workstation`, `wip_warehouse`.
  - Used when a workstation's own warehouse belongs to another company.
- **Validation:** each warehouse or account on a row belongs to that row's company.
- `get_company_settings(company) -> frappe._dict`: one helper that every service uses. It returns
  the row for the company.
  - When no row matches and the company is the Default Company, it falls back to the old
    single-company fields for one release.
  - Otherwise it throws: "Set the stores for {company} in Coach Works Settings."

### WIP store for a step

`wip_for(company, workstation)` resolves the WIP store in this order:
1. the Work Stores row for (company, workstation);
2. else the workstation's own warehouse, if it belongs to the company;
3. else throw: "Set the work store of {workstation} for {company} in Coach Works Settings."

`_workstation_wip` callers pass the job's company.

### Services that change (each reads the job's company instead of the settings company)

| Service | Change |
|---|---|
| `selling.make_quotation` | `company = job.company` |
| `projects.ensure_project` | the Project gets the job's company |
| `production` start / plan | company, store, FG store and WIP from `get_company_settings(job.company)` and `wip_for` |
| `production` store list (`get_stores`) | the stores of the job's company |
| `subcontract` | the PO or Subcontracting Order company is the job's company |
| `delivery` | the FG store of the job's company |
| `warranty` | the expense account, FG store and company of the original job |
| `api.get_dashboard_data(company=None)` | filters jobs, invoices and margin by company |
| Job Profitability report | a Company filter |

### Migration (patch)

- Set `company` on every existing Coach Job, from its Sales Order's company if there is one,
  else the settings company.
- Create one Company Stores row from the old single fields.
- Leave the old fields hidden for one release. *(Builder's call.)*

### Permissions

No new roles. The Company link makes Frappe's User Permissions work on Coach Job; Build Estimate
follows through its Company field.

## Left to the builder

The field order, labels in the settings form, the patch's batching, and test structure.

## Open questions

- Is a second company needed on the demo for testing, and what is its name and GSTIN? Until then,
  tests make their own second company.
