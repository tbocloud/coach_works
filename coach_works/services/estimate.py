"""Shared checks and arithmetic for Build Template and Build Estimate."""

import frappe
from frappe import _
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

	if doc.doctype == "Build Estimate" and _missing_suppliers(doc):
		frappe.msgprint(
			_("Some subcontracted operations have no supplier yet. It is needed before work starts."),
			alert=True,
			indicator="orange",
		)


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
		row.labour_cost = flt(row.planned_hours) * flt(row.labour_rate)
	for row in doc.get("materials") or []:
		row.amount = flt(row.qty) * flt(row.rate)
