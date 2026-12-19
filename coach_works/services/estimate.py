"""Shared checks and arithmetic for Build Template and Build Estimate."""

import frappe
from frappe import _
from frappe.utils import flt


def validate_lines(doc) -> None:
	"""Validate the operation, material and quote line tables of a Build Template or Build Estimate."""
	operations = {row.operation for row in doc.get("operations") or []}

	for row in doc.get("materials") or []:
		if row.operation not in operations:
			frappe.throw(
				_("Row {0}: operation {1} is not in the Operations table").format(
					row.idx, frappe.bold(row.operation)
				),
				title=_("Material for unknown operation"),
			)

	body_work = [row for row in doc.get("quote_lines") or [] if row.is_body_work]
	if len(body_work) != 1:
		frappe.throw(
			_("Mark exactly one quotation line as Body Work. Found {0}.").format(len(body_work)),
			title=_("Body Work line"),
		)

	if doc.doctype == "Build Estimate":
		for row in doc.get("operations") or []:
			if row.execution == "Subcontract" and not row.supplier:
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
