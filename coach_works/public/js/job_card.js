// Coach Works buttons on a job's Job Card: Issue Materials, Return Materials, Change Place, Finish,
// and for a subcontracted operation Send Materials and Received from Subcontractor (subcontract.js).
frappe.provide("coach_works.job_card");

Object.assign(coach_works.job_card, {
	METHODS: "coach_works.services.production",

	add_buttons(frm) {
		const doc = frm.doc;
		if (!doc.coach_job || doc.docstatus !== 0 || !frm.has_perm("write")) return;
		const info = (doc.__onload && doc.__onload.coach_works) || {};
		const can_move = frappe.model.can_create("Stock Entry");
		const order = (doc.is_subcontracted && info.subcontract) || {};

		if (can_move && order.subcontracting_order) {
			const reload = () => frm.reload_doc();
			const details = { ...order, operation: doc.operation };
			const to_send = (order.send_rows || []).length;
			if (to_send) {
				frm.add_custom_button(__("Send Materials"), () =>
					coach_works.subcontract.send(details, reload)
				).addClass("btn-primary");
			}
			if (order.can_receive) {
				const button = frm.add_custom_button(__("Received from Subcontractor"), () =>
					coach_works.subcontract.receive(details, reload)
				);
				// the next step once everything is sent
				if (!to_send) button.addClass("btn-primary");
			}
		}

		// an operation that only works on the previous one's output has nothing to issue
		if (can_move && !doc.skip_material_transfer && (info.issue_rows || []).length) {
			frm.add_custom_button(__("Issue Materials"), () => this.issue(frm, info.issue_rows));
		}
		if (can_move && (info.wip_rows || []).length) {
			frm.add_custom_button(__("Return Materials"), () =>
				this.return_rows(frm, info.wip_rows)
			);
		}
		// a subcontracted operation stays in the store its order names
		if (!flt(doc.transferred_qty) && !order.subcontracting_order) {
			frm.add_custom_button(__("Change Place"), () => this.change_place(frm));
		}
		if ((doc.time_logs || []).length && !doc.is_subcontracted) {
			frm.add_custom_button(__("Finish"), () => this.finish(frm));
		}
	},

	rows_table(rows, label, extra_fields = []) {
		return {
			fieldtype: "Table",
			fieldname: "rows",
			label,
			cannot_add_rows: true,
			in_place_edit: true,
			data: rows.map((row) => ({ ...row })),
			fields: [
				{ fieldtype: "Data", fieldname: "item_code", hidden: 1 },
				{
					fieldtype: "Data",
					fieldname: "item_name",
					label: __("Material"),
					read_only: 1,
					in_list_view: 1,
					columns: extra_fields.length ? 4 : 6,
				},
				...extra_fields,
				{
					fieldtype: "Float",
					fieldname: "qty",
					label: __("Qty"),
					in_list_view: 1,
					columns: 2,
				},
				{
					fieldtype: "Data",
					fieldname: "uom",
					label: __("Unit"),
					read_only: 1,
					in_list_view: 1,
					columns: 2,
				},
			],
		};
	},

	picked(values) {
		return (values.rows || [])
			.filter((row) => flt(row.qty) > 0)
			.map((row) => ({ item_code: row.item_code, qty: row.qty }));
	},

	async issue(frm, rows) {
		if (frm.is_dirty()) await frm.save();
		const { message: stores } = await frappe.call({
			method: `${this.METHODS}.get_stores`,
			args: { job: frm.doc.coach_job },
		});
		const dialog = new frappe.ui.Dialog({
			title: __("Issue Materials"),
			fields: [
				{
					fieldtype: "HTML",
					options: `<p>${__("These go to {0}.", [
						frappe.utils.escape_html(frm.doc.wip_warehouse),
					])}</p>`,
				},
				{
					fieldtype: "Select",
					fieldname: "store",
					label: __("Take Materials From"),
					options: stores.stores,
					default: stores.default,
					reqd: 1,
				},
				this.rows_table(rows, __("Materials")),
			],
			primary_action_label: __("Issue"),
			primary_action: async (values) => {
				await frappe.call({
					method: `${this.METHODS}.issue_materials`,
					args: {
						job_card: frm.doc.name,
						store: values.store,
						rows: this.picked(values),
					},
					freeze: true,
				});
				dialog.hide();
				frappe.show_alert({ message: __("Materials issued"), indicator: "green" });
				frm.reload_doc();
			},
		});
		dialog.show();
	},

	return_rows(frm, rows) {
		const dialog = new frappe.ui.Dialog({
			title: __("Return Materials"),
			fields: [
				{
					fieldtype: "HTML",
					options: `<p>${__("Enter what goes back to the store.")}</p>`,
				},
				// quantities start at 0: only what is typed goes back
				this.rows_table(
					rows.map((row) => ({ ...row, in_wip: row.qty, qty: 0 })),
					__("In {0}", [frm.doc.wip_warehouse]),
					[
						{
							fieldtype: "Float",
							fieldname: "in_wip",
							label: __("There Now"),
							read_only: 1,
							in_list_view: 1,
							columns: 2,
						},
					]
				),
			],
			primary_action_label: __("Return"),
			primary_action: async (values) => {
				if (!this.picked(values).length) {
					frappe.msgprint(__("Enter how much to return."));
					return;
				}
				await frappe.call({
					method: `${this.METHODS}.return_materials`,
					args: { job_card: frm.doc.name, rows: this.picked(values) },
					freeze: true,
				});
				dialog.hide();
				frappe.show_alert({ message: __("Materials returned"), indicator: "green" });
				frm.reload_doc();
			},
		});
		dialog.show();
	},

	change_place(frm) {
		const dialog = new frappe.ui.Dialog({
			title: __("Change Place"),
			fields: [
				{
					fieldtype: "Link",
					fieldname: "workstation",
					options: "Workstation",
					label: __("Where"),
					default: frm.doc.workstation,
					reqd: 1,
					onchange: async () => {
						const workstation = dialog.get_value("workstation");
						if (!workstation) return;
						const { message } = await frappe.call({
							method: `${this.METHODS}.get_wip`,
							args: { company: frm.doc.company, workstation },
						});
						if (message) {
							dialog.set_value("wip_warehouse", message);
						}
					},
				},
				{
					fieldtype: "Link",
					fieldname: "wip_warehouse",
					options: "Warehouse",
					label: __("Work Store"),
					default: frm.doc.wip_warehouse,
					reqd: 1,
					get_query: () => ({ filters: { is_group: 0, company: frm.doc.company } }),
				},
			],
			primary_action_label: __("Change"),
			primary_action: async (values) => {
				await frappe.call({
					method: `${this.METHODS}.change_wip`,
					args: {
						job_card: frm.doc.name,
						workstation: values.workstation,
						wip_warehouse: values.wip_warehouse,
					},
					freeze: true,
				});
				dialog.hide();
				frappe.show_alert({ message: __("Place changed"), indicator: "green" });
				frm.reload_doc();
			},
		});
		dialog.show();
	},

	finish(frm) {
		frappe.confirm(
			__("Is {0} finished?", [frappe.utils.escape_html(frm.doc.operation)]),
			async () => {
				if (frm.is_dirty()) await frm.save();
				await frappe.call({
					method: `${this.METHODS}.finish_operation`,
					args: { job_card: frm.doc.name },
					freeze: true,
					freeze_message: __("Finishing..."),
				});
				frappe.show_alert({ message: __("Finished"), indicator: "green" });
				frm.reload_doc();
			}
		);
	},
});

frappe.ui.form.on("Job Card", {
	refresh(frm) {
		coach_works.job_card.add_buttons(frm);
	},
});
