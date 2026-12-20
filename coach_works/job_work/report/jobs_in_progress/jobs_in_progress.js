frappe.query_reports["Jobs In Progress"] = {
	filters: [
		{
			fieldname: "stage",
			label: __("Stage"),
			fieldtype: "Select",
			options: ["", "Ordered", "In Work", "Quality Check", "Ready"],
		},
		{
			fieldname: "supervisor",
			label: __("Supervisor"),
			fieldtype: "Link",
			options: "Employee",
		},
		{
			fieldname: "priority",
			label: __("Priority"),
			fieldtype: "Select",
			options: ["", "Urgent", "High", "Normal", "Low"],
		},
	],
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (column.fieldname === "days_late" && data && data.days_late > 0) {
			value = `<span style="color: var(--red-500)">${value}</span>`;
		}
		return value;
	},
};
