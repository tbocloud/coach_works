"""The worker API: the cards a worker may work on, and Start, Stop and a photo for a time log.

Every call runs as the logged-in user: Job Cards are read with `frappe.get_list` and written with
`Job Card.save()`, so ERPNext's checks and coach_works' time-log validation (events.py) all run.
Nothing here returns a price, cost, rate or amount.
"""

import io
import json
from contextlib import contextmanager

import frappe
from frappe import _
from frappe.query_builder.functions import IfNull, Sum
from frappe.utils import cint, flt, get_datetime, getdate, now_datetime

from coach_works.events import _work_done_options
from coach_works.services.access import worker_place
from coach_works.services.production import finish_card
from coach_works.worker_app.auth import app_role, employee_of
from coach_works.worker_app.queue import PHOTO_SUFFIX, canonical_id, corrected, lock_row, once

CLOSED_STATUSES = ("Completed", "Cancelled")
MAX_PHOTO_BYTES = 2 * 1024 * 1024
# a small file can claim a huge picture; it is refused before it is decoded
MAX_PHOTO_PIXELS = 25_000_000
PHOTO_FORMATS = ("JPEG", "PNG", "WEBP")
JPEG_QUALITY = 85
CARD_FIELDS = [
	"name",
	"coach_job",
	"operation",
	"workstation",
	"work_order",
	"sequence_id",
	"track_semi_finished_goods",
	"is_corrective_job_card",
	"is_subcontracted",
	"skip_material_transfer",
	"transferred_qty",
	"remarks",
]


@contextmanager
def app_saves():
	"""Let a worker-only user's Job Card saves through `job_card_validate` for this call only."""
	before = frappe.flags.cw_app
	frappe.flags.cw_app = True
	try:
		yield
	finally:
		frappe.flags.cw_app = before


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


def lock_employee(employee: str) -> None:
	"""Hold the Employee row until the transaction ends, so two writes of one worker's time logs
	(two Starts sent at once, or a Start and a supervisor's log) take turns."""
	frappe.db.get_value("Employee", employee, "name", for_update=True)


def running_logs(employee: str) -> list:
	"""The employee's running logs (job_card, row, from_time) on draft, unfinished cards, oldest first.

	A locking read: under REPEATABLE READ a plain read could miss a row another request just wrote.
	"""
	log = frappe.qb.DocType("Job Card Time Log")
	card = frappe.qb.DocType("Job Card")
	return (
		frappe.qb.from_(log)
		.join(card)
		.on(log.parent == card.name)
		.select(card.name.as_("job_card"), log.name.as_("row"), log.from_time)
		.where(
			(log.parenttype == "Job Card")
			& (log.employee == employee)
			& log.from_time.isnotnull()
			& log.to_time.isnull()
			& (card.docstatus == 0)
			& card.status.notin(CLOSED_STATUSES)
		)
		.orderby(log.from_time)
		.orderby(log.creation)
		.for_update()
	).run(as_dict=True)


def running_log(employee: str) -> tuple[str, str] | None:
	"""(job_card, time-log row name) of the employee's newest running log, or None."""
	rows = running_logs(employee)
	return (rows[-1].job_card, rows[-1].row) if rows else None


def _close_running(rows: list, end) -> None:
	"""Close running logs one after another: each at the next one's start, the last at `end`.

	ERPNext refuses two closed logs of one employee that overlap, so two left open by mistake
	cannot both end at `end`. A card that cannot be saved stops the Start.
	"""
	if not rows:
		return
	ends = [row.from_time for row in rows[1:]] + [end]
	by_card: dict[str, dict] = {}
	for row, to_time in zip(rows, ends, strict=True):
		by_card.setdefault(row.job_card, {})[row.row] = to_time
	for job_card, to_times in by_card.items():
		card = frappe.get_doc("Job Card", job_card)
		for name, to_time in to_times.items():
			_row(card, name).to_time = to_time
		try:
			card.save()
		except frappe.TimestampMismatchError:
			# changed by someone else just now: once() has the phone send this Start again
			raise
		except frappe.ValidationError:
			frappe.throw(_("Your earlier job could not be stopped. Ask your supervisor."))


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


def _vehicles(coach_jobs: list[str]) -> dict:
	"""The vehicle text of each job, read in two queries."""
	if not coach_jobs:
		return {}
	jobs = frappe.get_all(
		"Coach Job",
		filters={"name": ["in", list(set(coach_jobs))]},
		fields=["name", "title", "customer_vehicle"],
	)
	vehicles = [job.customer_vehicle for job in jobs if job.customer_vehicle]
	registrations = dict(
		frappe.get_all(
			"Customer Vehicle",
			filters={"name": ["in", vehicles]},
			fields=["name", "registration_no"],
			as_list=True,
		)
		if vehicles
		else []
	)
	return {job.name: registrations.get(job.customer_vehicle) or job.title for job in jobs}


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


def card_view(
	card: dict,
	logs: list,
	vehicles: dict | None = None,
	orders: dict | None = None,
	options: dict | None = None,
) -> dict:
	"""What the phone shows for one card. `card` has the CARD_FIELDS; `logs` are the time-log rows
	(from_time, to_time) to count, usually one worker's. `vehicles`, `orders` and `options` are
	caches shared by the calls for one list."""
	options = {} if options is None else options
	operation = card.get("operation")
	if operation not in options:
		options[operation] = _work_done_options(operation)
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
		"work_done_options": options[operation],
		"blocked_by": blocked_by(card, orders),
		"is_subcontracted": cint(card.get("is_subcontracted")),
		"skip_material_transfer": cint(card.get("skip_material_transfer")),
		"materials_issued": flt(card.get("transferred_qty")) > 0,
		"is_rework": cint(card.get("is_corrective_job_card")),
		# what to fix, one line per point
		"to_fix": (card.get("remarks") or "").splitlines() if card.get("is_corrective_job_card") else [],
		"worked": any(row.get("to_time") for row in logs),
	}


@frappe.whitelist(methods=["POST"])
def my_cards() -> dict:
	"""The cards this user may work on: running first, then worked on today, then the latest changed."""
	user, employee = _app_user()
	company = frappe.db.get_value("Employee", employee, "company")
	cards = frappe.get_list(
		"Job Card",
		filters={"docstatus": 0, "status": ["not in", CLOSED_STATUSES], "company": company},
		fields=CARD_FIELDS,
		order_by="modified desc",
		limit_page_length=0,
	)
	logs = employee_logs(employee, [card.name for card in cards])
	vehicles = _vehicles([card.coach_job for card in cards if card.coach_job])
	orders: dict = {}
	options: dict = {}
	views = [card_view(card, logs[card.name], vehicles, orders, options) for card in cards]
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
		lock_employee(employee)
		when = corrected(at, phone_now)
		card = _open_card(job_card)
		running = running_logs(employee)
		if running and running[-1].job_card == card.name:
			# already running here; any older log left open elsewhere ends where this one began
			_close_running(running[:-1], running[-1].from_time)
			return {"already_running": True, "stopped": None}
		if earlier := blocked_by(card):
			frappe.throw(_("First finish {0}.").format(earlier))
		stopped = running[-1].job_card if running else None
		_close_running(running, when)
		card = _open_card(job_card)
		card.append("time_logs", {"employee": employee, "from_time": when, "completed_qty": 0})
		card.save()
		if card.status != "Work In Progress":
			card.db_set("status", "Work In Progress")
		return {"stopped": stopped}

	with app_saves():
		return once(client_id, "start", job_card, run)


@frappe.whitelist(methods=["POST"])
def stop(
	job_card: str, client_id: str, at: str, phone_now: str, work_done: str, remark: str | None = None
) -> dict:
	"""Stop the employee's running log on this card, with what was done and a remark."""
	_user, employee = _app_user()

	def run() -> dict:
		lock_employee(employee)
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

	with app_saves():
		return once(client_id, "stop", job_card, run)


@frappe.whitelist(methods=["POST"])
def finish_rework(job_card: str, client_id: str, phone_now: str | None = None) -> dict:
	"""The worker's "Rework done": closes a rework card they worked on, once nobody is working on it.

	Finishing a normal card stays with the supervisor."""
	_user, employee = _app_user()
	lock_row("Job Card", job_card)

	def run() -> dict:
		card = _open_card(job_card)
		if not card.is_corrective_job_card:
			frappe.throw(_("Only your supervisor can finish this."), frappe.PermissionError)
		if not any(row.employee == employee for row in card.time_logs):
			frappe.throw(_("Start this work first."))
		running = {row.employee for row in card.time_logs if row.from_time and not row.to_time}
		if employee in running:
			frappe.throw(_("Stop your work first."))
		if running:
			names = [frappe.db.get_value("Employee", name, "employee_name") or name for name in running]
			frappe.throw(_("{0} is still working on this.").format(", ".join(sorted(names))))
		# a worker may not submit Job Cards; the checks above allow this one
		card.flags.ignore_permissions = True
		finish_card(card)
		return {}

	with app_saves():
		return once(client_id, "finish", job_card, run)


def _photo_upload() -> bytes:
	"""The posted image, turned upright and saved again as JPEG: EXIF data (GPS too) is dropped."""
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
	from PIL import Image, ImageOps

	try:
		image = Image.open(io.BytesIO(content))
		if image.width * image.height > MAX_PHOTO_PIXELS:
			raise ValueError("too many pixels")
		image.verify()
		# verify() leaves the image unusable, so it is opened again to be saved
		image = Image.open(io.BytesIO(content))
		if image.format not in PHOTO_FORMATS:
			raise ValueError(image.format)
		image = ImageOps.exif_transpose(image).convert("RGB")
		output = io.BytesIO()
		image.save(output, "JPEG", quality=JPEG_QUALITY)
	except Exception:
		frappe.throw(_("Only a photo can be added."))
	return output.getvalue()


@frappe.whitelist(methods=["POST"])
def attach_photo(stop_client_id: str) -> dict:
	"""Attach a photo to the time log of the user's own `stop` or `log` action `stop_client_id`."""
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
		if stop_action.action not in ("stop", "log") or stop_action.status != "done" or not log:
			frappe.throw(_("This photo has no work entry to go with it."))
		content = _photo_upload()
		card = _open_card(stop_action.job_card)
		row = _row(card, log)
		if not row:
			frappe.throw(_("This photo has no work entry to go with it."))
		file = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": f"{log}.jpg",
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
	with app_saves():
		return once(stop_client_id + PHOTO_SUFFIX, "photo", job_card, run)
