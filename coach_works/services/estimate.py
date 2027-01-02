"""Shared checks and arithmetic for Build Template and Build Estimate."""

import frappe
from frappe import _
from frappe.model import child_table_fields, default_fields
from frappe.utils import flt


def validate_lines(doc) -> None:
	"""Validate the operation, material and quote line tables of a Build Template or Build Estimate.

	Only hard errors block a save. Missing body-work line or supplier is a warning here and is
	enforced by require_body_work_line / require_subcontract_suppliers when the next step runs.
	"""
	seen = set()
	for row in doc.get("operations") or []:
		if row.operation in seen:
			frappe.throw(
				_("Row {0}: operation {1} is listed twice. Use one row per operation.").format(
					row.idx, frappe.bold(row.operation)
				),
				title=_("Duplicate operation"),
			)
		seen.add(row.operation)

	for row in doc.get("materials") or []:
		if row.operation and row.operation not in seen:
			frappe.throw(
				_("Row {0}: operation {1} is not in the Operations table").format(
					row.idx, frappe.bold(row.operation)
				),
				title=_("Material for unknown operation"),
			)

	quote_lines = doc.get("quote_lines") or []
	body_work = [row for row in quote_lines if row.is_body_work]
	if len(body_work) > 1:
		frappe.throw(
			_("Mark only one quotation line as Body Work. Found {0}.").format(len(body_work)),
			title=_("Body Work line"),
		)
	if quote_lines and not body_work:
		frappe.msgprint(
			_("No quotation line is marked as Body Work yet. It is needed before quoting."),
			alert=True,
			indicator="orange",
		)

	if doc.doctype == "Build Estimate" and (warning := first_operation_warning(doc)):
		frappe.msgprint(warning, alert=True, indicator="orange")

	if doc.doctype == "Build Estimate" and _missing_suppliers(doc):
		frappe.msgprint(
			_("Some subcontracted operations have no supplier yet. It is needed before work starts."),
			alert=True,
			indicator="orange",
		)


def first_operation_warning(doc) -> str | None:
	"""A message when the first operation has no materials: work cannot start from such an estimate.

	ERPNext 16 needs the first step of a tracked build to use materials. Materials with no
	operation count for the first operation (Start Work puts them there).
	"""
	operations = sorted(doc.get("operations") or [], key=lambda r: r.idx)
	if not operations or not operations[0].operation:
		return None
	first = operations[0].operation
	for row in doc.get("materials") or []:
		if row.item_code and flt(row.qty) > 0 and (row.operation or first) == first:
			return None
	return _(
		"The first job, {0}, has no materials. Add its materials in the estimate, or move a job that uses materials to the top."
	).format(first)


def _missing_suppliers(doc) -> list:
	return [r for r in doc.get("operations") or [] if r.execution == "Subcontract" and not r.supplier]


def require_body_work_line(doc) -> None:
	"""Throw unless exactly one quotation line is marked Body Work."""
	count = len([r for r in doc.get("quote_lines") or [] if r.is_body_work])
	if count != 1:
		frappe.throw(
			_("Mark exactly one quotation line as Body Work. Found {0}.").format(count),
			title=_("Body Work line"),
		)


def require_subcontract_suppliers(doc) -> None:
	"""Throw if any subcontracted operation has no supplier."""
	for row in _missing_suppliers(doc):
		frappe.throw(
			_("Row {0}: choose a supplier for the subcontracted operation {1}").format(
				row.idx, frappe.bold(row.operation)
			),
			title=_("Supplier missing"),
		)


def compute_row_amounts(doc) -> None:
	"""Fill labour_cost on operations and amount on materials."""
	for row in doc.get("operations") or []:
		in_house = (row.execution or "In-house") == "In-house"
		row.labour_cost = flt(row.planned_hours) * flt(row.labour_rate) if in_house else 0
	for row in doc.get("materials") or []:
		row.amount = flt(row.qty) * flt(row.rate)


GST_DIVISOR = 1.18
CHILD_TABLES = ("operations", "materials", "quote_lines")
_ROW_SKIP = frozenset(default_fields) | frozenset(child_table_fields)


def net_rate(line) -> float:
	"""The GST-exclusive rate of a quotation line."""
	rate = flt(line.get("rate"))
	if line.get("price_includes_gst"):
		return flt(round(rate / GST_DIVISOR, 2))
	return rate


def compute_totals(doc) -> None:
	"""Fill the cost, price and margin totals of a Build Estimate."""
	doc.labour_cost = sum(
		flt(r.planned_hours) * flt(r.labour_rate)
		for r in doc.get("operations") or []
		if (r.execution or "In-house") == "In-house"
	)
	doc.subcontract_cost = sum(
		flt(r.subcontract_rate) for r in doc.get("operations") or [] if r.execution == "Subcontract"
	)
	doc.material_cost = sum(flt(r.qty) * flt(r.rate) for r in doc.get("materials") or [])
	direct = flt(doc.material_cost) + flt(doc.labour_cost) + flt(doc.subcontract_cost)
	doc.overhead_amount = direct * flt(doc.overhead_percent) / 100
	doc.total_cost = direct + flt(doc.overhead_amount)
	doc.quoted_price = flt(sum(flt(r.qty) * net_rate(r) for r in doc.get("quote_lines") or []))
	doc.margin = flt(doc.quoted_price) - flt(doc.total_cost)
	doc.margin_percent = flt(doc.margin) / flt(doc.quoted_price) * 100 if doc.quoted_price else 0


def _copy_rows(target, source) -> None:
	for table in CHILD_TABLES:
		target.set(table, [])
		for row in source.get(table) or []:
			target.append(table, {k: v for k, v in row.as_dict().items() if k not in _ROW_SKIP})


def fill_from_template(doc, template: str) -> None:
	"""Copy the template's three tables into an estimate that has no rows yet."""
	if any(doc.get(table) for table in CHILD_TABLES):
		return
	_copy_rows(doc, frappe.get_cached_doc("Build Template", template))


TOTAL_FIELDS = (
	"material_cost",
	"labour_cost",
	"subcontract_cost",
	"overhead_amount",
	"total_cost",
	"quoted_price",
	"margin",
	"margin_percent",
)


@frappe.whitelist()
def get_template_rows(template: str, overhead_percent: float | None = None) -> dict:
	"""A template's rows and the totals they give, for the estimate form to show before it is saved.

	Nothing is saved. The estimate's own save checks the rows and works the totals out again.
	"""
	# the rows carry costs, so reading the template (as a supervisor may) is not enough
	frappe.has_permission("Build Estimate", "write", throw=True)
	source = frappe.get_doc("Build Template", template)
	source.check_permission("read")

	doc = frappe.new_doc("Build Estimate")
	_copy_rows(doc, source)
	if overhead_percent is None:
		overhead_percent = frappe.db.get_single_value("Coach Works Settings", "overhead_percent")
	doc.overhead_percent = flt(overhead_percent)
	compute_row_amounts(doc)
	compute_totals(doc)
	doc.apply_fieldlevel_read_permissions()
	return {
		"rows": {
			table: [
				{k: v for k, v in row.as_dict().items() if k not in _ROW_SKIP and v is not None}
				for row in doc.get(table)
			]
			for table in CHILD_TABLES
		},
		"totals": {field: doc.get(field) for field in TOTAL_FIELDS},
	}


@frappe.whitelist()
def copy_from_job(estimate: str, source_job: str) -> None:
	"""Replace the rows of a Draft estimate with those of the latest Accepted estimate of another job."""
	doc = frappe.get_doc("Build Estimate", estimate)
	doc.check_permission("write")
	if doc.status != "Draft":
		frappe.throw(_("Rows can only be copied into a Draft estimate"), title=_("Cannot copy"))

	filters = {"coach_job": source_job, "status": "Accepted", "name": ("!=", doc.name)}
	# the latest Initial estimate first; otherwise the latest Accepted one of any type
	latest = []
	for extra in ({"estimate_type": "Initial"}, {}):
		latest = frappe.get_list(
			"Build Estimate", filters={**filters, **extra}, pluck="name", order_by="creation desc", limit=1
		)
		if latest:
			break
	if not latest:
		frappe.throw(
			_("Job {0} has no accepted estimate to copy from").format(frappe.bold(source_job)),
			title=_("Nothing to copy"),
		)
	_copy_rows(doc, frappe.get_doc("Build Estimate", latest[0]))
	doc.save()
