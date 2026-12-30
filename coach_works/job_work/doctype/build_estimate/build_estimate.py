import frappe
from frappe.model.document import Document

from coach_works.services.estimate import (
	compute_row_amounts,
	compute_totals,
	fill_from_template,
	validate_lines,
)


class BuildEstimate(Document):
	def before_insert(self):
		self.status = "Draft"
		if self.overhead_percent in (None, ""):
			self.overhead_percent = frappe.db.get_single_value("Coach Works Settings", "overhead_percent")
		if self.build_template:
			fill_from_template(self, self.build_template)

	def before_validate(self):
		# a job started from a Lead has no template, so it is often chosen on the saved estimate
		if (
			not self.is_new()
			and self.status == "Draft"
			and self.build_template
			and self.has_value_changed("build_template")
		):
			fill_from_template(self, self.build_template)

	def validate(self):
		validate_lines(self)
		compute_row_amounts(self)
		compute_totals(self)
