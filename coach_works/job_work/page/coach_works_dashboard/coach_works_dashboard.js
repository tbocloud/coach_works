// Coach Works dashboard: where the work is, what needs a look, and this month so far.
// Plain Frappe styling, no filters to learn; every number opens the list behind it.

const CWD_LIST_LIMIT = 6;

frappe.pages["coach-works-dashboard"].on_page_load = function (wrapper) {
	frappe.coach_works_dashboard = new CoachWorksDashboard(wrapper);
};

frappe.pages["coach-works-dashboard"].on_page_show = function () {
	frappe.coach_works_dashboard && frappe.coach_works_dashboard.refresh();
};

class CoachWorksDashboard {
	constructor(wrapper) {
		this.page = frappe.ui.make_app_page({
			parent: wrapper,
			title: __("Dashboard"),
			single_column: true,
		});
		this.page.set_primary_action(__("New Job"), () => frappe.new_doc("Coach Job"), "add");
		this.page.set_secondary_action(__("Refresh"), () => this.refresh(), "refresh");
		this.company_field = this.page.add_field({
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
			change: () => this.refresh(),
		});
		this.$cockpit = $(`<div class="cwd-cockpit"></div>`).appendTo(this.page.main);
		this.$body = $(`<div class="cwd"></div>`).appendTo(this.page.main);
		this.add_styles();
		this.show_cockpit();
		this.$body.on("click", "[data-route]", (e) => {
			e.preventDefault();
			const route = $(e.currentTarget).data("route");
			frappe.route_options = $(e.currentTarget).data("filters") || null;
			frappe.set_route(...route);
		});
	}

	// The Coach Works cockpit (a Custom HTML Block, see coach_works/dashboards) on top.
	// It refreshes itself; if it is missing or fails, the page below still works.
	show_cockpit() {
		const name = "Coach Works Cockpit";
		frappe.db
			.exists("Custom HTML Block", name)
			.then((found) => found && frappe.model.with_doc("Custom HTML Block", name))
			.then((block) => {
				if (!block) return;
				frappe.create_shadow_element(
					this.$cockpit[0],
					block.html,
					block.style,
					block.script
				);
			})
			.catch(() => this.$cockpit.remove());
	}

	refresh() {
		frappe
			.call({
				method: "coach_works.api.get_dashboard_data",
				args: { company: this.company_field.get_value() || null },
			})
			.then(({ message }) => {
				if (message) this.render(message);
			});
	}

	render(d) {
		const today = frappe.datetime.get_today();
		const open_jobs = d.stages.reduce((sum, s) => sum + s.count, 0);
		const ready = (d.stages.find((s) => s.stage === d.ready_stage) || {}).count || 0;
		const to_collect = d.to_collect.reduce((sum, r) => sum + r.outstanding, 0);

		this.$body.html(`
			<div class="cwd-tiles">
				${this.tile(__("Jobs in progress"), open_jobs, __("Open jobs"), ["List", "Coach Job"], {
					status: "Open",
				})}
				${this.tile(__("Ready for delivery"), ready, __("Call the customer"), ["List", "Coach Job"], {
					status: "Open",
					stage: d.ready_stage,
				})}
				${this.tile(
					__("Late jobs"),
					d.late.length,
					d.late.length ? __("Past promised date") : __("All on time"),
					["List", "Coach Job"],
					{ status: "Open", promised_date: ["<", today] },
					d.late.length ? "text-danger" : ""
				)}
				${
					frappe.model.can_read("Sales Invoice")
						? this.tile(
								__("To collect"),
								this.money(to_collect),
								__("Unpaid job invoices"),
								["List", "Sales Invoice"],
								{
									docstatus: 1,
									outstanding_amount: [">", 0],
									coach_job: ["is", "set"],
								}
						  )
						: ""
				}
			</div>

			<div class="cwd-split">
				<div class="cwd-card">
					<div class="cwd-title">${__("Where the work is")}</div>
					<div class="cwd-stage-wrap">
						${this.donut(d.stages, open_jobs)}
						<div class="cwd-legend">${d.stages.map((s) => this.stage_row(s)).join("")}</div>
					</div>
				</div>
				<div class="cwd-card">
					<div class="cwd-title">${__("Needs a look")}</div>
					${this.needs_look(d)}
				</div>
			</div>

			<div class="cwd-card">
				<div class="cwd-title">${__("This month so far")}
					<span class="cwd-note">${__("from {0}", [
						frappe.datetime.str_to_user(d.this_month.from_date),
					])}</span>
				</div>
				<div class="cwd-strip">
					${this.stat(__("New jobs"), d.this_month.new_jobs)}
					${this.stat(__("Delivered"), d.this_month.delivered)}
					${
						d.this_month.invoiced === null
							? ""
							: this.stat(__("Invoiced"), this.money(d.this_month.invoiced))
					}
					${
						d.this_month.received === null
							? ""
							: this.stat(__("Money received"), this.money(d.this_month.received))
					}
					${
						d.margin_this_month === null || d.margin_this_month === undefined
							? ""
							: this.stat(
									__("Profit on delivered jobs"),
									this.money(d.margin_this_month),
									d.margin_this_month < 0 ? "text-danger" : ""
							  )
					}
				</div>
			</div>

			<div class="cwd-card">
				<div class="cwd-title">${__("By vehicle type")}</div>
				${this.vehicle_table(d.by_vehicle_type || [])}
			</div>
		`);
	}

	money(value) {
		return format_currency(value || 0);
	}

	color(value) {
		// a stage colour is shown only if it is a plain hex colour
		return /^#[0-9a-f]{3,8}$/i.test(value || "") ? value : "var(--gray-500)";
	}

	link_attrs(route, filters) {
		const esc = frappe.utils.escape_html;
		return `data-route='${esc(JSON.stringify(route))}' data-filters='${esc(
			JSON.stringify(filters || null)
		)}'`;
	}

	tile(label, value, note, route, filters, value_class = "") {
		return `
			<a class="cwd-tile cwd-card" href="#" ${this.link_attrs(route, filters)}>
				<div class="cwd-label">${label}</div>
				<div class="cwd-value ${value_class}">${value}</div>
				<div class="cwd-note">${note}</div>
			</a>`;
	}

	donut(stages, total) {
		let cursor = 0;
		const stops = stages
			.filter((s) => s.count)
			.map((s) => {
				const start = cursor;
				cursor += (s.count / total) * 100;
				return `${this.color(s.color)} ${start}% ${cursor}%`;
			})
			.join(", ");
		return `
			<div class="cwd-donut" style="background: conic-gradient(${stops || "var(--bg-color) 0% 100%"})">
				<div class="cwd-donut-inner">
					<b>${total}</b>
					<span>${__("open jobs")}</span>
				</div>
			</div>`;
	}

	stage_row(s) {
		const esc = frappe.utils.escape_html;
		return `
			<a class="cwd-legend-row" href="#" ${this.link_attrs(["List", "Coach Job"], {
				status: "Open",
				stage: s.stage,
			})}>
				<span><span class="cwd-dot" style="background:${this.color(s.color)}"></span>${esc(
			__(s.stage)
		)}</span>
				<b>${s.count}</b>
			</a>`;
	}

	needs_look(d) {
		const esc = frappe.utils.escape_html;
		const job_link = (name) =>
			`<a href="#" ${this.link_attrs(["Form", "Coach Job", name])}>${esc(name)}</a>`;
		const sections = [
			{
				label: __("Late jobs"),
				rows: d.late,
				empty: __("No late jobs."),
				all: [
					["List", "Coach Job"],
					{ status: "Open", promised_date: ["<", frappe.datetime.get_today()] },
				],
				render: (j) => `
					<div>${job_link(j.name)} <span class="text-muted">${esc(j.customer || "")}${
					j.vehicle ? " · " + esc(j.vehicle) : ""
				}</span></div>
					<span class="text-danger">${__("{0} days late", [j.days_late])}</span>`,
			},
		];
		// a supervisor cannot read Sales Orders: what the customers owe is not theirs to chase
		if (frappe.model.can_read("Sales Order")) {
			sections.push({
				label: __("Waiting for advance"),
				rows: d.advance_pending,
				empty: __("All advances received."),
				all: [
					["List", "Sales Order"],
					d.advance_pending.length
						? { name: ["in", d.advance_pending.map((r) => r.sales_order)] }
						: { docstatus: 1, coach_job: ["is", "set"] },
				],
				render: (r) => `
					<div>${job_link(r.coach_job)} <span class="text-muted">${esc(r.customer || "")}</span></div>
					${r.short_by === undefined ? "" : `<span>${__("{0} short", [this.money(r.short_by)])}</span>`}`,
			});
		}
		if (frappe.model.can_read("Sales Invoice")) {
			sections.push({
				label: __("Money to collect"),
				rows: d.to_collect,
				empty: __("Everything is paid."),
				all: [
					["List", "Sales Invoice"],
					{ docstatus: 1, outstanding_amount: [">", 0], coach_job: ["is", "set"] },
				],
				render: (r) => `
					<div><a href="#" ${this.link_attrs(["Form", "Sales Invoice", r.name])}>${esc(r.name)}</a>
						<span class="text-muted">${esc(r.customer || "")}</span></div>
					<span class="${r.days_overdue ? "text-danger" : ""}">${this.money(r.outstanding)}</span>`,
			});
		}
		return sections
			.map(
				(s) => `
				<div class="cwd-look">
					<a class="cwd-look-head" href="#" ${this.link_attrs(...s.all)}>
						<span>${s.label}</span><b class="${s.rows.length ? "text-danger" : ""}">${s.rows.length}</b>
					</a>
					${
						s.rows.length
							? s.rows
									.slice(0, CWD_LIST_LIMIT)
									.map((r) => `<div class="cwd-look-row">${s.render(r)}</div>`)
									.join("") +
							  (s.rows.length > CWD_LIST_LIMIT
									? `<div class="cwd-note">${__("and {0} more", [
											s.rows.length - CWD_LIST_LIMIT,
									  ])}</div>`
									: "")
							: `<div class="cwd-note">${s.empty}</div>`
					}
				</div>`
			)
			.join("");
	}

	stat(label, value, value_class = "") {
		return `<div class="cwd-strip-item"><div class="cwd-label">${label}</div><div class="cwd-stat ${value_class}">${value}</div></div>`;
	}

	vehicle_table(rows) {
		if (!rows.length) return `<div class="cwd-note">${__("No vehicles yet.")}</div>`;
		const esc = frappe.utils.escape_html;
		return `
			<table class="table table-sm cwd-table">
				<thead><tr>
					<th>${__("Vehicle type")}</th>
					<th class="text-right">${__("In progress")}</th>
					<th class="text-right">${__("Delivered")}</th>
				</tr></thead>
				<tbody>${rows
					.map(
						(r) => `<tr>
						<td>${
							r.vehicle_type
								? esc(__(r.vehicle_type))
								: `<span class="text-muted">${__("Not set")}</span>`
						}</td>
						<td class="text-right">${r.open}</td>
						<td class="text-right">${r.delivered}</td>
					</tr>`
					)
					.join("")}</tbody>
			</table>`;
	}

	add_styles() {
		if (document.getElementById("cwd-styles")) return;
		$(`<style id="cwd-styles">
			.cwd { padding: var(--padding-md) 0 var(--padding-xl); }
			.cwd-card { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: var(--border-radius-md);
				padding: var(--padding-md) var(--padding-lg); margin-bottom: var(--margin-md); }
			.cwd-title { font-weight: 600; font-size: var(--text-md); margin-bottom: var(--margin-sm); }
			.cwd-tiles { display: grid; grid-template-columns: repeat(4, 1fr); gap: var(--margin-md); }
			.cwd-tile { display: block; color: inherit; text-decoration: none !important; }
			.cwd-tile:hover, .cwd-legend-row:hover, .cwd-look-head:hover { border-color: var(--gray-500); }
			.cwd-label { color: var(--text-muted); font-size: var(--text-sm); }
			.cwd-value { font-size: var(--text-2xl); font-weight: 600; line-height: 1.3; font-variant-numeric: tabular-nums; }
			.cwd-note { color: var(--text-muted); font-size: var(--text-sm); font-weight: 400; }
			.cwd-split { display: grid; grid-template-columns: 1.4fr 1fr; gap: var(--margin-md); }
			.cwd-stage-wrap { display: grid; grid-template-columns: 170px 1fr; gap: var(--margin-lg); align-items: center; }
			.cwd-donut { width: 150px; height: 150px; border-radius: 50%; display: flex; align-items: center;
				justify-content: center; position: relative; }
			.cwd-donut::after { content: ""; position: absolute; inset: 22px; background: var(--card-bg); border-radius: 50%; }
			.cwd-donut-inner { position: relative; z-index: 1; text-align: center; }
			.cwd-donut-inner b { font-size: var(--text-2xl); display: block; line-height: 1.1; }
			.cwd-donut-inner span { font-size: var(--text-sm); color: var(--text-muted); }
			.cwd-legend { display: grid; grid-template-columns: 1fr 1fr; gap: var(--margin-xs) var(--margin-md); }
			.cwd-legend-row, .cwd-look-head { display: flex; justify-content: space-between; align-items: center; color: inherit;
				text-decoration: none !important; border: 1px solid var(--border-color); border-radius: var(--border-radius);
				padding: var(--padding-xs) var(--padding-sm); }
			.cwd-dot { width: 10px; height: 10px; border-radius: 50%; display: inline-block; margin-right: var(--margin-sm); }
			.cwd-look { margin-bottom: var(--margin-md); }
			.cwd-look-head { margin-bottom: var(--margin-xs); }
			.cwd-look-row { display: flex; justify-content: space-between; gap: var(--margin-sm); padding: 2px var(--padding-sm); }
			.cwd-strip { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: var(--margin-md); }
			.cwd-strip-item { border: 1px solid var(--border-color); border-radius: var(--border-radius); padding: var(--padding-sm) var(--padding-md); }
			.cwd-stat { font-size: var(--text-xl); font-weight: 600; font-variant-numeric: tabular-nums; }
			.cwd-table { margin: 0; }
			.cwd-table th { color: var(--text-muted); font-weight: 500; border-top: 0 !important; }
			@media (max-width: 991px) {
				.cwd-tiles { grid-template-columns: 1fr 1fr; }
				.cwd-split, .cwd-stage-wrap { grid-template-columns: 1fr; }
			}
		</style>`).appendTo(document.head);
	}
}
