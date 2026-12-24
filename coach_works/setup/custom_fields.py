"""Custom fields Coach Works adds to standard ERPNext DocTypes.

`apply` runs on every migrate and is safe to repeat. Every document of a job carries a read-only
`coach_job` link, which the Coach Job Connections tab counts.
"""

from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

PRICE_DISPLAY = {
	"fieldname": "price_display",
	"label": "Price Shown As",
	"fieldtype": "Select",
	"options": "Priced\nTo Be Supplied\nAt Actual",
	"default": "Priced",
	"insert_after": "item_name",
}

CUSTOM_FIELDS = {
	"Quotation Item": [PRICE_DISPLAY],
	"Sales Order Item": [PRICE_DISPLAY],
	"Sales Invoice Item": [PRICE_DISPLAY],
	"Lead": [
		{
			"fieldname": "vehicle_type",
			"label": "Vehicle Type",
			"fieldtype": "Link",
			"options": "Vehicle Type",
			"insert_after": "company_name",
		},
		{
			"fieldname": "chassis_model",
			"label": "Chassis Model",
			"fieldtype": "Data",
			"insert_after": "vehicle_type",
		},
	],
	"Operation": [
		{
			"fieldname": "work_done_options",
			"label": "Work Done Options",
			"fieldtype": "Small Text",
			"description": "One choice per line. Workers pick from these when they log work.",
			"insert_after": "description",
		}
	],
	"Job Card Time Log": [
		{"fieldname": "work_done", "label": "Work Done", "fieldtype": "Data", "insert_after": "operation"},
		{"fieldname": "remarks", "label": "Remarks", "fieldtype": "Small Text", "insert_after": "work_done"},
		{"fieldname": "photo", "label": "Photo", "fieldtype": "Attach Image", "insert_after": "remarks"},
		{
			"fieldname": "logged_by",
			"label": "Logged By",
			"fieldtype": "Link",
			"options": "User",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "photo",
		},
	],
	"Job Card": [
		# the coach_job link is put first in this list (see COACH_JOB_LINKS): coach_supervisor fetches from it
		{
			"fieldname": "coach_supervisor",
			"label": "Supervisor",
			"fieldtype": "Link",
			"options": "Employee",
			"read_only": 1,
			"no_copy": 1,
			"fetch_from": "coach_job.supervisor",
			"insert_after": "employee",
		}
	],
	"Employee": [
		{
			# its own tab, after the last stored field of the Exit tab, so no standard field falls inside it
			"fieldname": "coach_works_tab",
			"label": "Coach Works",
			"fieldtype": "Tab Break",
			"insert_after": "old_parent",
		},
		{
			"fieldname": "is_coach_worker",
			"label": "Is a Coach Works Worker",
			"fieldtype": "Check",
			"insert_after": "coach_works_tab",
		},
		{
			"fieldname": "app_pin",
			"label": "App PIN",
			"fieldtype": "Password",
			"insert_after": "is_coach_worker",
		},
		{
			"fieldname": "app_pin_locked",
			"label": "App PIN Locked",
			"fieldtype": "Check",
			"read_only": 1,
			"insert_after": "app_pin",
		},
		{
			"fieldname": "supervisor_may_log",
			"label": "Supervisor May Log Work For Others",
			"fieldtype": "Check",
			"insert_after": "app_pin_locked",
		},
		{
			"fieldname": "coach_workstation",
			"label": "Workplace",
			"fieldtype": "Link",
			"options": "Workstation",
			"insert_after": "supervisor_may_log",
		},
		{
			"fieldname": "hourly_cost",
			"label": "Hourly Cost",
			"fieldtype": "Currency",
			"permlevel": 1,
			"insert_after": "coach_workstation",
		},
	],
	"Quality Inspection": [
		{
			"fieldname": "overall_result",
			"label": "Overall Result",
			"fieldtype": "Select",
			"options": "\nPASS\nFAIL\nREWORK REQUIRED",
			"insert_after": "status",
		},
		{
			"fieldname": "qc_approved_by",
			"label": "QC Approved By",
			"fieldtype": "Link",
			"options": "Employee",
			"insert_after": "overall_result",
		},
		{
			"fieldname": "customer_accepted_by",
			"label": "Customer Accepted By",
			"fieldtype": "Data",
			"insert_after": "qc_approved_by",
		},
		{
			"fieldname": "customer_acceptance_date",
			"label": "Customer Acceptance Date",
			"fieldtype": "Date",
			"insert_after": "customer_accepted_by",
		},
	],
	"Quality Inspection Reading": [
		{
			"fieldname": "responsible_operation",
			"label": "Responsible Operation",
			"fieldtype": "Link",
			"options": "Operation",
			"insert_after": "specification",
		},
		{
			"fieldname": "responsible_employees",
			"label": "Responsible Employees",
			"fieldtype": "Small Text",
			"read_only": 1,
			"insert_after": "responsible_operation",
		},
		{
			"fieldname": "photo",
			"label": "Photo",
			"fieldtype": "Attach Image",
			"insert_after": "responsible_employees",
		},
	],
	"Quality Inspection Parameter Group": [
		{
			"fieldname": "operation",
			"label": "Operation",
			"fieldtype": "Link",
			"options": "Operation",
			"insert_after": "group_name",
		}
	],
}

# DocType -> field the `coach_job` link goes after (all present in ERPNext 16)
COACH_JOB_LINKS = {
	"Quotation": "order_type",
	"Sales Order": "order_type",
	"Delivery Note": "customer_name",
	"Sales Invoice": "customer_name",
	"Payment Entry": "party_name",
	"Work Order": "sales_order",
	"Job Card": "work_order",
	"Stock Entry": "purpose",
	"Purchase Order": "supplier_name",
	"Subcontracting Order": "supplier_name",
	"Subcontracting Receipt": "supplier_name",
	"Quality Inspection": "reference_name",
	"Project": "project_name",
}


def coach_job_link(doctype: str, insert_after: str) -> dict:
	return {
		"fieldname": "coach_job",
		"label": "Coach Job",
		"fieldtype": "Link",
		"options": "Coach Job",
		"read_only": 1,
		# a revised Quotation keeps its job; every other document is linked by the code that makes it
		"no_copy": 0 if doctype == "Quotation" else 1,
		"search_index": 1,
		"insert_after": insert_after,
	}


for _doctype, _insert_after in COACH_JOB_LINKS.items():
	CUSTOM_FIELDS.setdefault(_doctype, []).insert(0, coach_job_link(_doctype, _insert_after))

# accept and reject read the estimate a quotation was made from
CUSTOM_FIELDS["Quotation"].append(
	{
		"fieldname": "build_estimate",
		"label": "Build Estimate",
		"fieldtype": "Link",
		"options": "Build Estimate",
		"read_only": 1,
		"no_copy": 0,
		"insert_after": "coach_job",
	}
)


def apply():
	create_custom_fields(CUSTOM_FIELDS, update=True)
