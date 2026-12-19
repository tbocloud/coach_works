from frappe.model.document import Document

from coach_works.services.estimate import compute_row_amounts, validate_lines


class BuildTemplate(Document):
	def validate(self):
		validate_lines(self)
		compute_row_amounts(self)
