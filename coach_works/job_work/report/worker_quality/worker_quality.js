frappe.query_reports["Worker Quality"] = {
	filters: [
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
		},
		{
			fieldname: "employee",
			label: __("Worker"),
			fieldtype: "Link",
			options: "Employee",
		},
		{
			fieldname: "supervisor",
			label: __("Supervisor"),
			fieldtype: "Link",
			options: "Employee",
		},
	],
};
