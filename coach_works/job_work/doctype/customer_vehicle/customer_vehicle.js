frappe.ui.form.on("Customer Vehicle", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Update Registration"), () => {
			const d = new frappe.ui.Dialog({
				title: __("Update Registration"),
				fields: [
					{
						fieldname: "status",
						fieldtype: "Select",
						label: __("Status"),
						options: "None\nTemporary\nPermanent",
						default: frm.doc.registration_status || "None",
						reqd: 1,
					},
					{
						fieldname: "number",
						fieldtype: "Data",
						label: __("Registration No"),
						default: frm.doc.registration_no,
						mandatory_depends_on: "eval:doc.status=='Permanent'",
						depends_on: "eval:doc.status!='None'",
					},
					{
						fieldname: "date",
						fieldtype: "Date",
						label: __("Date"),
						default: frappe.datetime.get_today(),
					},
				],
				primary_action_label: __("Update"),
				primary_action(values) {
					frm.call("update_registration", values).then(() => {
						d.hide();
						frm.reload_doc();
					});
				},
			});
			d.show();
		}).addClass("btn-primary");
	},
});
