frappe.ui.form.on("Build Template", {
	setup(frm) {
		// materials can only use operations entered in the Operations table
		frm.set_query("operation", "materials", () => ({
			filters: {
				name: ["in", (frm.doc.operations || []).map((r) => r.operation).filter(Boolean)],
			},
		}));
	},
});
