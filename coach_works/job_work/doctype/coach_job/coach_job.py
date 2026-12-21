"""Coach Job: the record every estimate, order, Work Order, QC and delivery of a build links to."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_months, cint, flt, getdate, today

from coach_works.services.stage import FIRST_STAGE, get_job_status

NEEDS_ORIGINAL_JOB = ("Warranty Service", "Paid Rework")


def user_default_company() -> str | None:
	"""The company the user chose: their own default, else their User Permission default.

	Not get_user_default: that also answers with the Global Defaults company, which would
	outrank the Default Company of Coach Works Settings.
	"""
	own = frappe.defaults.get_defaults_for(frappe.session.user).get("company")
	own = own[0] if isinstance(own, list | tuple) and own else own
	if own:
		return own
	allowed = frappe.defaults.get_user_permissions().get("Company") or []
	for permission in allowed:
		if permission.get("is_default"):
			return permission.get("doc")
	return allowed[0].get("doc") if len(allowed) == 1 else None


class CoachJob(Document):
	def before_insert(self):
		# a new job always starts at the first stage; stage.set_stage moves it on from there
		self.stage = FIRST_STAGE
		self.set_company()

	def set_company(self):
		"""A warranty job follows its original job; any other job takes the user's company when none is given."""
		if self.job_type in NEEDS_ORIGINAL_JOB and self.original_job:
			original_company = frappe.db.get_value("Coach Job", self.original_job, "company")
			if original_company:
				self.company = original_company
				return
		if not self.company:
			self.company = (
				user_default_company()
				or frappe.db.get_single_value("Coach Works Settings", "company")
				or frappe.db.get_single_value("Global Defaults", "default_company")
			)

	def onload(self):
		# the form shows Make Invoice only while the job has no invoice, draft or submitted
		self.set_onload(
			"has_invoice",
			bool(
				frappe.db.exists(
					"Sales Invoice", {"coach_job": self.name, "docstatus": ["<", 2], "is_return": 0}
				)
			),
		)

	def validate(self):
		self.keep_stage()
		self.validate_company()
		self.status = get_job_status(self.stage)
		self.validate_job_type()
		self.validate_vehicle()
		self.validate_original_job()
		self.trace_issues()
		self.set_title()

	def keep_stage(self):
		"""The form cannot move the stage: only stage.set_stage writes it."""
		if self.is_new():
			return
		saved = frappe.db.get_value("Coach Job", self.name, "stage")
		if saved and self.stage != saved:
			self.stage = saved

	def validate_company(self):
		if self.is_new() or not self.has_value_changed("company"):
			return
		if self.sales_order or self.project or frappe.db.exists("Work Order", {"coach_job": self.name}):
			frappe.throw(_("The company cannot change after the order is made."))

	def on_update(self):
		self.follow_company_in_estimates()

	def follow_company_in_estimates(self):
		"""Estimates are fetched from the job once; keep them in the job's company after a change."""
		if self.is_new() or not self.has_value_changed("company"):
			return
		for name in frappe.get_all("Build Estimate", filters={"coach_job": self.name}, pluck="name"):
			frappe.db.set_value("Build Estimate", name, "company", self.company, update_modified=False)

	def validate_job_type(self):
		if self.job_type == "Job Work":
			if not (self.what_is_built or "").strip():
				frappe.throw(_("Write what is being built for a Job Work job"), title=_("Missing details"))
		elif not self.customer_vehicle:
			frappe.throw(_("Pick the customer's vehicle for this job"), title=_("Missing details"))

	def validate_vehicle(self):
		if not self.customer_vehicle:
			return
		owner = frappe.db.get_value("Customer Vehicle", self.customer_vehicle, "customer")
		if owner and owner != self.customer:
			frappe.throw(
				_("Vehicle {0} belongs to customer {1}, not {2}").format(
					frappe.bold(self.customer_vehicle), frappe.bold(owner), frappe.bold(self.customer)
				)
			)

	def validate_original_job(self):
		if self.job_type not in NEEDS_ORIGINAL_JOB:
			return
		if not self.original_job:
			frappe.throw(
				_("Pick the original job for a {0} job").format(_(self.job_type)), title=_("Missing details")
			)
		if self.original_job == self.name:
			frappe.throw(_("A job cannot be its own original job"))
		original_company = frappe.db.get_value("Coach Job", self.original_job, "company")
		if original_company and self.company != original_company:
			frappe.throw(
				_("A warranty job must be in the same company as {0}.").format(
					frappe.bold(self.original_job)
				),
				title=_("Wrong company"),
			)
		if self.job_type == "Warranty Service" and (
			self.is_new() or self.has_value_changed("original_job") or self.has_value_changed("job_type")
		):
			# warn once, when the original job is picked, not on every save
			self.warn_if_out_of_warranty()

	def warn_if_out_of_warranty(self):
		delivered_on = frappe.db.get_value("Coach Job", self.original_job, "delivered_on")
		if not delivered_on:
			frappe.msgprint(
				_("Job {0} has not been delivered yet, so its warranty has not started.").format(
					frappe.bold(self.original_job)
				),
				title=_("Warranty"),
				indicator="orange",
			)
			return
		months = cint(frappe.db.get_single_value("Coach Works Settings", "warranty_months")) or 12
		warranty_end = add_months(getdate(delivered_on), months)
		if getdate(today()) > warranty_end:
			frappe.msgprint(
				_("Job {0} was delivered on {1}. Its {2} month warranty ended on {3}.").format(
					frappe.bold(self.original_job),
					frappe.format(delivered_on, {"fieldtype": "Date"}),
					months,
					frappe.format(warranty_end, {"fieldtype": "Date"}),
				),
				title=_("Out of warranty"),
				indicator="orange",
			)

	def trace_issues(self):
		"""Fill who did the work on each problem area, from the original job's Job Cards."""
		if self.job_type not in NEEDS_ORIGINAL_JOB or not self.original_job:
			for row in self.issues:
				clear_trace(row)
			return

		before = self.get_doc_before_save()
		original_changed = bool(before) and before.original_job != self.original_job
		old_areas = {row.name: row.problem_area for row in before.issues} if before else {}
		supervisor = frappe.db.get_value("Coach Job", self.original_job, "supervisor")

		for row in self.issues:
			if original_changed or not row.original_job_card or old_areas.get(row.name) != row.problem_area:
				fill_trace(row, self.original_job, supervisor)

	def set_title(self):
		what = None
		if self.customer_vehicle:
			what = frappe.db.get_value("Customer Vehicle", self.customer_vehicle, "title")
		what = what or self.what_is_built or self.customer_vehicle
		self.title = f"{self.customer} – {what}" if what else self.customer  # noqa: RUF001


def clear_trace(row) -> None:
	for fieldname in (
		"original_job_card",
		"original_workers",
		"original_supervisor",
		"original_date",
		"original_hours",
	):
		row.set(fieldname, None)


def fill_trace(row, original_job: str, supervisor: str | None) -> None:
	clear_trace(row)
	if not row.problem_area:
		return
	row.original_supervisor = supervisor

	job_cards = frappe.get_list(
		"Job Card",
		filters={"coach_job": original_job, "operation": row.problem_area, "docstatus": ("<", 2)},
		pluck="name",
		order_by="creation asc",
	)
	if not job_cards:
		return

	logs = frappe.get_list(
		"Job Card Time Log",
		parent_doctype="Job Card",
		filters={"parenttype": "Job Card", "parent": ("in", job_cards)},
		fields=["parent", "employee", "to_time", "from_time", "time_in_mins"],
		order_by="to_time asc",
	)
	row.original_job_card = job_cards[-1]
	if not logs:
		return

	employees = []
	for log in logs:
		if log.employee and log.employee not in employees:
			employees.append(log.employee)
	names = [frappe.db.get_value("Employee", e, "employee_name") or e for e in employees]
	row.original_workers = ", ".join(names)

	finished = [log for log in logs if log.to_time]
	if finished:
		last = finished[-1]
		row.original_date = getdate(last.to_time)
		row.original_job_card = last.parent
	row.original_hours = flt(sum(flt(log.time_in_mins) for log in logs) / 60, 2)


@frappe.whitelist()
def make_job_from_lead(lead: str) -> str:
	"""Start a Coach Job for a Lead: find or make its Customer and a new vehicle, return the job name."""
	from erpnext.crm.doctype.lead.lead import make_customer

	frappe.has_permission("Coach Job", "create", throw=True)
	lead_doc = frappe.get_doc("Lead", lead)
	lead_doc.check_permission("read")

	existing = frappe.get_list(
		"Coach Job",
		filters={"lead": lead_doc.name, "status": "Open"},
		pluck="name",
		order_by="creation desc",
		limit=1,
	)
	if existing:
		return existing[0]

	customer = lead_doc.customer or frappe.db.get_value("Customer", {"lead_name": lead_doc.name})
	if not customer:
		customer_doc = make_customer(lead_doc.name)
		customer_doc.customer_group = customer_doc.customer_group or frappe.db.get_value(
			"Customer Group", {"is_group": 0}, "name"
		)
		customer_doc.territory = (
			customer_doc.territory
			or frappe.db.get_default("Territory")
			or frappe.db.get_value("Territory", {"is_group": 0}, "name")
		)
		# the user may start a job but not have Customer create rights; the Lead already holds the details
		customer_doc.insert(ignore_permissions=True)
		customer = customer_doc.name

	vehicle = frappe.get_doc(
		{
			"doctype": "Customer Vehicle",
			"customer": customer,
			"vehicle_type": lead_doc.get("vehicle_type"),
			"make_model": lead_doc.get("chassis_model"),
		}
	).insert()

	job = frappe.get_doc(
		{
			"doctype": "Coach Job",
			"job_type": "New Build",
			"customer": customer,
			"customer_vehicle": vehicle.name,
			"lead": lead_doc.name,
			"company": lead_doc.get("company"),
		}
	).insert()
	return job.name


@frappe.whitelist()
def make_estimate(job: str, estimate_type: str = "Initial") -> str:
	"""Start a Build Estimate for a Coach Job, with the job's template filled in. Returns its name."""
	from coach_works.services.stage import set_stage

	if estimate_type not in ("Initial", "Additional"):
		frappe.throw(_("Estimate type must be Initial or Additional"))
	job_doc = frappe.get_doc("Coach Job", job)
	job_doc.check_permission("read")
	frappe.has_permission("Build Estimate", "create", throw=True)

	if estimate_type == "Initial":
		# one open Initial estimate per job: a second click opens it again
		existing = frappe.get_list(
			"Build Estimate",
			filters={"coach_job": job_doc.name, "estimate_type": "Initial", "status": "Draft"},
			pluck="name",
			order_by="creation desc",
			limit=1,
		)
		if existing:
			return existing[0]

	estimate = frappe.get_doc(
		{
			"doctype": "Build Estimate",
			"coach_job": job_doc.name,
			"estimate_type": estimate_type,
			"build_template": job_doc.build_template,
		}
	).insert()

	if estimate_type == "Initial" and job_doc.stage == FIRST_STAGE:
		# the stage is written by set_stage only; it uses db_set, so the user needs no write right on the job
		set_stage(job_doc, "Estimating")
	return estimate.name
