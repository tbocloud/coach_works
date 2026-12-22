from frappe.model.document import Document

from coach_works.assistant import flow_switch, providers


class CoachWorksAISettings(Document):
	def on_change(self):
		providers.clear_circuits()

	def on_update(self):
		enabled = bool(self.enabled)
		if self.has_value_changed("enabled") or flow_switch.is_off() != enabled:
			flow_switch.apply(enabled)
