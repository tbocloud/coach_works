import re

import frappe
from frappe import _
from frappe.model.document import Document


class CoachWorksWhatsAppSettings(Document):
	def validate(self):
		for field in ("business_number", "phone_number_id", "country_code"):
			self.set(field, re.sub(r"\D", "", self.get(field) or ""))
		self.country_code = self.country_code or "91"
		if not self.verify_token:
			self.verify_token = frappe.generate_hash(length=32)
		if not self.enabled:
			return
		for field in ("business_number", "phone_number_id", "app_secret"):
			if not self.get(field):
				frappe.throw(_("Fill {0} first.").format(_(self.meta.get_label(field))))
		if len(self.business_number) <= 10:
			frappe.throw(_("Write the WhatsApp Business Number with its country code."))
