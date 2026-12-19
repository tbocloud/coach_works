import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import today

STATUSES = ("None", "Temporary", "Permanent")


class CustomerVehicle(Document):
	def validate(self):
		self.chassis_no = (self.chassis_no or "").strip() or None
		self.validate_unique_chassis()
		self.set_title()

	def validate_unique_chassis(self):
		if not self.chassis_no:
			return
		other = frappe.db.get_value(
			"Customer Vehicle", {"chassis_no": self.chassis_no, "name": ("!=", self.name)}
		)
		if other:
			frappe.throw(
				_("Chassis No {0} is already used by vehicle {1}").format(self.chassis_no, other)
			)

	def set_title(self):
		self.title = self.registration_no or self.chassis_no or self.name

	@frappe.whitelist()
	def update_registration(self, status: str, number: str | None = None, date: str | None = None) -> None:
		self.check_permission("write")
		if status not in STATUSES:
			frappe.throw(_("Registration status must be one of: {0}").format(", ".join(STATUSES)))
		number = (number or "").strip()
		if status == "Permanent" and not number:
			frappe.throw(_("Enter the registration number for a Permanent registration"))
		if status == "None":
			number = ""
		self.append(
			"registration_log",
			{
				"status": status,
				"registration_no": number,
				"date": date or today(),
				"changed_by": frappe.session.user,
			},
		)
		self.registration_status = status
		self.registration_no = number
		self.save()
