# Coach Works v2: estimate to delivery on ERPNext manufacturing

Project 1 of 3. Project 2 is the worker and supervisor mobile app, and project 3 is the AI assistant. Each has its own design doc. This one covers the desk side and the data the other two use.

## Intent
Unicorn Coach Works (Kuriannoor, Kerala) builds food trucks, hearse vans, LED advertising trucks and mobile ATMs on chassis the customer brings. It also builds food carts and kiosks, and does warranty repairs, paid rework and patch work.

The owners want four things:
- Price every job from an internal costing.
- Track materials through the workshops.
- Know which worker and which supervisor did each piece of work, so quality problems can be traced back to them.
- See the real profit of every vehicle against its estimate.

The users have a normal education and little computer experience. Every screen needs one obvious next step, ERPNext jargon kept out of sight, and the normal Frappe look.

The current v1 (Coach Work Order, Work Stage, the dashboard) may be rewritten completely. Its demo data does not need to be kept.

## Principles
- Use ERPNext's own documents wherever they fit, and extend them with custom fields. Create a custom DocType only where ERPNext has nothing.
- Every action an office user or supervisor takes is one button. The Work Order, Stock Entry and Job Card documents behind it are created and submitted by the app.
- A worker and a supervisor are recorded on every piece of work, every time log, every failed QC point and every warranty issue.

## The flow
Lead → Build Estimate (internal) → Quotation → Sales Order (with the proforma and advances) → Start Work (Work Order and Job Cards) → materials per operation into each operation's WIP → work logged on Job Cards → Quality Inspection → Delivery Note → Sales Invoice (advances allocated) → Project profitability.

Additional work found during a job follows this path: additional Build Estimate → additional Quotation → the accepted items are added to the same Sales Order and work → same Project.

## Job types (Coach Job `job_type`)
| Type | Vehicle | Pricing | Notes |
|---|---|---|---|
| New Build | required, any registration state | Quotation → Sales Order | the main case |
| Job Work | none; "what is built" instead | same | carts, kiosks, counters |
| Warranty Service | the original vehicle | free, no invoice | links the original job; costs go to the original job's Project and are written off |
| Paid Rework / Patch Work | the original vehicle | Quotation → Sales Order | links the original job |

## Custom DocTypes (only these)
1. **Build Template**: a standard design, for example "Food Truck – Tata Ace" or "Food Cart 6 ft".
   - Fields: category (Vehicle Type), chassis model, standard body price, the operations with their default workstation, the materials per operation, and the default QC template.
   - It is the source of a new estimate. Starting an estimate from a template fills everything in.
2. **Build Estimate**: internal costing, never shown to the customer. Type: Initial or Additional. Linked to the Coach Job.
   - Child **Build Estimate Operation**: operation, workstation, planned hours, labour rate, in-house or subcontract, supplier, subcontract rate.
   - Child **Build Estimate Material**: operation, item, qty, rate, and whether we supply it to the subcontractor.
   - Child **Build Estimate Quote Line**: what the customer sees. Item, description, qty, rate, a price-includes-GST flag, and a display type: Priced / To Be Supplied / At Actual.
   - Totals: material, labour, subcontract, overhead %, cost, quoted price, margin and margin %.
   - Buttons: **Make Quotation** (any number of revisions), **Copy from previous job**.
3. **Coach Job**: the hub. One vehicle visit or one job-work order.
   - Fields: job type, customer, lead, Customer Vehicle (or "what is built"), Build Template, supervisor (Employee), priority, promised delivery, stage, and original job (for warranty and rework).
   - Links: estimates, quotations, Sales Order, Project, Work Orders, Quality Inspection, Delivery Note, Sales Invoice.
   - Child **Coach Job Issue** (warranty and rework only): problem area (Operation), description, and the original Job Card with its workers and supervisor filled in automatically.
   - Shows advance received and balance, and estimate against actual cost.
4. **Customer Vehicle**: replaces Coach Work Vehicle.
   - Fields: registration status (None / Temporary / Permanent), current number, chassis, engine, make and model, customer.
   - Child **Vehicle Registration Log**: each number the vehicle has had, with the date.
   - Button: **Update Registration**.
5. **Coach Works Settings** (single): company, store warehouses, default WIP per workstation, finished-goods warehouse, warranty months, the Warranty Expense account, the overhead %, and the stage list.

Kept from v1: **Vehicle Type** (the category) and **Work Stage**. Removed: Coach Work Order, Coach Work Vehicle and Job Work Charge.

## Standard documents used, and their custom fields
- **Lead**: lead source is standard. Custom fields: vehicle type of interest, chassis model.
- **Quotation, Sales Order, Delivery Note, Sales Invoice, Payment Entry, Work Order, Job Card, Stock Entry, Purchase Order, Subcontracting Order, Quality Inspection, Project**: a `coach_job` link on each. Each also appears in the Coach Job's Connections.
- **Quotation Item / Sales Order Item**: `price_display` (Priced / To Be Supplied / At Actual). Its print format shows "To be supplied" or "Actual" in place of an amount.
- **Item**: client-supplied items use the standard *Customer Provided Item* flag.
- **Workstation**: one per workshop place (Fabrication Shed, Paint Shed…). Its standard warehouse field is the WIP for work done there. Its hour rate is the labour rate used in estimates and in the Work Order's planned operating cost.
- **Operation**: the trades (Fabrication, Electrical, Plumbing, Gas, Paint, Interior, Doors & Locks, LED/Display…). Custom field `work_done_options`: the dropdown a worker picks from.
- **BOM**: generated per job from the estimate, as one BOM with *Track Semi Finished Goods* on. Each operation has its own workstation, WIP and materials, and may be subcontracted.
  - Each job gets its own finished-good item (e.g. `BW-<job>` "Body Work – <vehicle/order>"). Each operation outputs its own semi-finished item for that job (`BW-<job>-<operation>`), and the last operation outputs the finished good. Per-job items keep every job's cost separate in stock valuation. They are created automatically, grouped under an "Coach Works Build" item group, and disabled once the job is closed.
  - For each subcontracted operation, a **Subcontracting BOM** (semi-finished item → service item "Subcontract – <operation>") is created automatically.
- **Job Card Time Log**: custom fields `work_done`, `remarks`, `photo`, and `logged_by` (the user who entered the log, when that is a supervisor).
- **Employee**: custom fields `is_coach_worker`, `app_pin` (Password), `supervisor_may_log`, `hourly_cost` (the real cost of one hour of that worker, used for actual labour cost).
  - Every worker who uses the app has a Frappe User linked through the standard Employee `user_id`. A permission query on Job Card limits a Coach Worker to cards where they are in the time logs or assigned. How the app logs them in (phone + PIN) is project 2.
- **Quality Inspection Template / Quality Inspection**: the paper checklist becomes templates. Sections A–H are a Parameter Group per section. Food Cart (I) and Food Truck (J) are extra templates added for those categories. Custom fields:
  - on the reading: `responsible_operation`, plus the auto-filled `responsible_employees`
  - on the header: `overall_result` (PASS / FAIL / REWORK REQUIRED), `qc_approved_by`, `customer_accepted_by`, `customer_acceptance_date`
  - `overall_result` sets the standard `status`: PASS → Accepted, FAIL or REWORK REQUIRED → Rejected. A PASS is refused while any reading is NOT OK.
- **Project**: one per vehicle, or one per Sales Order for job work with no vehicle. It is created when the Sales Order is submitted and reused by that vehicle's warranty jobs. Estimates and Quotations carry only the `coach_job` link (Quotation has no project field), and nothing is costed before the Sales Order.

## Key behaviours
- **Make Quotation** maps the quote lines into a Quotation.
  - Body work gets 18% GST on top.
  - A line whose price includes GST is entered at the net rate (price ÷ 1.18), so the totals match the paper quotation. The print shows the inclusive amount.
  - To Be Supplied and At Actual lines carry rate 0 and print as text.
  - Taxes come from the standard Sales Taxes and Charges Template. india_compliance picks CGST+SGST or IGST from the customer's state, as it does today.
  - Net-rate rounding can leave the total a few paise off the paper figure. Rounded Total absorbs it.
  - The Unicorn print format carries the header, bank details, GSTIN, signatory and terms (30-day validity, 60% advance, 20% for equipment within 20 days, 40–45 working days).
- **Accept** on a Quotation creates the Sales Order and links the job. The Sales Order uses a standard Payment Terms Template "Coach Works 60-20-20" (60% advance, 20% equipment, balance on delivery), so what is due shows on the order. The **Proforma Invoice** is a print format of the Sales Order only (no Payment Request). Advances are Payment Entries against the Sales Order.
- **Start Work** opens one dialog that lists the operations. For each, the user picks the workstation (or WIP) and in-house or subcontractor, and picks the store. Confirm then creates:
  - the BOM from the estimate
  - the Work Order and its Job Cards
  - the material transfer for the first in-house operation, submitted
  - for each subcontracted operation, the standard v16 chain from its Job Card: subcontracting Purchase Order (service item) → Subcontracting Order (supplied items from the BOM) → Subcontracting Receipt. The dialog asks for the supplier and the rate once and creates the PO and the Subcontracting Order in one go.
- **Issue Materials** on an operation transfers its BOM materials from the store into that operation's WIP in one click. If stock is short, the dialog names the item and the quantity missing. **Return Materials** sends leftovers back. The WIP of an operation that has not started can be changed.
- **Subcontracting**: all cases use the same chain above.
  - Whole job: every operation is marked subcontracted, so the job still has a Work Order, a BOM and Job Cards, and costing works the same way.
  - Some operations: only those are marked.
  - All materials: **Send Materials** transfers every supplied item to the supplier's warehouse.
  - Some materials: the Send Materials dialog lets the user untick or reduce lines. What is not sent is bought by the subcontractor and billed in their rate.
  - No materials: nothing is sent; the order is service only.
  - **Received from Subcontractor** creates the Subcontracting Receipt in one click. The supplier's bill (Purchase Invoice from the PO) carries the Project.
- **Additional Work** on a job opens an Additional Build Estimate, then an additional Quotation. Reject records the reason. Accept:
  - adds its lines to the same Sales Order through the standard Update Items
  - builds a separate BOM and finished-good item for the additional work (`BW-<job>-A1`), and a second Work Order for it, linked to the same job and Project
  - the additional item ships on the same Delivery Note, and the job's one final QC covers it
- **Delivery**:
  - **Deliver** needs a submitted Quality Inspection for the job with result PASS. The check is in the Delivery Note's validate hook as well as the button, so it cannot be skipped from the list view.
  - It creates the Delivery Note for the job's finished-good items, then **Make Invoice** creates the Sales Invoice with the advances allocated.
  - A FAIL or REWORK result tags every NOT OK point to its operation's workers and keeps the job in QC.
- **Warranty Service**:
  - It needs an original job, and warns when that job's warranty has ended.
  - Picking the problem area shows who did that operation originally: workers, supervisor, date and hours.
  - It runs like any job: its own BOM, Work Order and Job Cards (so every worker is tagged), with materials issued into the WIP. Its Work Order, Job Cards and Stock Entries carry the **original Project**.
  - On close, the finished warranty item is written off by a Material Issue to the Warranty Expense account, also on the original Project. Nothing is left in stock and there is no invoice.
  - Paid Rework / Patch Work is the same, but with a Quotation, Sales Order and invoice like a normal job.
- **Registration**: a vehicle may start with no number or a temporary one. **Update Registration** logs the change, and documents show the current number.

## Reports
- **Job Profitability**: per job and Project, estimate against actual for material, labour (time logs × the worker's `hourly_cost`; the Workstation rate where it is not set), subcontract and warranty cost, then revenue, profit and margin. Each vehicle shows **margin at delivery** and **margin after warranty**, so warranty cost is visible without hiding the original result.
- **Worker Quality**: per worker and per supervisor. Jobs worked, hours, QC NOT OK points, warranty issues traced to them, and repeat issues by operation.
- **Jobs In Progress**, **Ready for Delivery**, **Vehicle History** (by vehicle, including every job and who worked on it).
- **Dashboard** (rewritten):
  - jobs by stage
  - late jobs
  - advance pending
  - to collect
  - this month
  - margin of jobs closed this month

## Coach Works workspace and sidebar
- Dashboard
- Leads
- Estimates
- Quotations
- Jobs
- Vehicles
- Sales Orders
- Invoices
- Payments
- Work section: Work Orders, Job Cards, Material Transfers, Subcontracting Orders, Quality Inspections
- Reports
- Setup: Build Templates, Vehicle Types, Operations, Workstations, QC Templates, Items, Settings

## Roles
- **Coach Manager**: everything, plus costs and margins.
- **Coach Office**: estimates, quotations, orders, invoices and payments.
- **Coach Supervisor**: jobs, Job Cards, materials and QC. Does not see margins.
- **Coach Worker**: the mobile app only. Can see only the Job Cards assigned to them.

## Migration
- v1 jobs and vehicles are demo data. A patch deletes Coach Work Order and Coach Work Vehicle along with their records, and removes the v1 custom fields.
- Demo data is re-seeded with the new model: two Build Templates taken from the paper quotations (Tata Ace food truck, Veero 10 ft LED truck), one food cart template, and jobs at every stage.

## Out of scope here
- The mobile app (project 2). It uses the Job Card, Time Log and Employee fields above.
- The AI assistant (project 3).
- Online customer acceptance.

## Left to the builder
- Field order and labels.
- Print layout details beyond the content listed above.
- Report column order.
- How the per-job BOM is named.
- Item codes beyond the patterns above.
