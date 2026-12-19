frappe.query_reports["Vehicle History"] = {
	filters: [
		{
			fieldname: "customer_vehicle",
			label: __("Vehicle"),
			fieldtype: "Link",
			options: "Customer Vehicle",
			reqd: 1,
		},
	],
};
