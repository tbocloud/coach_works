frappe.ui.form.on("Build Estimate", {
	setup(frm) {
		// materials can only use operations entered in the Operations table
		frm.set_query("operation", "materials", () => ({
			filters: {
				name: ["in", (frm.doc.operations || []).map((r) => r.operation).filter(Boolean)],
			},
		}));
		frm.set_query("build_template", () => ({ filters: { disabled: 0 } }));
	},

	build_template(frm) {
		coach_works.build_estimate.fill_from_template(frm);
	},

	refresh(frm) {
		if (frm.is_new()) return;
		frm.set_intro("");
		coach_works.build_estimate.show_totals(frm);
		if (frm.doc.status === "Draft") {
			frm.page.add_menu_item(__("Copy from previous job"), () =>
				coach_works.build_estimate.copy_from_previous_job(frm)
			);
		}
		if (["Draft", "Quoted"].includes(frm.doc.status) && frappe.model.can_create("Quotation")) {
			frm.add_custom_button(__("Make Quotation"), () =>
				coach_works.build_estimate.make_quotation(frm)
			);
			frm.change_custom_button_type(__("Make Quotation"), null, "primary");
		}
	},
});

frappe.provide("coach_works.build_estimate");

Object.assign(coach_works.build_estimate, {
	// Show the template's rows as soon as it is chosen. Without this they appear only after a save.
	async fill_from_template(frm) {
		const template = frm.doc.build_template;
		if (!template || (frm.doc.status || "Draft") !== "Draft") return;
		// without the cost fields the rows would be saved with no rates: the save fills them instead
		if (!frappe.perm.has_perm("Build Estimate", 1, "write")) return;

		const name = frm.doc.name;
		const { message } = await frappe.call({
			method: "coach_works.services.estimate.get_template_rows",
			args: { template, overhead_percent: frm.doc.overhead_percent },
			freeze: true,
		});
		// another template or estimate was opened while waiting
		if (!message || frm.doc.name !== name || frm.doc.build_template !== template) return;

		const tables = Object.keys(message.rows);
		const fill = () => {
			for (const table of tables) {
				frm.clear_table(table);
				message.rows[table].forEach((row) => frm.add_child(table, row));
			}
			Object.assign(frm.doc, message.totals);
			frm.dirty();
			frm.refresh_fields();
			coach_works.build_estimate.show_totals(frm);
		};
		if (tables.some((table) => (frm.doc[table] || []).length)) {
			frappe.confirm(
				__("Replace the rows in this estimate with those of {0}?", [
					frappe.utils.escape_html(template).bold(),
				]),
				fill
			);
		} else {
			fill();
		}
	},

	async make_quotation(frm) {
		if (frm.is_dirty()) await frm.save();
		const { message } = await frappe.call({
			method: "coach_works.services.selling.make_quotation",
			args: { estimate: frm.doc.name },
			freeze: true,
		});
		if (message) frappe.set_route("Form", "Quotation", message);
	},

	show_totals(frm) {
		const d = frm.doc;
		if (!frappe.perm.has_perm("Build Estimate", 1, "read")) return;
		const fmt = (v) => format_currency(v || 0);
		const colour = d.margin < 0 ? "red" : d.margin_percent < 10 ? "orange" : "green";
		// a headline is added below the one already shown, so take the old totals away first
		frm.dashboard.clear_headline();
		frm.dashboard.set_headline_alert(
			`<div style="line-height:1.8">
				${__("Cost")}: <b>${fmt(d.total_cost)}</b> &nbsp;›&nbsp;
				${__("Quoted price")}: <b>${fmt(d.quoted_price)}</b> &nbsp;›&nbsp;
				${__("Margin")}: <span class="indicator-pill ${colour}">${fmt(d.margin)}
				(${format_number(d.margin_percent || 0, null, 1)}%)</span>
			</div>`
		);
	},

	copy_from_previous_job(frm) {
		frappe.prompt(
			{
				fieldname: "source_job",
				fieldtype: "Link",
				options: "Coach Job",
				label: __("Previous Job"),
				reqd: 1,
				get_query: () => ({ filters: { name: ["!=", frm.doc.coach_job] } }),
			},
			async ({ source_job }) => {
				if (frm.is_dirty()) await frm.save();
				await frappe.call({
					method: "coach_works.services.estimate.copy_from_job",
					args: { estimate: frm.doc.name, source_job },
				});
				frappe.show_alert({
					message: __("Copied from {0}", [source_job]),
					indicator: "green",
				});
				frm.reload_doc();
			},
			__("Copy from previous job"),
			__("Copy")
		);
	},
});
