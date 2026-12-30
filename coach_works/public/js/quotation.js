frappe.ui.form.on("Quotation", {
	refresh(frm) {
		const d = frm.doc;
		if (d.docstatus !== 1 || !d.coach_job || ["Ordered", "Lost"].includes(d.status)) return;

		if (frappe.model.can_create("Sales Order")) {
			frm.add_custom_button(__("Accept"), () => {
				frappe.confirm(
					__("The customer accepted this quotation. Make the order now?"),
					async () => {
						const { message } = await frappe.call({
							method: "coach_works.services.selling.accept_quotation",
							args: { quotation: d.name },
							freeze: true,
							freeze_message: __("Making the order..."),
						});
						if (!message) return;
						frappe.show_alert({
							message: __("Accepted. Order: {0}", [
								frappe.utils.get_form_link("Sales Order", message, true),
							]),
							indicator: "green",
						});
						// back to the job for its next step; drop the copy opened before its stage changed
						const job = frappe.get_doc("Coach Job", d.coach_job);
						if (job && !job.__unsaved) {
							frappe.model.remove_from_locals("Coach Job", d.coach_job);
						}
						frappe.set_route("Form", "Coach Job", d.coach_job);
					}
				);
			});
			frm.change_custom_button_type(__("Accept"), null, "primary");
		}

		if (frappe.model.can_write("Build Estimate")) {
			frm.add_custom_button(__("Reject"), () => {
				frappe.prompt(
					{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 },
					async ({ reason }) => {
						await frappe.call({
							method: "coach_works.services.selling.reject_quotation",
							args: { quotation: d.name, reason },
							freeze: true,
						});
						frm.reload_doc();
					},
					__("Reject quotation"),
					__("Reject")
				);
			});
		}
	},
});
