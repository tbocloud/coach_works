frappe.provide("coach_works.coach_job");

Object.assign(coach_works.coach_job, {
	METHODS: "coach_works.job_work.doctype.coach_job.coach_job",
	STAGE_METHODS: "coach_works.services.stage",
	PRODUCTION_METHODS: "coach_works.services.production",
	QUALITY_METHODS: "coach_works.services.quality",
	DELIVERY_METHODS: "coach_works.services.delivery",
	WARRANTY_METHODS: "coach_works.services.warranty",
	WARRANTY: "Warranty Service",
	MANAGER_ROLES: ["Coach Manager", "System Manager"],
	// extra work found during the build can be estimated in these stages
	ADDITIONAL_WORK_STAGES: ["Ordered", "In Work", "Quality Check", "Ready"],

	/*
	 * The one primary button for each stage. Later tasks register their entry here:
	 *   Enquiry / Estimating -> Make Estimate (Task 5)
	 *   Quoted               -> Open Quotation (the customer's answer is recorded there)
	 *   Ordered              -> Start Work
	 *   In Work              -> Issue Materials
	 *   Quality Check        -> Quality Check
	 *   Ready                -> Deliver
	 *   Delivered            -> Make Invoice (only when the job has no invoice yet)
	 * Each entry is { label, show(frm) (optional), action(frm) }.
	 */
	primary_action_for_stage: {
		Enquiry: {
			label: "Make Estimate",
			show: () => frappe.model.can_create("Build Estimate"),
			action: (frm) => coach_works.coach_job.make_estimate(frm),
		},
		Estimating: {
			label: "Make Estimate",
			show: () => frappe.model.can_create("Build Estimate"),
			action: (frm) => coach_works.coach_job.make_estimate(frm),
			warranty: {
				label: "Start Work",
				show: () => frappe.model.can_create("Work Order"),
				action: (frm) => coach_works.coach_job.start_work(frm),
			},
		},
		Quoted: {
			label: "Open Quotation",
			show: () => frappe.model.can_read("Quotation"),
			action: (frm) => coach_works.coach_job.open_quotation(frm),
		},
		Ordered: {
			label: "Start Work",
			show: () => frappe.model.can_create("Work Order"),
			action: (frm) => coach_works.coach_job.start_work(frm),
		},
		"In Work": {
			label: "Issue Materials",
			show: () => frappe.model.can_create("Stock Entry"),
			action: (frm) => coach_works.coach_job.issue_materials(frm),
		},
		"Quality Check": {
			label: "Quality Check",
			show: () => frappe.model.can_create("Quality Inspection"),
			action: (frm) => coach_works.coach_job.quality_check(frm),
		},
		Ready: {
			label: "Deliver",
			show: () => frappe.model.can_create("Delivery Note"),
			action: (frm) => coach_works.coach_job.deliver(frm),
			warranty: {
				label: "Deliver",
				show: (frm) =>
					frappe.model.can_create("Stock Entry") && !!(frm.perm[0] || {}).write,
				action: (frm) => coach_works.coach_job.close_warranty_job(frm),
			},
		},
		Delivered: {
			label: "Make Invoice",
			show: (frm) =>
				frappe.model.can_create("Sales Invoice") && !(frm.doc.__onload || {}).has_invoice,
			action: (frm) => coach_works.coach_job.make_invoice(frm),
			// warranty work is free: no bill
			warranty: null,
		},
	},

	_stages: null,

	async get_stages() {
		if (!this._stages) {
			this._stages = await frappe.db.get_list("Work Stage", {
				fields: ["name", "sequence", "job_status"],
				order_by: "sequence asc",
				limit: 0,
			});
		}
		return this._stages;
	},

	show_stage_track(frm, stages) {
		const current = stages.find((s) => s.name === frm.doc.stage);
		const flow = stages.filter((s) => s.job_status !== "Cancelled");
		const esc = frappe.utils.escape_html;
		let html;
		if (current && current.job_status === "Cancelled") {
			html = `<span class="indicator-pill red">${esc(__(current.name))}</span>`;
		} else {
			html = flow
				.map((s) => {
					const done = current && s.sequence < current.sequence;
					const now = current && s.name === current.name;
					const style = now
						? "font-weight:600;color:var(--text-color)"
						: done
						? "color:var(--text-muted)"
						: "color:var(--text-light)";
					const mark = done ? "✓ " : now ? "● " : "";
					return `<span style="${style}">${mark}${esc(__(s.name))}</span>`;
				})
				.join(`<span class="text-muted" style="margin:0 8px">›</span>`);
		}

		const late = this.days_late(frm);
		if (late > 0) {
			html += `<div class="text-danger" style="margin-top:6px">${__(
				"Promised delivery was {0} ({1} days ago).",
				[frappe.datetime.str_to_user(frm.doc.promised_date), late]
			)}</div>`;
		}
		frm.dashboard.set_headline_alert(`<div style="line-height:1.8">${html}</div>`);
	},

	days_late(frm) {
		if (!frm.doc.promised_date || frm.doc.status !== "Open") return 0;
		return frappe.datetime.get_day_diff(frappe.datetime.get_today(), frm.doc.promised_date);
	},

	add_primary_button(frm) {
		let entry = this.primary_action_for_stage[frm.doc.stage];
		if (entry && frm.doc.job_type === this.WARRANTY && "warranty" in entry) {
			entry = entry.warranty;
		}
		if (!entry || (entry.show && !entry.show(frm))) return;
		frm.add_custom_button(__(entry.label), () => entry.action(frm)).addClass("btn-primary");
	},

	async open_quotation(frm) {
		// the latest quotation still waiting for the customer's answer
		const [quotation] = await frappe.db.get_list("Quotation", {
			filters: {
				coach_job: frm.doc.name,
				docstatus: ["<", 2],
				status: ["not in", ["Lost", "Ordered", "Expired"]],
			},
			fields: ["name"],
			order_by: "creation desc",
			limit: 1,
		});
		if (quotation) {
			frappe.set_route("Form", "Quotation", quotation.name);
		} else {
			frappe.route_options = { coach_job: frm.doc.name };
			frappe.set_route("List", "Quotation");
		}
	},

	async make_estimate(frm, estimate_type = "Initial") {
		if (frm.is_dirty()) await frm.save();
		const { message } = await frappe.call({
			method: `${this.METHODS}.make_estimate`,
			args: { job: frm.doc.name, estimate_type },
			freeze: true,
		});
		frappe.set_route("Form", "Build Estimate", message);
	},

	// opens the job's checklist: the draft already started, or a new one
	async quality_check(frm) {
		if (frm.is_dirty()) await frm.save();
		const { message } = await frappe.call({
			method: `${this.QUALITY_METHODS}.start_qc`,
			args: { job: frm.doc.name },
			freeze: true,
		});
		frappe.set_route("Form", "Quality Inspection", message);
	},

	deliver(frm) {
		frappe.confirm(
			__("Hand over the vehicle to the customer now? The job will be marked as delivered."),
			async () => {
				if (frm.is_dirty()) await frm.save();
				await frappe.call({
					method: `${this.DELIVERY_METHODS}.deliver`,
					args: { job: frm.doc.name },
					freeze: true,
					freeze_message: __("Delivering..."),
				});
				frappe.show_alert({ message: __("Delivered"), indicator: "green" });
				frm.reload_doc();
			}
		);
	},

	// warranty work is free: the finished work is written off to the original job, with no bill
	close_warranty_job(frm) {
		frappe.confirm(
			__(
				"Hand over the vehicle to the customer now? This is warranty work, so there is no bill. The job will be marked as delivered."
			),
			async () => {
				if (frm.is_dirty()) await frm.save();
				await frappe.call({
					method: `${this.WARRANTY_METHODS}.close_warranty_job`,
					args: { job: frm.doc.name },
					freeze: true,
					freeze_message: __("Delivering..."),
				});
				frappe.show_alert({ message: __("Delivered"), indicator: "green" });
				frm.reload_doc();
			}
		);
	},

	// opens a draft bill with the advances taken off, for the office to check and submit
	make_invoice(frm) {
		frappe.confirm(
			__(
				"Make the bill for this job? It opens as a draft so you can check it before submitting."
			),
			async () => {
				if (frm.is_dirty()) await frm.save();
				const { message } = await frappe.call({
					method: `${this.DELIVERY_METHODS}.make_invoice`,
					args: { job: frm.doc.name },
					freeze: true,
				});
				frappe.set_route("Form", "Sales Invoice", message);
			}
		);
	},

	// `estimate`: an accepted Additional estimate; without it, the job's own work starts
	async start_work(frm, estimate = null) {
		if (frm.is_dirty()) await frm.save();
		const [plan, stores] = await Promise.all([
			frappe.call({
				method: `${this.PRODUCTION_METHODS}.get_start_plan`,
				args: { job: frm.doc.name, estimate },
				freeze: true,
			}),
			frappe.call({
				method: `${this.PRODUCTION_METHODS}.get_stores`,
				args: { job: frm.doc.name },
			}),
		]).then((replies) => replies.map((r) => r.message));

		const dialog = new frappe.ui.Dialog({
			title: estimate ? __("Start Additional Work") : __("Start Work"),
			size: "extra-large",
			fields: [
				{
					fieldtype: "HTML",
					fieldname: "help",
					options: coach_works.coach_job.start_help(plan),
				},
				{
					fieldtype: "Table",
					fieldname: "plan",
					label: __("Jobs"),
					cannot_add_rows: true,
					cannot_delete_rows: true,
					in_place_edit: true,
					data: plan.map((row) => ({ ...row, plan_idx: row.idx })),
					fields: [
						{
							fieldtype: "Data",
							fieldname: "operation",
							label: __("Job"),
							read_only: 1,
							in_list_view: 1,
							columns: 2,
						},
						{
							fieldtype: "Link",
							fieldname: "workstation",
							options: "Workstation",
							label: __("Where"),
							reqd: 1,
							in_list_view: 1,
							columns: 2,
							onchange() {
								coach_works.coach_job.fill_wip(dialog, this.doc, frm.doc.company);
							},
						},
						{
							fieldtype: "Link",
							fieldname: "wip_warehouse",
							options: "Warehouse",
							label: __("Work Store"),
							reqd: 1,
							in_list_view: 1,
							columns: 2,
							get_query: () => ({
								filters: { is_group: 0, company: frm.doc.company },
							}),
						},
						{
							fieldtype: "Select",
							fieldname: "execution",
							options: "In-house\nSubcontract",
							label: __("Done By"),
							in_list_view: 1,
							columns: 2,
						},
						{
							fieldtype: "Link",
							fieldname: "supplier",
							options: "Supplier",
							label: __("Subcontractor"),
							in_list_view: 1,
							columns: 2,
						},
						{ fieldtype: "Int", fieldname: "plan_idx", hidden: 1 },
					],
				},
				{
					fieldtype: "Select",
					fieldname: "store",
					label: __("Take Materials From"),
					options: stores.stores,
					default: stores.default,
					reqd: 1,
				},
			],
			primary_action_label: __("Start"),
			primary_action: async (values) => {
				const rows = (values.plan || []).map((row) => ({
					idx: row.plan_idx,
					workstation: row.workstation,
					wip_warehouse: row.wip_warehouse,
					execution: row.execution,
					supplier: row.supplier,
				}));
				await frappe.call({
					method: `${this.PRODUCTION_METHODS}.start_work`,
					args: { job: frm.doc.name, plan: rows, store: values.store, estimate },
					freeze: true,
					freeze_message: __("Starting work..."),
				});
				dialog.hide();
				frappe.show_alert({ message: __("Work started"), indicator: "green" });
				frm.reload_doc();
			},
		});
		dialog.show();
	},

	async issue_materials(frm) {
		const [plan, stores] = await Promise.all([
			frappe.call({
				method: `${this.PRODUCTION_METHODS}.get_issue_plan`,
				args: { job: frm.doc.name },
				freeze: true,
			}),
			frappe.call({
				method: `${this.PRODUCTION_METHODS}.get_stores`,
				args: { job: frm.doc.name },
			}),
		]).then((replies) => replies.map((r) => r.message));

		if (!plan.length) {
			frappe.msgprint({
				title: __("Issue Materials"),
				message: __("All materials are issued."),
				indicator: "green",
			});
			return;
		}

		const label = (card) => __("{0} (to {1})", [card.operation, card.wip_warehouse]);
		const by_label = Object.fromEntries(plan.map((card) => [label(card), card]));
		const rows_of = (card) => card.rows.map((row) => ({ ...row }));

		const dialog = new frappe.ui.Dialog({
			title: __("Issue Materials"),
			fields: [
				{
					fieldtype: "Select",
					fieldname: "job",
					label: __("Job"),
					options: Object.keys(by_label),
					default: label(plan[0]),
					reqd: 1,
					onchange() {
						const card = by_label[dialog.get_value("job")];
						if (!card) return;
						dialog.fields_dict.rows.df.data = rows_of(card);
						dialog.fields_dict.rows.grid.refresh();
					},
				},
				{
					fieldtype: "Select",
					fieldname: "store",
					label: __("Take Materials From"),
					options: stores.stores,
					default: stores.default,
					reqd: 1,
				},
				{
					fieldtype: "Table",
					fieldname: "rows",
					label: __("Materials"),
					cannot_add_rows: true,
					in_place_edit: true,
					data: rows_of(plan[0]),
					fields: [
						{ fieldtype: "Data", fieldname: "item_code", hidden: 1 },
						{
							fieldtype: "Data",
							fieldname: "item_name",
							label: __("Material"),
							read_only: 1,
							in_list_view: 1,
							columns: 6,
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
			primary_action_label: __("Issue"),
			primary_action: async (values) => {
				const card = by_label[values.job];
				const rows = (values.rows || [])
					.filter((row) => flt(row.qty) > 0)
					.map((row) => ({ item_code: row.item_code, qty: row.qty }));
				await frappe.call({
					method: `${this.PRODUCTION_METHODS}.issue_materials`,
					args: { job_card: card.job_card, store: values.store, rows },
					freeze: true,
				});
				dialog.hide();
				frappe.show_alert({
					message: __("Materials issued for {0}", [card.operation]),
					indicator: "green",
				});
				frm.reload_doc();
			},
		});
		dialog.show();
	},

	start_help(plan) {
		const warning = plan.length && plan[0].warning;
		let html = `<p>${__("Check where each job will be done, then press Start.")}</p>`;
		if (warning) {
			html += `<p class="text-warning">${frappe.utils.escape_html(warning)}</p>`;
		}
		return html;
	},

	// the work store of the place, for the job's company; blank when it has none (the user picks one)
	async fill_wip(dialog, row, company) {
		if (!row || !row.workstation) return;
		const { message } = await frappe.call({
			method: `${this.PRODUCTION_METHODS}.get_wip`,
			args: { company, workstation: row.workstation },
		});
		row.wip_warehouse = message || "";
		dialog.fields_dict.plan.grid.refresh();
	},

	add_job_buttons(frm) {
		if (frm.doc.delivered_on && frm.doc.status !== "Cancelled") {
			frm.add_custom_button(
				__("Warranty Job"),
				() => this.new_follow_up_job(frm, "Warranty Service"),
				__("Job")
			);
			frm.add_custom_button(
				__("Paid Rework Job"),
				() => this.new_follow_up_job(frm, "Paid Rework"),
				__("Job")
			);
		}
		if (frm.doc.customer_vehicle) {
			frm.add_custom_button(
				__("Open Vehicle"),
				() => frappe.set_route("Form", "Customer Vehicle", frm.doc.customer_vehicle),
				__("Job")
			);
		}
	},

	async add_additional_work_buttons(frm, is_current) {
		// additional work is quoted and billed; a warranty job is free and has neither
		if (frm.doc.status !== "Open" || frm.doc.job_type === this.WARRANTY) return;
		if (
			this.ADDITIONAL_WORK_STAGES.includes(frm.doc.stage) &&
			frappe.model.can_create("Build Estimate")
		) {
			frm.add_custom_button(__("Additional Work"), () =>
				this.make_estimate(frm, "Additional")
			);
		}
		if (!frappe.model.can_create("Work Order")) return;
		const { message: estimates } = await frappe.call({
			method: `${this.PRODUCTION_METHODS}.additional_to_start`,
			args: { job: frm.doc.name },
		});
		if (!is_current() || !estimates || !estimates.length) return;
		for (const estimate of estimates) {
			const label =
				estimates.length > 1
					? __("Start Additional Work ({0})", [estimate])
					: __("Start Additional Work");
			frm.add_custom_button(label, () => this.start_work(frm, estimate));
		}
	},

	new_follow_up_job(frm, job_type) {
		frappe.new_doc("Coach Job", {
			job_type,
			customer: frm.doc.customer,
			customer_vehicle: frm.doc.customer_vehicle,
			what_is_built: frm.doc.what_is_built,
			original_job: frm.doc.name,
			supervisor: frm.doc.supervisor,
		});
	},

	add_change_stage_menu(frm, stages) {
		if (!frappe.user.has_role(this.MANAGER_ROLES)) return;
		frm.page.add_menu_item(__("Change Stage"), () => {
			frappe.prompt(
				{
					fieldname: "stage",
					fieldtype: "Select",
					label: __("New Stage"),
					options: stages.map((s) => s.name).filter((name) => name !== frm.doc.stage),
					reqd: 1,
				},
				async ({ stage }) => {
					if (frm.is_dirty()) await frm.save();
					await frappe.call({
						method: `${this.STAGE_METHODS}.change_stage`,
						args: { job: frm.doc.name, stage },
					});
					frappe.show_alert({
						message: __("Moved to {0}", [__(stage)]),
						indicator: "green",
					});
					frm.reload_doc();
				},
				__("Change Stage"),
				__("Change")
			);
		});
	},
});

frappe.ui.form.on("Coach Job", {
	setup(frm) {
		frm.set_query("customer_vehicle", () =>
			frm.doc.customer ? { filters: { customer: frm.doc.customer } } : {}
		);
		frm.set_query("original_job", () => {
			const filters = { name: ["!=", frm.doc.name] };
			if (frm.doc.customer) filters.customer = frm.doc.customer;
			return { filters };
		});
		frm.set_query("build_template", () => ({ filters: { disabled: 0 } }));
	},

	async refresh(frm) {
		if (frm.is_new()) {
			frm.set_intro(__("Pick the customer and the vehicle, then save."), "blue");
			return;
		}
		frm.set_intro("");
		// a second refresh while the stages load must not add the buttons twice
		const token = (frm._cw_refresh = (frm._cw_refresh || 0) + 1);
		const stages = await coach_works.coach_job.get_stages();
		if (token !== frm._cw_refresh) return;
		coach_works.coach_job.show_stage_track(frm, stages);
		coach_works.coach_job.add_primary_button(frm);
		coach_works.coach_job.add_job_buttons(frm);
		coach_works.coach_job.add_change_stage_menu(frm, stages);
		coach_works.coach_job.add_additional_work_buttons(frm, () => token === frm._cw_refresh);
		// subcontracted operations: Send Materials and Received from Subcontractor (subcontract.js)
		if (coach_works.subcontract) {
			coach_works.subcontract.add_job_buttons(frm, () => token === frm._cw_refresh);
		}
	},

	async customer_vehicle(frm) {
		if (!frm.doc.customer_vehicle || frm.doc.customer) return;
		const { message } = await frappe.db.get_value(
			"Customer Vehicle",
			frm.doc.customer_vehicle,
			"customer"
		);
		if (message && message.customer) frm.set_value("customer", message.customer);
	},

	async customer(frm) {
		if (!frm.doc.customer_vehicle) return;
		const { message } = await frappe.db.get_value(
			"Customer Vehicle",
			frm.doc.customer_vehicle,
			"customer"
		);
		if (message && message.customer && message.customer !== frm.doc.customer) {
			frm.set_value("customer_vehicle", "");
		}
	},
});
