"""Rework after a Quality Check: each operation with NOT OK points gets a rework Job Card.

A rework card is ERPNext's corrective Job Card on the job's own Work Order: it takes time logs but
moves no materials and makes no output. The people who worked on the operation see it in the phone
app (services/access.py). While one is open the job is In Work; the last one finished brings the job
back to Quality Check.
"""

import frappe
from frappe import _

from coach_works.services.quality import NOT_OK, final_job_card
from coach_works.services.stage import set_stage

WORK_STAGE = "In Work"
CARD_FIELDS = [
	"name",
	"work_order",
	"operation",
	"operation_id",
	"operation_row_id",
	"sequence_id",
	"workstation",
	"company",
	"for_quantity",
	"hour_rate",
]


def start_rework(qi) -> list:
	"""Make the rework cards of a submitted inspection and move its job back to work.

	Without a NOT OK point there is nothing to give out, and the job stays at Quality Check.
	"""
	points: dict[str, list[str]] = {}
	for reading in qi.readings:
		if reading.status == NOT_OK:
			points.setdefault(reading.responsible_operation or "", []).append(reading.specification)
	if not points:
		return []

	job = frappe.get_doc("Coach Job", qi.coach_job)
	# the inspector may submit the check, so its cards follow: they are read and made without asking again
	originals = {}
	for card in frappe.get_all(
		"Job Card",
		filters={"coach_job": job.name, "docstatus": 1, "is_corrective_job_card": 0},
		fields=CARD_FIELDS,
		order_by="creation asc",
	):
		# the job's own build comes before additional work
		originals.setdefault(card.operation, card)

	by_card: dict[str, tuple] = {}
	for operation, names in points.items():
		# nobody did this operation on the job (or the point has none): the last operation takes it
		card = originals.get(operation) or frappe.db.get_value(
			"Job Card", final_job_card(job), CARD_FIELDS, as_dict=True
		)
		by_card.setdefault(card.name, (card, []))[1].extend(names)

	made = [_make_card(qi, card, names) for card, names in by_card.values()]
	set_stage(job, WORK_STAGE)
	return made


def _make_card(qi, original, points: list[str]):
	values = {field: original[field] for field in CARD_FIELDS if field != "name"}
	lines = [_("To fix after Quality Check {0}:").format(qi.name), *(f"- {point}" for point in points)]
	card = frappe.get_doc(
		{
			"doctype": "Job Card",
			**values,
			"is_corrective_job_card": 1,
			"for_job_card": original.name,
			"for_operation": original.operation,
			"skip_material_transfer": 1,
			"remarks": "\n".join(lines),
		}
	)
	return card.insert(ignore_permissions=True)


def has_open_rework(job: str) -> bool:
	"""Is a rework card of the job still open?

	Two last cards finished at once must not each take the other for open, so the job is locked and
	the cards are read with locking reads, by name only.
	"""
	names = frappe.get_all(
		"Job Card", filters={"coach_job": job, "is_corrective_job_card": 1, "docstatus": 0}, pluck="name"
	)
	if not names:
		return False
	frappe.db.get_value("Coach Job", job, "name", for_update=True)
	return any(frappe.db.get_value("Job Card", name, "docstatus", for_update=True) == 0 for name in names)
