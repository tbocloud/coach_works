"""Quality Check: the paper checklist as a Quality Inspection of the job's finished build.

`start_qc` makes the draft inspection from the job's checklist template, with every point blank.
Every point is marked OK (Accepted) or NOT OK (Rejected) by hand, and none may be blank on submit.
The events in `coach_works.events` map the overall result to the inspection's status, refuse PASS
while a point is NOT OK, tag each NOT OK point to the workers of its operation, and move the job
to Ready on a submitted PASS. REWORK REQUIRED sends it back to work (`coach_works.services.rework`).
"""

import frappe
from frappe import _
from frappe.utils import escape_html

from coach_works.services.stage import set_stage
from coach_works.setup.qc_templates import FOOD_CART_TEMPLATE, VEHICLE_TEMPLATE

QC_STAGE = "Quality Check"
READY_STAGE = "Ready"
PASS = "PASS"
REWORK = "REWORK REQUIRED"
# overall result -> Quality Inspection status
RESULT_STATUS = {"PASS": "Accepted", "FAIL": "Rejected", "REWORK REQUIRED": "Rejected"}
NOT_OK = "Rejected"


@frappe.whitelist()
def start_qc(job: str) -> str:
	"""The job's draft Quality Inspection: the open draft if there is one, else a new one."""
	job_doc = frappe.get_doc("Coach Job", job)
	job_doc.check_permission("read")
	frappe.has_permission("Quality Inspection", "create", throw=True)
	if job_doc.stage != QC_STAGE:
		frappe.throw(
			_("Quality Check starts when all the work is finished. This job is at {0}.").format(
				frappe.bold(_(job_doc.stage))
			),
			title=_("Not ready for Quality Check"),
		)

	draft = frappe.get_list(
		"Quality Inspection",
		filters={"coach_job": job_doc.name, "docstatus": 0},
		pluck="name",
		order_by="creation desc",
		limit=1,
	)
	if draft:
		return draft[0]

	template = template_for(job_doc)
	if not frappe.db.exists("Quality Inspection Template", template):
		frappe.throw(
			_("The checklist {0} is missing. Ask the manager to set it up.").format(frappe.bold(template)),
			title=_("No checklist"),
		)

	qi = frappe.get_doc(
		{
			"doctype": "Quality Inspection",
			"inspection_type": "In Process",
			"reference_type": "Job Card",
			"reference_name": final_job_card(job_doc),
			"item_code": job_doc.fg_item,
			"quality_inspection_template": template,
			"coach_job": job_doc.name,
			"sample_size": 1,
			"inspected_by": frappe.session.user,
			"manual_inspection": 1,
		}
	)
	qi.get_item_specification_details()
	set_manual(qi)
	for reading in qi.readings:
		# ERPNext starts every point as Accepted: the checklist could be passed without looking
		reading.status = ""
	qi.insert()
	return qi.name


def template_for(job) -> str:
	"""The Build Template's checklist; else Food Cart for Job Work; else the vehicle checklist."""
	if job.build_template:
		template = frappe.db.get_value("Build Template", job.build_template, "qc_template")
		if template:
			return template
	return FOOD_CART_TEMPLATE if job.job_type == "Job Work" else VEHICLE_TEMPLATE


def final_job_card(job) -> str:
	"""The last operation's Job Card of the job's own Work Order (not of additional work)."""
	if not job.fg_item:
		frappe.throw(_("This job has no work started yet."), title=_("No work"))
	orders = frappe.get_list(
		"Work Order",
		filters={"coach_job": job.name, "production_item": job.fg_item, "docstatus": 1},
		pluck="name",
		order_by="creation desc",
		limit=1,
	)
	cards = orders and frappe.get_list(
		"Job Card",
		filters={"work_order": orders[0], "finished_good": job.fg_item, "docstatus": ["<", 2]},
		pluck="name",
		order_by="creation desc",
		limit=1,
	)
	if not cards:
		frappe.throw(_("The job's last operation has no Job Card."), title=_("No Job Card"))
	return cards[0]


def set_manual(qi) -> None:
	"""Each point is marked OK or NOT OK by the inspector, and the result is picked by hand."""
	qi.manual_inspection = 1
	for reading in qi.get("readings") or []:
		reading.manual_inspection = 1


# ---------------------------------------------------------------- inspection events


def check_result(qi) -> None:
	"""Overall result -> status; no blank point on submit; PASS only when every point is OK."""
	if qi.docstatus == 1 and not qi.get("overall_result"):
		frappe.throw(_("Pick the Overall Result: PASS, FAIL or REWORK REQUIRED."), title=_("Result missing"))
	if qi.docstatus == 1:
		blank = [reading.specification for reading in qi.readings if not reading.status]
		if blank:
			names = ", ".join(blank[:3]) + (f" (+{len(blank) - 3})" if len(blank) > 3 else "")
			frappe.throw(
				_("Mark every point OK or NOT OK first. Not marked: {0}.").format(names),
				title=_("Points not marked"),
			)
	if not qi.get("overall_result"):
		return
	if qi.overall_result == PASS:
		for reading in qi.readings:
			if reading.status == NOT_OK:
				frappe.throw(
					_("Point {0} is NOT OK, so the result cannot be PASS.").format(reading.specification),
					title=_("Cannot pass"),
				)
	qi.status = RESULT_STATUS[qi.overall_result]


def tag_not_ok_points(qi) -> None:
	"""Each NOT OK point gets its operation (from its section) and the people who did that operation."""
	supervisor = frappe.db.get_value("Coach Job", qi.coach_job, "supervisor")
	people_by_operation = {}
	for reading in qi.readings:
		if reading.status != NOT_OK:
			reading.responsible_operation = None
			reading.responsible_employees = None
			continue
		if not reading.responsible_operation:
			reading.responsible_operation = operation_of(reading.specification)
		operation = reading.responsible_operation
		if not operation:
			reading.responsible_employees = None
			continue
		if operation not in people_by_operation:
			people_by_operation[operation] = people_of(qi.coach_job, operation, supervisor)
		reading.responsible_employees = people_by_operation[operation]


def operation_of(parameter: str) -> str | None:
	group = frappe.db.get_value("Quality Inspection Parameter", parameter, "parameter_group")
	return frappe.db.get_value("Quality Inspection Parameter Group", group, "operation") if group else None


def people_of(job: str, operation: str, supervisor: str | None) -> str:
	"""Who logged time on the operation's Job Cards of the job, then the supervisor: 'A, B (Supervisor: C)'."""
	cards = frappe.get_list(
		"Job Card",
		filters={"coach_job": job, "operation": operation, "docstatus": ["<", 2]},
		fields=["name", "coach_supervisor"],
	)
	employees = []
	if cards:
		logs = frappe.get_list(
			"Job Card Time Log",
			parent_doctype="Job Card",
			filters={"parenttype": "Job Card", "parent": ["in", [card.name for card in cards]]},
			fields=["employee"],
			order_by="from_time asc",
		)
		for log in logs:
			if log.employee and log.employee not in employees:
				employees.append(log.employee)
	supervisors = [supervisor] if supervisor else []
	for card in cards:
		if card.coach_supervisor and card.coach_supervisor not in supervisors:
			supervisors.append(card.coach_supervisor)

	text = ", ".join(employee_name(e) for e in employees)
	if supervisors:
		label = _("Supervisor: {0}").format(", ".join(employee_name(s) for s in supervisors))
		text = f"{text} ({label})" if text else label
	return text


def employee_name(employee: str) -> str:
	return frappe.db.get_value("Employee", employee, "employee_name") or employee


def after_submit(qi) -> None:
	"""PASS: the job is Ready (if it is still in Quality Check). Otherwise the job gets the NOT OK list,
	and REWORK REQUIRED gives each operation with NOT OK points a rework card."""
	if qi.overall_result == PASS:
		job = frappe.get_doc("Coach Job", qi.coach_job)
		if job.stage == QC_STAGE:
			# the PASS that lets the job be delivered (delivery.has_qc_pass)
			job.db_set("qc_passed_by", qi.name, update_modified=False)
			set_stage(job, READY_STAGE)
		return

	rework = []
	if qi.overall_result == REWORK and frappe.db.get_value("Coach Job", qi.coach_job, "stage") == QC_STAGE:
		from coach_works.services.rework import start_rework

		rework = start_rework(qi)

	esc = escape_html
	points = [
		"<li>{}{}{}</li>".format(
			esc(reading.specification),
			f" ({esc(reading.responsible_operation)})" if reading.responsible_operation else "",
			f": {esc(reading.responsible_employees)}" if reading.responsible_employees else "",
		)
		for reading in qi.readings
		if reading.status == NOT_OK
	]
	text = _("Quality Check {0}: {1}.").format(esc(qi.name), esc(_(qi.overall_result)))
	if points:
		text += "<br>" + _("NOT OK points:") + "<ul>" + "".join(points) + "</ul>"
	if rework:
		cards = ", ".join(f"{esc(card.operation)} ({esc(card.name)})" for card in rework)
		text += _("Rework Job Cards: {0}").format(cards)
	frappe.get_doc("Coach Job", qi.coach_job).add_comment("Comment", text)
