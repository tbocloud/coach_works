frappe.ui.form.on("Coach Works WhatsApp Settings", {
	refresh(frm) {
		const url = frappe.urllib.get_full_url(
			"/api/method/coach_works.worker_app.whatsapp.webhook"
		);
		const steps = [
			__("Save this page once. The Verify Token is made."),
			__("In Meta, open your app, then WhatsApp, then Configuration."),
			__("Paste this Callback URL and the Verify Token, then press Verify and save."),
			__("Under Webhook fields, subscribe to messages."),
		];
		frm.get_field("webhook_help").$wrapper.html(
			`<p><b>${__("Callback URL")}</b><br><code>${frappe.utils.escape_html(url)}</code></p>
			<ol>${steps.map((step) => `<li>${step}</li>`).join("")}</ol>`
		);
	},
});
