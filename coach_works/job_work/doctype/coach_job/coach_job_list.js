frappe.listview_settings["Coach Job"] = {
	add_fields: ["stage", "status", "promised_date"],
	get_indicator(doc) {
		if (doc.status === "Cancelled") return [__("Cancelled"), "red", "status,=,Cancelled"];
		if (doc.status === "Closed") return [__(doc.stage || "Closed"), "gray", "status,=,Closed"];
		const late =
			doc.promised_date &&
			frappe.datetime.get_day_diff(frappe.datetime.get_today(), doc.promised_date) > 0;
		return [__(doc.stage || "Open"), late ? "orange" : "blue", `stage,=,${doc.stage}`];
	},
};
