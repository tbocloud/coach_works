"""Standard ERPNext fields Coach Works does not use, hidden so the forms stay short.

Only features the workshop does not run: marketing tracking, sales commission, loyalty and
coupons, POS, barcode scanning, pricing rules and shipping, inter-company, recurring documents
and timesheet billing. Nothing here is mandatory, read by the app, printed, or needed for GST.

Hiding is a Property Setter, so it applies to every user and the stored values are kept. To show
a field again, take it out of the list and delete its "<DocType>-<field>-hidden" Property Setter.
"""

import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter

UTM = ["utm_source", "utm_medium", "utm_campaign", "utm_content"]
COMMISSION = [
	"sales_partner",
	"amount_eligible_for_commission",
	"commission_rate",
	"total_commission",
	"sales_team",
]
PRICING_AND_SHIPPING = [
	"ignore_pricing_rule",
	"pricing_rules",
	"shipping_rule",
	"incoterm",
	"named_place",
	"packed_items",
	"total_net_weight",
]
BARCODE = ["scan_barcode", "last_scanned_warehouse"]
INTER_COMPANY = ["is_internal_customer", "represents_company"]

HIDDEN_FIELDS = {
	"Lead": UTM,
	"Customer": [
		"loyalty_program",
		"loyalty_program_tier",
		"default_sales_partner",
		"default_commission_rate",
		"sales_team",
		"customer_pos_id",
		"is_internal_customer",
		"represents_company",
		"companies",
		"restrict_to_companies",
		"allowed_companies",
	],
	"Quotation": [
		*UTM,
		"referral_sales_partner",
		"coupon_code",
		"auto_repeat",
		*PRICING_AND_SHIPPING,
		*BARCODE,
	],
	"Sales Order": [
		*UTM,
		*COMMISSION,
		"coupon_code",
		"auto_repeat",
		"from_date",
		"to_date",
		"inter_company_order_reference",
		*PRICING_AND_SHIPPING,
		*BARCODE,
		*INTER_COMPANY,
	],
	"Delivery Note": [
		*UTM,
		*COMMISSION,
		"auto_repeat",
		"inter_company_reference",
		*PRICING_AND_SHIPPING,
		*BARCODE,
		*INTER_COMPANY,
	],
	"Sales Invoice": [
		*UTM,
		*COMMISSION,
		"coupon_code",
		"auto_repeat",
		"subscription",
		"from_date",
		"to_date",
		"inter_company_invoice_reference",
		"is_pos",
		"pos_profile",
		"redeem_loyalty_points",
		"loyalty_program",
		"timesheets",
		"total_billing_hours",
		"total_billing_amount",
		*PRICING_AND_SHIPPING,
		*BARCODE,
		*INTER_COMPANY,
	],
	"Stock Entry": BARCODE,
	"Item": ["barcodes"],
}


def apply():
	"""Hide each listed field once; a field a later ERPNext drops or makes mandatory is skipped."""
	for doctype, fieldnames in HIDDEN_FIELDS.items():
		meta = frappe.get_meta(doctype)
		changed = False
		for fieldname in fieldnames:
			field = meta.get_field(fieldname)
			if not field or field.reqd or field.hidden:
				continue
			make_property_setter(doctype, fieldname, "hidden", 1, "Check", validate_fields_for_doctype=False)
			changed = True
		if changed:
			frappe.clear_cache(doctype=doctype)
