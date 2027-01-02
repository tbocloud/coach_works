from coach_works.setup.roles import ROLES

app_name = "coach_works"
app_title = "Coach Works"
app_publisher = "TBO Cloud"
app_description = "Job management for coach builders: enquiry, quotation, build, delivery and billing"
app_email = "sammish.thundiyil@gmail.com"
app_license = "mit"

required_apps = ["erpnext"]

add_to_apps_screen = [
	{
		"name": "coach_works",
		"logo": "/assets/coach_works/logo.svg",
		"title": "Coach Works",
		"route": "/desk/coach-works-dashboard",
	}
]

doctype_js = {
	"Lead": "public/js/lead.js",
	"Quotation": "public/js/quotation.js",
	"Job Card": ["public/js/subcontract.js", "public/js/job_card.js"],
	"Coach Job": "public/js/subcontract.js",
}

# returns count against issues on a job's cards and Work Order (see overrides/manufacturing.py)
extend_doctype_class = {
	"Job Card": ["coach_works.overrides.manufacturing.CoachJobCard"],
	"Work Order": ["coach_works.overrides.manufacturing.CoachWorkOrder"],
}

# Cockpit dashboards on top of the ERPNext, GST and HR workspaces (see coach_works/dashboards/cockpit.py)
app_include_css = ["coach_works_cockpit.bundle.css", "coach_works_assistant.bundle.css"]
app_include_js = ["coach_works_assistant.bundle.js"]
extend_bootinfo = [
	"coach_works.dashboards.cockpit.extend_bootinfo",
	"coach_works.assistant.flow_switch.extend_bootinfo",
]
# runs after Frappe's own hooks, so it can remove the Flow launcher they add (see assistant/flow_switch.py)
after_request = ["coach_works.assistant.flow_switch.after_request"]
override_whitelisted_methods = {
	"frappe.desk.desktop.get_desktop_page": "coach_works.dashboards.cockpit.get_desktop_page",
}

before_uninstall = "coach_works.assistant.flow_switch.restore_all"
after_install = "coach_works.install.after_install"
after_migrate = "coach_works.install.after_migrate"

fixtures = [{"dt": "Role", "filters": [["role", "in", ROLES]]}]

# Handlers live in coach_works/events.py.
doc_events = {
	"Sales Order": {
		"on_submit": "coach_works.events.sales_order_on_submit",
		"on_cancel": "coach_works.events.sales_order_on_cancel",
	},
	"Sales Invoice": {
		"before_validate": "coach_works.events.sales_invoice_before_validate",
		"validate": "coach_works.events.sales_invoice_validate",
		"on_submit": "coach_works.events.sales_invoice_on_submit",
		"on_cancel": "coach_works.events.sales_invoice_on_cancel",
	},
	"Delivery Note": {
		"before_validate": "coach_works.events.delivery_note_before_validate",
		"validate": "coach_works.events.delivery_note_validate",
		"on_submit": "coach_works.events.delivery_note_on_submit",
		"before_cancel": "coach_works.events.delivery_note_before_cancel",
		"on_cancel": "coach_works.events.delivery_note_on_cancel",
	},
	"Employee": {
		"validate": [
			"coach_works.worker_app.auth.keep_phone_digits",
			"coach_works.worker_app.auth.reset_lock_on_new_pin",
		],
	},
	"Job Card": {
		"before_insert": "coach_works.events.job_card_before_insert",
		"validate": "coach_works.events.job_card_validate",
		"on_submit": "coach_works.events.job_card_on_submit",
		"onload": "coach_works.events.job_card_onload",
	},
	"Stock Entry": {
		"before_validate": "coach_works.events.stock_entry_before_validate",
		"on_submit": "coach_works.events.stock_entry_on_submit",
		"before_cancel": "coach_works.events.stock_entry_before_cancel",
		"on_cancel": "coach_works.events.stock_entry_on_cancel",
	},
	"Subcontracting Receipt": {
		"on_submit": "coach_works.events.subcontracting_receipt_on_submit",
	},
	"Payment Entry": {
		"on_submit": "coach_works.events.payment_entry_on_submit",
		"on_cancel": "coach_works.events.payment_entry_on_cancel",
	},
	"Workstation": {
		"before_insert": "coach_works.events.workstation_before_insert",
	},
	"Quality Inspection": {
		"before_validate": "coach_works.events.quality_inspection_before_validate",
		"validate": "coach_works.events.quality_inspection_validate",
		"on_submit": "coach_works.events.quality_inspection_on_submit",
	},
}

before_request = ["coach_works.worker_app.auth.keep_workers_out_of_desk"]

scheduler_events = {
	"daily": [
		"coach_works.assistant.api.delete_old_conversations",
		"coach_works.worker_app.queue.delete_old_actions",
	]
}

permission_query_conditions = {"Job Card": "coach_works.services.access.job_card_query"}

has_permission = {"Job Card": "coach_works.services.access.job_card_has_permission"}
