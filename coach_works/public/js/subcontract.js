// Send Materials and Received from Subcontractor, for a subcontracted operation.
// Used on the Job Card and on the Coach Job (hooks.doctype_js).
frappe.provide("coach_works.subcontract");

Object.assign(coach_works.subcontract, {
	METHODS: "coach_works.services.subcontract",

	can_move() {
		return frappe.model.can_create("Stock Entry");
	},

	// order: {operation, subcontracting_order, supplier_name, send_rows}
	send(order, on_done) {
		const dialog = new frappe.ui.Dialog({
			title: __("Send Materials"),
			fields: [
				{
					fieldtype: "HTML",
					options: `<p>${__(
						"These go to {0} for {1}. Untick what the subcontractor buys.",
						[
							frappe.utils.escape_html(order.supplier_name || ""),
							frappe.utils.escape_html(order.operation || ""),
						]
					)}</p>`,
				},
				{
					fieldtype: "Table",
					fieldname: "rows",
					label: __("Materials"),
					cannot_add_rows: true,
					in_place_edit: true,
					data: order.send_rows.map((row) => ({ ...row, send: 1 })),
					fields: [
						{ fieldtype: "Data", fieldname: "item_code", hidden: 1 },
						{
							fieldtype: "Check",
							fieldname: "send",
							label: __("Send"),
							in_list_view: 1,
							columns: 1,
						},
						{
							fieldtype: "Data",
							fieldname: "item_name",
							label: __("Material"),
							read_only: 1,
							in_list_view: 1,
							columns: 5,
						},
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
				},
			],
			primary_action_label: __("Send"),
			primary_action: async (values) => {
				const rows = (values.rows || []).map((row) => ({
					item_code: row.item_code,
					qty: row.send ? flt(row.qty) : 0,
				}));
				const { message } = await frappe.call({
					method: `${this.METHODS}.send_materials`,
					args: { subcontracting_order: order.subcontracting_order, rows },
					freeze: true,
				});
				dialog.hide();
				frappe.show_alert({
					message: message ? __("Materials sent") : __("Nothing was sent"),
					indicator: message ? "green" : "orange",
				});
				on_done && on_done();
			},
		});
		dialog.show();
	},

	receive(order, on_done) {
		const esc = frappe.utils.escape_html;
		let text = __("Has {0} come back from {1}?", [
			esc(order.operation || ""),
			esc(order.supplier_name || ""),
		]);
		const bought = order.not_sent || [];
		if (bought.length) {
			text +=
				"<br><br>" +
				__("These were not sent, so the subcontractor bought them:") +
				"<br>" +
				bought
					.map((row) => `${esc(row.item_name)}: ${flt(row.qty)} ${esc(row.uom || "")}`)
					.join("<br>");
		}
		frappe.confirm(
			text,
			async () => {
				await frappe.call({
					method: `${this.METHODS}.receive`,
					args: { subcontracting_order: order.subcontracting_order },
					freeze: true,
					freeze_message: __("Receiving..."),
				});
				frappe.show_alert({ message: __("Received"), indicator: "green" });
				on_done && on_done();
			}
		);
	},

	// Coach Job: pick the operation when more than one is with a subcontractor
	pick(orders, title, action) {
		if (orders.length === 1) {
			action(orders[0]);
			return;
		}
		const label = (order) => __("{0} ({1})", [order.operation, order.supplier_name]);
		const by_label = Object.fromEntries(orders.map((order) => [label(order), order]));
		frappe.prompt(
			{
				fieldtype: "Select",
				fieldname: "job",
				label: __("Job"),
				options: Object.keys(by_label),
				default: label(orders[0]),
				reqd: 1,
			},
			({ job }) => action(by_label[job]),
			title,
			__("Next")
		);
	},

	// is_current(): false when the form refreshed again while the plan loaded
	async add_job_buttons(frm, is_current = () => true) {
		if (frm.doc.stage !== "In Work" || !this.can_move()) return;
		const { message: plan } = await frappe.call({
			method: `${this.METHODS}.get_subcontract_plan`,
			args: { job: frm.doc.name },
		});
		if (!is_current()) return;
		const reload = () => frm.reload_doc();
		const to_send = (plan || []).filter((order) => order.send_rows.length);
		const to_receive = (plan || []).filter((order) => order.can_receive);
		if (to_send.length) {
			frm.add_custom_button(__("Send Materials"), () =>
				this.pick(to_send, __("Send Materials"), (order) => this.send(order, reload))
			);
		}
		if (to_receive.length) {
			frm.add_custom_button(__("Received from Subcontractor"), () =>
				this.pick(to_receive, __("Received from Subcontractor"), (order) =>
					this.receive(order, reload)
				)
			);
		}
	},
});
