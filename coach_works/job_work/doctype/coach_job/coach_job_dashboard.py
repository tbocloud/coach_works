from frappe import _


def get_data():
	return {
		"fieldname": "coach_job",
		"transactions": [
			{"label": _("Selling"), "items": ["Build Estimate", "Quotation", "Sales Order"]},
			{"label": _("Work"), "items": ["Work Order", "Job Card", "Stock Entry", "Quality Inspection"]},
			{"label": _("Buying"), "items": ["Purchase Order", "Subcontracting Order"]},
			{
				"label": _("Delivery and Billing"),
				"items": ["Delivery Note", "Sales Invoice", "Payment Entry"],
			},
		],
	}
