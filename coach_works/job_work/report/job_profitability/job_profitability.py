"""Job Profitability: one row per Project (one Project per vehicle), estimate against actual.

Actual cost of a job:
- material: what its Manufacture and Material Issue entries took out of stock, except the job's
  own build items (group "Coach Works Build"), so an operation's output passed on to the next
  operation and the warranty write-off of a build are not counted again;
- labour: hours logged on its Job Cards x the worker's hourly cost, or the card's hour rate (its
  workstation's) when the worker has none;
- subcontract: its subcontracting Purchase Invoices (net), plus our materials the subcontractor
  used up on its receipts.

Revenue is the net total (before GST) of the jobs' Sales Invoices, credit notes taken off. The
margin at delivery is revenue less the actual cost of the project's own jobs; the margin after
warranty also takes off the actual cost of the project's Warranty Service jobs.

Item.disabled is never filtered on: a closed job's items are disabled.
"""

import frappe
from frappe import _
from frappe.query_builder.functions import Coalesce, Sum
from frappe.utils import add_days, flt, getdate

from coach_works.install import BUILD_ITEM_GROUP

WARRANTY = "Warranty Service"
COST_ROLE = "Coach Manager"
STOCK_PURPOSES = ("Manufacture", "Material Issue")


def execute(filters=None):
	filters = frappe._dict(filters or {})
	if COST_ROLE not in frappe.get_roles():
		frappe.throw(_("Only a Coach Manager can see job profitability."), frappe.PermissionError)
	frappe.has_permission("Coach Job", "read", throw=True)
	return get_columns(), get_data(filters)


def get_columns() -> list[dict]:
	def currency(fieldname, label):
		return {"fieldname": fieldname, "label": label, "fieldtype": "Currency", "width": 120}

	return [
		{
			"fieldname": "project",
			"label": _("Project"),
			"fieldtype": "Link",
			"options": "Project",
			"width": 140,
		},
		{
			"fieldname": "customer",
			"label": _("Customer"),
			"fieldtype": "Link",
			"options": "Customer",
			"width": 160,
		},
		{
			"fieldname": "customer_vehicle",
			"label": _("Vehicle"),
			"fieldtype": "Link",
			"options": "Customer Vehicle",
			"width": 140,
		},
		{"fieldname": "jobs", "label": _("Jobs"), "fieldtype": "Data", "width": 160},
		{"fieldname": "delivered_on", "label": _("Delivered On"), "fieldtype": "Date", "width": 110},
		currency("estimate_cost", _("Estimated Cost")),
		currency("material", _("Material")),
		currency("labour", _("Labour")),
		currency("subcontract", _("Subcontract")),
		currency("actual_cost", _("Actual Cost")),
		currency("revenue", _("Revenue")),
		currency("margin_at_delivery", _("Margin at Delivery")),
		{"fieldname": "margin_percent", "label": _("Margin %"), "fieldtype": "Percent", "width": 90},
		currency("warranty_cost", _("Warranty Cost")),
		currency("margin_after_warranty", _("Margin after Warranty")),
		{
			"fieldname": "margin_after_warranty_percent",
			"label": _("Margin after Warranty %"),
			"fieldtype": "Percent",
			"width": 110,
		},
	]


def get_data(filters) -> list[dict]:
	jobs = get_jobs(filters)
	if not jobs:
		return []
	names = [job.name for job in jobs]
	own = [job.name for job in jobs if job.job_type != WARRANTY]

	estimate = estimate_cost(own)
	material = material_cost(names)
	labour = labour_cost(names)
	subcontract = subcontract_cost(names)
	revenue = revenue_of(own)

	rows = {}
	for job in jobs:
		row = rows.get(job.project)
		if not row:
			row = rows[job.project] = frappe._dict(
				project=job.project,
				customer=None,
				customer_vehicle=None,
				jobs=[],
				delivered_on=None,
				estimate_cost=0.0,
				material=0.0,
				labour=0.0,
				subcontract=0.0,
				revenue=0.0,
				warranty_cost=0.0,
			)
		row.jobs.append(job.name)
		cost = material.get(job.name, 0.0) + labour.get(job.name, 0.0) + subcontract.get(job.name, 0.0)
		if job.job_type == WARRANTY:
			row.warranty_cost += cost
			continue
		row.customer = row.customer or job.customer
		row.customer_vehicle = row.customer_vehicle or job.customer_vehicle
		if job.delivered_on and (
			not row.delivered_on or getdate(job.delivered_on) > getdate(row.delivered_on)
		):
			row.delivered_on = job.delivered_on
		row.estimate_cost += estimate.get(job.name, 0.0)
		row.material += material.get(job.name, 0.0)
		row.labour += labour.get(job.name, 0.0)
		row.subcontract += subcontract.get(job.name, 0.0)
		row.revenue += revenue.get(job.name, 0.0)

	data = []
	for row in rows.values():
		row.jobs = ", ".join(row.jobs)
		row.actual_cost = row.material + row.labour + row.subcontract
		row.margin_at_delivery = row.revenue - row.actual_cost
		row.margin_after_warranty = row.margin_at_delivery - row.warranty_cost
		row.margin_percent = percent(row.margin_at_delivery, row.revenue)
		row.margin_after_warranty_percent = percent(row.margin_after_warranty, row.revenue)
		data.append(row)
	data.sort(key=lambda row: row.project)
	return data


def percent(part: float, whole: float) -> float:
	return flt(part / whole * 100, 2) if whole else 0.0


def get_jobs(filters) -> list:
	"""The jobs of each Project that has a job (not a warranty job) matching the filters.

	The filters pick the project's own jobs; all of its warranty jobs are added to it. Jobs are
	listed through get_list, so a user limited to some companies sees only those companies' jobs
	(the cost queries below are limited to the jobs found here).
	"""
	conditions = {"project": ["is", "set"], "job_type": ["!=", WARRANTY]}
	if filters.get("company"):
		conditions["company"] = filters.company
	if filters.get("customer"):
		conditions["customer"] = filters.customer
	if filters.get("job_type"):
		conditions["job_type"] = filters.job_type
	if filters.get("from_date") and filters.get("to_date"):
		# creation is a datetime: the whole of the last day counts
		conditions["creation"] = [
			"between",
			[getdate(filters.from_date), add_days(getdate(filters.to_date), 1)],
		]
	elif filters.get("from_date"):
		conditions["creation"] = [">=", getdate(filters.from_date)]
	elif filters.get("to_date"):
		conditions["creation"] = ["<", add_days(getdate(filters.to_date), 1)]
	picked = frappe.get_list("Coach Job", filters=conditions, fields=["name", "project"], limit_page_length=0)
	if filters.get("job_type") == WARRANTY:
		picked = []
	if not picked:
		return []
	own = {row.name for row in picked}
	projects = sorted({row.project for row in picked})

	return [
		row
		for row in frappe.get_list(
			"Coach Job",
			filters={"project": ["in", projects]},
			fields=["name", "job_type", "project", "customer", "customer_vehicle", "delivered_on"],
			order_by="creation asc",
			limit_page_length=0,
		)
		if row.job_type == WARRANTY or row.name in own
	]


def build_group() -> str:
	return frappe.db.get_single_value("Coach Works Settings", "body_work_item_group") or BUILD_ITEM_GROUP


def estimate_cost(jobs: list[str]) -> dict:
	if not jobs:
		return {}
	estimate = frappe.qb.DocType("Build Estimate")
	return _by_job(
		frappe.qb.from_(estimate)
		.select(estimate.coach_job, Sum(estimate.total_cost))
		.where((estimate.coach_job.isin(jobs)) & (estimate.status == "Accepted"))
		.groupby(estimate.coach_job)
	)


def material_cost(jobs: list[str]) -> dict:
	"""What the jobs' Manufacture and Material Issue entries took out, but the jobs' own builds."""
	entry = frappe.qb.DocType("Stock Entry")
	row = frappe.qb.DocType("Stock Entry Detail")
	item = frappe.qb.DocType("Item")
	return _by_job(
		frappe.qb.from_(row)
		.join(entry)
		.on(entry.name == row.parent)
		.join(item)
		.on(item.name == row.item_code)
		.select(entry.coach_job, Sum(row.basic_amount))
		.where(
			(row.parenttype == "Stock Entry")
			& (entry.docstatus == 1)
			& (entry.coach_job.isin(jobs))
			& (entry.purpose.isin(STOCK_PURPOSES))
			& (Coalesce(row.s_warehouse, "") != "")
			& (item.item_group != build_group())
		)
		.groupby(entry.coach_job)
	)


def labour_cost(jobs: list[str]) -> dict:
	"""Hours on the jobs' Job Cards x the worker's hourly cost, else the card's (workstation) hour rate."""
	card = frappe.qb.DocType("Job Card")
	log = frappe.qb.DocType("Job Card Time Log")
	employee = frappe.qb.DocType("Employee")
	workstation = frappe.qb.DocType("Workstation")
	logs = (
		frappe.qb.from_(log)
		.join(card)
		.on(card.name == log.parent)
		.left_join(employee)
		.on(employee.name == log.employee)
		.left_join(workstation)
		.on(workstation.name == card.workstation)
		.select(
			card.coach_job,
			log.time_in_mins,
			employee.hourly_cost,
			card.hour_rate,
			workstation.hour_rate.as_("workstation_rate"),
		)
		.where((log.parenttype == "Job Card") & (card.docstatus < 2) & (card.coach_job.isin(jobs)))
	).run(as_dict=True)
	cost = {}
	for row in logs:
		rate = flt(row.hourly_cost) or flt(row.hour_rate) or flt(row.workstation_rate)
		cost[row.coach_job] = cost.get(row.coach_job, 0.0) + flt(row.time_in_mins) / 60 * rate
	return cost


def subcontract_cost(jobs: list[str]) -> dict:
	"""Subcontracting Purchase Invoices (net, returns netted) and our materials used up on the receipts."""
	invoice = frappe.qb.DocType("Purchase Invoice")
	line = frappe.qb.DocType("Purchase Invoice Item")
	order = frappe.qb.DocType("Purchase Order")
	cost = _by_job(
		frappe.qb.from_(line)
		.join(invoice)
		.on(invoice.name == line.parent)
		.join(order)
		.on(order.name == line.purchase_order)
		.select(order.coach_job, Sum(line.base_net_amount))
		.where(
			(line.parenttype == "Purchase Invoice")
			& (invoice.docstatus == 1)
			& (order.is_subcontracted == 1)
			& (order.coach_job.isin(jobs))
		)
		.groupby(order.coach_job)
	)

	receipt = frappe.qb.DocType("Subcontracting Receipt")
	supplied = frappe.qb.DocType("Subcontracting Receipt Supplied Item")
	item = frappe.qb.DocType("Item")
	used = _by_job(
		frappe.qb.from_(supplied)
		.join(receipt)
		.on(receipt.name == supplied.parent)
		.join(item)
		.on(item.name == supplied.rm_item_code)
		.select(receipt.coach_job, Sum(supplied.amount))
		.where(
			(supplied.parenttype == "Subcontracting Receipt")
			& (receipt.docstatus == 1)
			& (receipt.is_return == 0)
			& (receipt.coach_job.isin(jobs))
			& (item.item_group != build_group())
		)
		.groupby(receipt.coach_job)
	)
	for job, amount in used.items():
		cost[job] = cost.get(job, 0.0) + amount
	return cost


def revenue_of(jobs: list[str]) -> dict:
	"""Net total (before GST) of the jobs' submitted Sales Invoices; credit notes are negative."""
	if not jobs:
		return {}
	invoice = frappe.qb.DocType("Sales Invoice")
	revenue = _by_job(
		frappe.qb.from_(invoice)
		.select(invoice.coach_job, Sum(invoice.base_net_total))
		.where((invoice.docstatus == 1) & (invoice.coach_job.isin(jobs)))
		.groupby(invoice.coach_job)
	)
	# a credit note that did not get the job counts against the invoice it returns
	original = frappe.qb.DocType("Sales Invoice").as_("original")
	returns = _by_job(
		frappe.qb.from_(invoice)
		.join(original)
		.on(original.name == invoice.return_against)
		.select(original.coach_job, Sum(invoice.base_net_total))
		.where(
			(invoice.docstatus == 1)
			& (invoice.is_return == 1)
			& (Coalesce(invoice.coach_job, "") == "")
			& (original.coach_job.isin(jobs))
		)
		.groupby(original.coach_job)
	)
	for job, amount in returns.items():
		revenue[job] = revenue.get(job, 0.0) + amount
	return revenue


def _by_job(query) -> dict:
	return {job: flt(amount) for job, amount in query.run() if job}
