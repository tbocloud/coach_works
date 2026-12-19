"""Custom fields Coach Works adds to standard ERPNext DocTypes.

`apply` runs on every migrate and is safe to repeat. The `coach_job` links are added together
with the Coach Job DocType (Task 6), since a Link to a missing DocType cannot be saved.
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
		{
			"fieldname": "coach_supervisor",
			"label": "Supervisor",
			"fieldtype": "Link",
			"options": "Employee",
			"read_only": 1,
			"no_copy": 1,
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
			"fieldname": "supervisor_may_log",
			"label": "Supervisor May Log Work For Others",
			"fieldtype": "Check",
			"insert_after": "app_pin",
		},
		{
			"fieldname": "hourly_cost",
			"label": "Hourly Cost",
			"fieldtype": "Currency",
			"permlevel": 1,
			"insert_after": "supervisor_may_log",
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


def apply():
	create_custom_fields(CUSTOM_FIELDS, update=True)
