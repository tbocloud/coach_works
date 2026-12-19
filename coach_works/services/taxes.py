"""Default sales taxes for documents made in code (ported from v1's `fill_and_total`)."""


def fill_and_total(target) -> None:
	"""What ERPNext's own mappers do: default sales taxes, item details, then totals.

	`set_missing_values` only applies a tax template a Tax Rule picks, and the form skips its
	default for a mapped document, so the company's default template is applied here, as
	ERPNext's Opportunity -> Quotation mapper does.
	"""
	from erpnext.controllers.accounts_controller import _get_default_taxes_and_charges

	if not target.get("taxes_and_charges") and not target.get("taxes"):
		taxes = _get_default_taxes_and_charges("Sales Taxes and Charges Template", company=target.company)
		if taxes and taxes.get("taxes"):
			target.update(taxes)
	target.run_method("set_missing_values")
	target.run_method("calculate_taxes_and_totals")
