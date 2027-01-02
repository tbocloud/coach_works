"""The QC checklist in the phone app: the supervisor's jobs at Quality Check, marking and submit.

The draft comes from `services.quality.start_qc`; PASS rules, tagging and the job's stage stay in
the Quality Inspection events. Every call runs as the logged-in user, is limited to the
supervisor's own jobs, and sends only the checklist, never other inspection fields.
"""

import frappe
from frappe import _

from coach_works.services.quality import NOT_OK, QC_STAGE, RESULT_STATUS, start_qc
from coach_works.worker_app.api import _photo_upload, _vehicles
from coach_works.worker_app.queue import lock_row
from coach_works.worker_app.supervisor import _supervisor, scope_filters
from coach_works.worker_app.supervisor_actions import replayable_once

OK = "Accepted"
# the phone's mark -> the reading's status
MARK_STATUS = {"OK": OK, "NOT OK": NOT_OK}
STATUS_MARK = {status: mark for mark, status in MARK_STATUS.items()}


def _job_filters(employee: str) -> dict:
	"""The Coach Job filters of this supervisor's scope: the card scope, on the job's own fields."""
	cards = scope_filters(employee)
	filters = {"company": cards["company"]}
	if "coach_supervisor" in cards:
		filters["supervisor"] = cards["coach_supervisor"]
	return filters


def _scoped_job(job: str):
	"""The Coach Job, when it is within the supervisor's scope; otherwise "This job is not yours."."""
	_user, employee = _supervisor()
	doc = frappe.get_doc("Coach Job", job)
	doc.check_permission("read")
	for field, wanted in _job_filters(employee).items():
		if doc.get(field) != wanted:
			frappe.throw(_("This job is not yours."), frappe.PermissionError)
	return doc


def _scoped_inspection(inspection: str):
	"""The Quality Inspection of a job within scope."""
	_supervisor()
	qi = frappe.get_doc("Quality Inspection", inspection)
	if not qi.get("coach_job"):
		frappe.throw(_("This job is not yours."), frappe.PermissionError)
	_scoped_job(qi.coach_job)
	qi.check_permission("read")
	return qi


def _require_draft(qi) -> None:
	if qi.docstatus != 0:
		frappe.throw(_("This Quality Check is already submitted."))


def _reading(qi, name: str):
	row = next((row for row in qi.readings if row.name == name), None)
	if not row:
		frappe.throw(_("This point is not on this checklist. Open the checklist again."))
	return row


def _apply(qi, marks: str | list) -> int:
	"""Set each mark on its reading; a blank mark leaves the reading as it is. Returns how many."""
	count = 0
	for mark in frappe.parse_json(marks) or []:
		row = _reading(qi, mark.get("reading"))
		status = mark.get("status")
		if not status:
			continue
		if status not in MARK_STATUS:
			frappe.throw(_("Choose OK or NOT OK."))
		row.status = MARK_STATUS[status]
		if row.status == OK:
			row.photo = None
		count += 1
	return count


def _job_card(inspection: str) -> str | None:
	"""The inspection's Job Card, for the action log."""
	reference = frappe.db.get_value(
		"Quality Inspection", inspection, ["reference_type", "reference_name"], as_dict=True
	)
	return reference.reference_name if reference and reference.reference_type == "Job Card" else None


def _drafts(jobs: list[str]) -> dict:
	"""job -> its newest draft Quality Inspection."""
	if not jobs:
		return {}
	rows = frappe.get_list(
		"Quality Inspection",
		filters={"coach_job": ["in", jobs], "docstatus": 0},
		fields=["name", "coach_job"],
		order_by="creation asc",
		limit_page_length=0,
	)
	# oldest first, so the newest of a job is the one kept
	return {row.coach_job: row.name for row in rows}


def _last_results(jobs: list[str]) -> dict:
	"""job -> the overall result of its newest submitted Quality Inspection."""
	if not jobs:
		return {}
	rows = frappe.get_list(
		"Quality Inspection",
		filters={"coach_job": ["in", jobs], "docstatus": 1},
		fields=["coach_job", "overall_result"],
		order_by="creation asc",
		limit_page_length=0,
	)
	# oldest first, so the newest of a job is the one kept
	return {row.coach_job: row.overall_result for row in rows}


def _latest_draft(job: str) -> str | None:
	"""The job's newest draft, also one committed after this request began (a locking read)."""
	rows = frappe.db.get_values(
		"Quality Inspection",
		{"coach_job": job, "docstatus": 0},
		["name", "creation"],
		as_dict=True,
		# sorted here: ORDER BY creation could walk, and lock, every inspection
		order_by=None,
		for_update=True,
	)
	return max(rows, key=lambda row: row.creation).name if rows else None


@frappe.whitelist(methods=["POST"])
def qc_jobs() -> dict:
	"""The supervisor's jobs at Quality Check, with how far each open draft is marked and the result
	of the last submitted check. Creates nothing."""
	_user, employee = _supervisor()
	jobs = frappe.get_list(
		"Coach Job",
		filters={**_job_filters(employee), "stage": QC_STAGE},
		pluck="name",
		order_by="modified desc",
		limit_page_length=0,
	)
	drafts = _drafts(jobs)
	statuses: dict[str, list] = {name: [] for name in drafts.values()}
	if drafts:
		for row in frappe.get_list(
			"Quality Inspection Reading",
			parent_doctype="Quality Inspection",
			filters={"parenttype": "Quality Inspection", "parent": ["in", list(statuses)]},
			fields=["parent", "status"],
			limit_page_length=0,
		):
			statuses[row.parent].append(row.status)
	vehicles = _vehicles(jobs)
	last_results = _last_results(jobs)

	result = []
	for job in jobs:
		draft = drafts.get(job)
		result.append(
			{
				"job": job,
				"vehicle": vehicles.get(job),
				"inspection": draft,
				"marked": sum(status in STATUS_MARK for status in statuses[draft]) if draft else None,
				"total": len(statuses[draft]) if draft else None,
				"last_result": last_results.get(job) or None,
			}
		)
	return {"jobs": result}


@frappe.whitelist(methods=["POST"])
def open_qc(job: str) -> dict:
	"""The job's checklist by section, from its open draft or a new one."""
	# two of these at once take turns, so the second finds the draft the first one made
	lock_row("Coach Job", job)
	job_doc = _scoped_job(job)
	draft = _latest_draft(job)
	if draft and job_doc.stage == QC_STAGE:
		qi = frappe.get_doc("Quality Inspection", draft)
		qi.check_permission("read")
	else:
		# makes the draft, or refuses a job that is not at Quality Check
		qi = frappe.get_doc("Quality Inspection", start_qc(job))

	sections: dict[str, list] = {}
	for row in qi.readings:
		sections.setdefault(row.parameter_group or "", []).append(
			{
				"reading": row.name,
				"point": row.specification,
				"status": STATUS_MARK.get(row.status, ""),
				"photo": row.photo or None,
			}
		)
	return {
		"inspection": qi.name,
		"job": job,
		"vehicle": _vehicles([job]).get(job),
		"sections": [{"section": section, "points": points} for section, points in sections.items()],
	}


@frappe.whitelist(methods=["POST"])
def save_qc(inspection: str, marks: str | list, client_id: str, phone_now: str | None = None) -> dict:
	"""Store the marks on the draft; `marks` is [{reading, status: "OK"|"NOT OK"|""}].

	With no marks it only clears a result picked on the desk, which would refuse a photo."""
	lock_row("Quality Inspection", inspection)

	def run() -> dict:
		qi = frappe.get_doc("Quality Inspection", inspection)
		_require_draft(qi)
		saved = _apply(qi, marks)
		# a result picked on the desk but not submitted: PASS would refuse every save with a NOT OK point
		qi.overall_result = ""
		qi.save()
		return {"saved": saved}

	return replayable_once(
		client_id, "qc_save", _job_card(inspection), lambda: _scoped_inspection(inspection), run
	)


@frappe.whitelist(methods=["POST"])
def submit_qc(
	inspection: str, marks: str | list, result: str, client_id: str, phone_now: str | None = None
) -> dict:
	"""Store the marks, then submit with the overall result. A refused submit keeps the marks."""
	lock_row("Quality Inspection", inspection)
	_user, employee = _supervisor()

	def save_marks() -> None:
		# outside once(), so its rollback of a refused submit does not undo them. Without the
		# overall result: a PASS with a NOT OK point is refused on any save.
		qi = _scoped_inspection(inspection)
		if qi.docstatus != 0:
			return
		_apply(qi, marks)
		qi.overall_result = ""
		qi.save()

	def run() -> dict:
		qi = frappe.get_doc("Quality Inspection", inspection)
		_require_draft(qi)
		# additional work may have started since the checklist was opened; a PASS would not move the job
		stage = frappe.db.get_value("Coach Job", qi.coach_job, "stage")
		if stage != QC_STAGE:
			frappe.throw(
				_("Quality Check can be submitted when all the work is finished. This job is at {0}.").format(
					frappe.bold(_(stage))
				)
			)
		if any(row.status not in STATUS_MARK for row in qi.readings):
			frappe.throw(_("Mark every point first."))
		if result not in RESULT_STATUS:
			frappe.throw(_("Pick the Overall Result: PASS, FAIL or REWORK REQUIRED."))
		qi.overall_result = result
		qi.qc_approved_by = employee
		qi.submit()
		return {"status": qi.status, "result": qi.overall_result}

	return replayable_once(client_id, "qc_submit", _job_card(inspection), save_marks, run)


@frappe.whitelist(methods=["POST"])
def attach_qc_photo(inspection: str, reading: str) -> dict:
	"""The photo of a NOT OK point. Not run through once(): a resend only replaces the photo."""
	lock_row("Quality Inspection", inspection)
	qi = _scoped_inspection(inspection)
	_require_draft(qi)
	row = _reading(qi, reading)
	if row.status != NOT_OK:
		frappe.throw(_("A photo goes only with a NOT OK point."))
	file = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"{row.name}.jpg",
			"attached_to_doctype": "Quality Inspection",
			"attached_to_name": qi.name,
			"is_private": 1,
			"content": _photo_upload(),
		}
	).insert()
	row.photo = file.file_url
	qi.save()
	return {"photo": file.file_url}
