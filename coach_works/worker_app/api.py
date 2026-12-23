"""The worker API: the cards a worker may work on, and Start, Stop and a photo for a time log.

Every call runs as the logged-in user: Job Cards are read with `frappe.get_list` and written with
`Job Card.save()`, so ERPNext's checks and coach_works' time-log validation (events.py) all run.
Nothing here returns a price, cost, rate or amount.
"""

import io
import json

import frappe
from frappe import _
from frappe.query_builder import Order
from frappe.query_builder.functions import IfNull, Sum
from frappe.utils import cint, flt, get_datetime, getdate, now_datetime

from coach_works.events import _work_done_options
from coach_works.services.access import worker_place
from coach_works.worker_app.auth import app_role, employee_of
from coach_works.worker_app.queue import PHOTO_SUFFIX, canonical_id, corrected, once

CLOSED_STATUSES = ("Completed", "Cancelled")
MAX_PHOTO_BYTES = 2 * 1024 * 1024
PHOTO_FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
CARD_FIELDS = [
	"name",
	"coach_job",
	"operation",
	"workstation",
	"work_order",
	"sequence_id",
	"track_semi_finished_goods",
	"is_corrective_job_card",
]


def _app_user() -> tuple[str, str]:
	"""(user, employee) of a worker or supervisor of the app; anyone else is refused."""
	user = frappe.session.user
	employee = employee_of(user)
	if app_role(user) is None or not employee:
		frappe.throw(_("This app is for workshop staff."), frappe.PermissionError)
	return user, employee


def _open_card(job_card: str):
	"""The draft, unfinished Job Card, which the user may write."""
	card = frappe.get_doc("Job Card", job_card)
	if card.docstatus != 0 or card.status in CLOSED_STATUSES:
		frappe.throw(_("This job is already finished."))
	card.check_permission("write")
	return card


def _row(card, row_name: str):
	return next((row for row in card.time_logs if row.name == row_name), None)


def running_log(employee: str) -> tuple[str, str] | None:
	"""(job_card, time-log row name) of the employee's running log on a draft card, or None."""
	log = frappe.qb.DocType("Job Card Time Log")
	card = frappe.qb.DocType("Job Card")
	rows = (
		frappe.qb.from_(log)
		.join(card)
		.on(log.parent == card.name)
		.select(card.name, log.name)
		.where(
			(log.parenttype == "Job Card")
			& (log.employee == employee)
			& log.from_time.isnotnull()
			& log.to_time.isnull()
			& (card.docstatus == 0)
		)
		.orderby(log.from_time, order=Order.desc)
		.limit(1)
	).run()
	return (rows[0][0], rows[0][1]) if rows else None


def _order_progress(work_order: str, cache: dict) -> tuple[list, dict]:
	"""A Work Order's submitted operations, and the qty made by its submitted Job Cards per operation."""
	if work_order not in cache:
		operations = frappe.get_all(
			"Work Order Operation",
			filters={"parent": work_order, "parenttype": "Work Order", "docstatus": 1},
			fields=["name", "operation", "sequence_id", "completed_qty"],
			order_by="sequence_id asc, idx asc",
		)
		job_card = frappe.qb.DocType("Job Card")
		made = (
			frappe.qb.from_(job_card)
			.select(job_card.operation_id, Sum(job_card.manufactured_qty))
			.where(
				(job_card.work_order == work_order)
				& (job_card.docstatus == 1)
				& (IfNull(job_card.is_corrective_job_card, 0) == 0)
			)
			.groupby(job_card.operation_id)
		).run()
		cache[work_order] = (operations, dict(made))
	return cache[work_order]


def blocked_by(card, cache: dict | None = None) -> str | None:
	"""The earlier operation ERPNext wants finished before this card can be saved, or None.

	The same rule as v16 `JobCard.validate_sequence_id`: every operation with a lower sequence_id
	must have made something (semi-finished goods: the manufactured qty of its submitted Job Cards;
	otherwise: the operation's completed qty).
	"""
	if card.get("is_corrective_job_card") or not (card.get("work_order") and card.get("sequence_id")):
		return None
	operations, made = _order_progress(card.get("work_order"), {} if cache is None else cache)
	for operation in operations:
		if cint(operation.sequence_id) >= cint(card.get("sequence_id")):
			continue
		done = made.get(operation.name) if card.get("track_semi_finished_goods") else operation.completed_qty
		if not flt(done):
			return operation.operation
	return None


def _vehicle(coach_job: str | None, cache: dict) -> str | None:
	"""The job's vehicle registration, or the job's title when there is none."""
	if not coach_job:
		return None
	if coach_job not in cache:
		title, vehicle = frappe.db.get_value("Coach Job", coach_job, ["title", "customer_vehicle"]) or (
			None,
			None,
		)
		registration = vehicle and frappe.db.get_value("Customer Vehicle", vehicle, "registration_no")
		cache[coach_job] = registration or title
	return cache[coach_job]


def employee_logs(employee: str, job_cards: list[str]) -> dict[str, list]:
	"""The employee's time-log rows on these cards, by card."""
	by_card: dict[str, list] = {name: [] for name in job_cards}
	if not job_cards:
		return by_card
	for row in frappe.get_all(
		"Job Card Time Log",
		filters={"parenttype": "Job Card", "parent": ["in", job_cards], "employee": employee},
		fields=["parent", "from_time", "to_time"],
	):
		by_card[row.parent].append(row)
	return by_card


def card_view(card: dict, logs: list, vehicles: dict | None = None, orders: dict | None = None) -> dict:
	"""What the phone shows for one card. `card` has the CARD_FIELDS; `logs` are the time-log rows
	(from_time, to_time) to count, usually one worker's. `vehicles` and `orders` are caches shared
	by the calls for one list."""
	now = now_datetime()
	day_start = get_datetime(getdate(now))
	running_since, seconds = None, 0.0
	for row in logs:
		if not row.get("from_time"):
			continue
		start = get_datetime(row.from_time)
		if not row.get("to_time"):
			running_since = str(start)
		end = get_datetime(row.to_time) if row.get("to_time") else now
		start = max(start, day_start)
		if end > start:
			seconds += (end - start).total_seconds()
	return {
		"job_card": card["name"],
		"job": card.get("coach_job"),
		"vehicle": _vehicle(card.get("coach_job"), {} if vehicles is None else vehicles),
		"operation": card.get("operation"),
		"workstation": card.get("workstation"),
		"running_since": running_since,
		"minutes_today": int(seconds // 60),
		"work_done_options": _work_done_options(card.get("operation")),
		"blocked_by": blocked_by(card, orders),
	}


@frappe.whitelist(methods=["POST"])
def my_cards() -> dict:
	"""The cards this user may work on: running first, then worked on today, then the latest changed."""
	user, employee = _app_user()
	cards = frappe.get_list(
		"Job Card",
		filters={"docstatus": 0, "status": ["not in", CLOSED_STATUSES]},
		fields=CARD_FIELDS,
		order_by="modified desc",
		limit_page_length=0,
	)
	logs = employee_logs(employee, [card.name for card in cards])
	vehicles: dict = {}
	orders: dict = {}
	views = [card_view(card, logs[card.name], vehicles, orders) for card in cards]
	# a stable sort keeps the modified order inside each group
	views.sort(key=lambda view: (view["running_since"] is None, view["minutes_today"] == 0))
	return {
		"employee": employee,
		"name": frappe.db.get_value("Employee", employee, "employee_name"),
		"place": worker_place(user),
		"cards": views,
	}


@frappe.whitelist(methods=["POST"])
def start(job_card: str, client_id: str, at: str, phone_now: str) -> dict:
	"""Start work on a card; the employee's running log, on any card, stops at the same moment."""
	_user, employee = _app_user()

	def run() -> dict:
		when = corrected(at, phone_now)
		card = _open_card(job_card)
		running = running_log(employee)
		if running and running[0] == card.name:
			return {"already_running": True, "stopped": None}
		if earlier := blocked_by(card):
			frappe.throw(_("First finish {0}.").format(earlier))
		stopped = None
		if running:
			other_name, row_name = running
			other = frappe.get_doc("Job Card", other_name)
			_row(other, row_name).to_time = when
			other.save()
			stopped = other_name
		card.append("time_logs", {"employee": employee, "from_time": when, "completed_qty": 0})
		card.save()
		if card.status != "Work In Progress":
			card.db_set("status", "Work In Progress")
		return {"stopped": stopped}

	return once(client_id, "start", job_card, run)


@frappe.whitelist(methods=["POST"])
def stop(
	job_card: str, client_id: str, at: str, phone_now: str, work_done: str, remark: str | None = None
) -> dict:
	"""Stop the employee's running log on this card, with what was done and a remark."""
	_user, employee = _app_user()

	def run() -> dict:
		when = corrected(at, phone_now)
		card = _open_card(job_card)
		row = next(
			(row for row in card.time_logs if row.employee == employee and row.from_time and not row.to_time),
			None,
		)
		if not row:
			frappe.throw(_("This job was already stopped."))
		if not (work_done or "").strip() and _work_done_options(card.operation):
			frappe.throw(_("Choose what you did."))
		row.to_time = when
		row.work_done = work_done
		row.remarks = remark
		card.save()
		return {"log": row.name}

	return once(client_id, "stop", job_card, run)


def _photo_upload() -> tuple[bytes, str]:
	"""The posted image file and its extension; anything else is refused."""
	request = getattr(frappe.local, "request", None)
	files = getattr(request, "files", None)
	upload = files.get("file") if files else None
	if not upload:
		frappe.throw(_("No photo was sent."))
	content = upload.stream.read(MAX_PHOTO_BYTES + 1)
	if len(content) > MAX_PHOTO_BYTES:
		frappe.throw(_("The photo is too big. The most is 2 MB."))
	if not (upload.mimetype or "").startswith("image/"):
		frappe.throw(_("Only a photo can be added."))
	from PIL import Image

	try:
		image = Image.open(io.BytesIO(content))
		image.verify()
	except Exception:
		frappe.throw(_("Only a photo can be added."))
	extension = PHOTO_FORMATS.get(image.format)
	if not extension:
		frappe.throw(_("Only a photo can be added."))
	return content, extension


@frappe.whitelist(methods=["POST"])
def attach_photo(stop_client_id: str) -> dict:
	"""Attach a photo to the time log closed by the stop action `stop_client_id`."""
	user, _employee = _app_user()
	stop_client_id = canonical_id(stop_client_id)
	stop_action = frappe.db.get_value(
		"Worker App Action",
		stop_client_id,
		["user", "action", "status", "result", "job_card"],
		as_dict=True,
	)

	def run() -> dict:
		if not stop_action or stop_action.user != user:
			frappe.throw(_("This action could not be found."))
		log = json.loads(stop_action.result or "{}").get("log")
		if stop_action.action != "stop" or stop_action.status != "done" or not log:
			frappe.throw(_("This photo has no stopped job to go with it."))
		content, extension = _photo_upload()
		card = _open_card(stop_action.job_card)
		row = _row(card, log)
		if not row:
			frappe.throw(_("This photo has no stopped job to go with it."))
		file = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": f"{log}.{extension}",
				"attached_to_doctype": "Job Card",
				"attached_to_name": card.name,
				"is_private": 1,
				"content": content,
			}
		).insert()
		row.photo = file.file_url
		card.save()
		return {"photo": file.file_url}

	job_card = stop_action.job_card if stop_action else None
	return once(stop_client_id + PHOTO_SUFFIX, "photo", job_card, run)
