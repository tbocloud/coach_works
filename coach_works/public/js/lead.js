frappe.ui.form.on("Lead", {
	refresh(frm) {
		if (frm.is_new() || !frappe.model.can_create("Coach Job")) return;
		frm.add_custom_button(__("Start Job"), async () => {
			if (frm.is_dirty()) await frm.save();
			const { message } = await frappe.call({
				method: "coach_works.job_work.doctype.coach_job.coach_job.make_job_from_lead",
				args: { lead: frm.doc.name },
				freeze: true,
				freeze_message: __("Starting the job..."),
			});
			if (message) frappe.set_route("Form", "Coach Job", message);
		}).addClass("btn-primary");
	},
});
