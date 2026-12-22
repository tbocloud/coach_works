frappe.ui.form.on("Coach Works AI Settings", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Test connection"), () => {
			// the test reads the saved settings, not the form
			if (frm.is_dirty()) {
				frappe.msgprint(__("Save the settings first."));
				return;
			}
			const names = (frm.doc.providers || [])
				.map((row) => row.provider_name)
				.filter(Boolean);
			if (!names.length) {
				frappe.msgprint(__("Add a provider first."));
				return;
			}
			const run = (name) => {
				frappe.call({
					method: "coach_works.assistant.providers.test",
					args: { provider_name: name },
					freeze: true,
					freeze_message: __("Testing..."),
					callback: (r) => {
						const result = r.message || {};
						if (result.ok) {
							frappe.show_alert({
								message: __("{0}: working", [name]),
								indicator: "green",
							});
						} else {
							frappe.msgprint({
								title: __("{0}: not working", [name]),
								message: result.message,
								indicator: "red",
							});
						}
					},
				});
			};
			if (names.length === 1) return run(names[0]);
			frappe.prompt(
				{
					fieldname: "provider_name",
					fieldtype: "Select",
					label: __("Provider"),
					options: names,
					default: frm.doc.primary_provider || names[0],
					reqd: 1,
				},
				(values) => run(values.provider_name),
				__("Test connection")
			);
		});
	},
});
