"""Coach Job stages.

`set_stage` is the only code that writes Coach Job.stage. Stages move forward from document
events (quotation, order, work, QC, delivery); a Coach Manager can also move a job by hand with
`change_stage` (the form's Change Stage menu item).
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

FIRST_STAGE = "Enquiry"
# a passed Quality Check holds only while the job stays in these stages (see delivery.has_qc_pass)
PASSED_STAGES = ("Ready", "Delivered")
MANAGER_ROLES = ("Coach Manager", "System Manager")


def get_job_status(stage: str | None) -> str:
	if not stage:
		return "Open"
	return frappe.db.get_value("Work Stage", stage, "job_status") or "Open"


def set_stage(job: str | Document, stage: str) -> None:
	"""Move a Coach Job to `stage` and set its status from the stage. Does nothing if already there."""
	if not frappe.db.exists("Work Stage", stage):
		frappe.throw(_("Stage {0} does not exist").format(frappe.bold(stage)))

	doc = frappe.get_doc("Coach Job", job) if isinstance(job, str) else job
	status = get_job_status(stage)
	if doc.is_new():
		doc.update({"stage": stage, "status": status})
		return
	if frappe.db.get_value("Coach Job", doc.name, "stage") == stage:
		doc.update({"stage": stage, "status": status})
		return

	values = {"stage": stage, "status": status}
	if stage not in PASSED_STAGES:
		# back to Quality Check or to work (additional work): the job needs a new PASS
		values["qc_passed_by"] = None
	doc.db_set(values, notify=True)
	doc.add_comment("Info", _("Stage changed to {0}").format(_(stage)))


def advance_stage(job: str | Document, stage: str) -> None:
	"""Like `set_stage`, but never moves a job back: later stages keep their place."""

	def sequence(name):
		return flt(frappe.db.get_value("Work Stage", name, "sequence")) if name else 0

	doc = frappe.get_doc("Coach Job", job) if isinstance(job, str) else job
	if sequence(doc.stage) < sequence(stage):
		set_stage(doc, stage)


@frappe.whitelist()
def change_stage(job: str, stage: str) -> None:
	"""Manager-only manual stage change, for corrections."""
	frappe.only_for(MANAGER_ROLES, message=True)
	frappe.get_doc("Coach Job", job).check_permission("write")
	set_stage(job, stage)
