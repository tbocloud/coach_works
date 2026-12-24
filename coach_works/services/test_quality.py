import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.services.quality import start_qc
from coach_works.setup import qc_templates
from coach_works.tests.factory import (
	finish_job,
	make_employee,
	make_operation,
	make_ordered_job,
	make_workstation,
	mark_all_ok,
	setup_coach_settings,
)

ELECTRICAL_POINT = "Tail Lamp Connections Secure"  # section D, checked by Electrical


class TestQcTemplates(ERPNextTestSuite):
	def test_templates_seeded(self):
		make_operation("Electrical", make_workstation("_Test Coach WS-A", "Work In Progress - _TC"))
		qc_templates.sync()
		qc_templates.sync()  # a second run adds nothing

		all_parameters = [p for _group, parameters in qc_templates.SECTIONS.values() for p in parameters]
		self.assertEqual(len(all_parameters), len(set(all_parameters)))
		self.assertEqual(sorted(qc_templates.SECTIONS), list("ABCDEFGHIJ"))

		expected_counts = {
			qc_templates.VEHICLE_TEMPLATE: 54,
			qc_templates.FOOD_CART_TEMPLATE: 61,
			qc_templates.FOOD_TRUCK_TEMPLATE: 62,
		}
		for template, letters in qc_templates.TEMPLATES.items():
			rows = frappe.get_all(
				"Item Quality Inspection Parameter",
				filters={"parenttype": "Quality Inspection Template", "parent": template},
				pluck="specification",
				order_by="idx asc",
			)
			expected = [p for letter in letters for p in qc_templates.SECTIONS[letter][1]]
			self.assertEqual(rows, expected)
			self.assertEqual(len(rows), expected_counts[template])

		self.assertIn("I. Food Cart - Additional Checks", self.groups_of(qc_templates.FOOD_CART_TEMPLATE))
		self.assertNotIn("J. Food Truck - Additional Checks", self.groups_of(qc_templates.FOOD_CART_TEMPLATE))
		self.assertIn("J. Food Truck - Additional Checks", self.groups_of(qc_templates.FOOD_TRUCK_TEMPLATE))

		self.assertEqual(
			frappe.db.get_value("Quality Inspection Parameter", ELECTRICAL_POINT, "parameter_group"),
			"D. Electrical Systems",
		)
		self.assertEqual(
			frappe.db.get_value("Quality Inspection Parameter Group", "D. Electrical Systems", "operation"),
			"Electrical",
		)

	def groups_of(self, template):
		return set(
			frappe.get_all(
				"Item Quality Inspection Parameter",
				filters={"parenttype": "Quality Inspection Template", "parent": template},
				pluck="parameter_group",
			)
		)


class TestQualityInspection(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		self.supervisor = make_employee("Coach QC Supervisor")
		self.welder = make_employee("Coach QC Welder")
		self.electrician = make_employee("Coach QC Electrician")
		self.job, _estimate, _so = make_ordered_job(supervisor=self.supervisor)
		# the operations exist now, so the groups get them
		qc_templates.sync()

	def to_quality_check(self):
		self.work_order = finish_job(
			self.job.name, workers={"Fabrication": self.welder, "Electrical": self.electrician}
		)
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "stage"), "Quality Check")

	def new_inspection(self):
		return frappe.get_doc("Quality Inspection", start_qc(self.job.name))

	def reading(self, qi, parameter):
		return next(row for row in qi.readings if row.specification == parameter)

	def test_start_qc_only_in_quality_check(self):
		with self.assertRaises(frappe.ValidationError):
			start_qc(self.job.name)

	def test_checklist_starts_blank_and_a_blank_point_stops_submit(self):
		self.to_quality_check()
		name = start_qc(self.job.name)
		qi = frappe.get_doc("Quality Inspection", name)
		self.assertEqual({row.status or "" for row in qi.readings}, {""})
		for result in ("PASS", "FAIL"):
			qi = frappe.get_doc("Quality Inspection", name)
			qi.overall_result = result
			with self.assertRaises(frappe.ValidationError) as caught:
				qi.submit()
			self.assertIn("Mark every point OK or NOT OK first.", str(caught.exception))
			self.assertIn("(+51)", str(caught.exception))

		# marked in part and saved: the marks stay, the rest is still blank
		qi = frappe.get_doc("Quality Inspection", name)
		self.reading(qi, ELECTRICAL_POINT).status = "Accepted"
		qi.save()
		qi = frappe.get_doc("Quality Inspection", start_qc(self.job.name))
		self.assertEqual([row.specification for row in qi.readings if row.status], [ELECTRICAL_POINT])

		mark_all_ok(qi)
		self.reading(qi, ELECTRICAL_POINT).status = ""
		qi.overall_result = "PASS"
		with self.assertRaises(frappe.ValidationError) as caught:
			qi.submit()
		self.assertIn(f"Not marked: {ELECTRICAL_POINT}.", str(caught.exception))
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "stage"), "Quality Check")

	def test_pass_with_not_ok_is_refused(self):
		self.to_quality_check()
		qi = self.new_inspection()
		self.reading(qi, ELECTRICAL_POINT).status = "Rejected"
		qi.overall_result = "PASS"
		with self.assertRaises(frappe.ValidationError) as caught:
			qi.save()
		self.assertIn(
			f"Point {ELECTRICAL_POINT} is NOT OK, so the result cannot be PASS.", str(caught.exception)
		)

		qi.reload()
		self.reading(qi, ELECTRICAL_POINT).status = "Rejected"
		qi.overall_result = "REWORK REQUIRED"
		qi.save()
		self.assertEqual(qi.status, "Rejected")

	def test_not_ok_tags_workers(self):
		self.to_quality_check()
		qi = mark_all_ok(self.new_inspection())
		self.reading(qi, ELECTRICAL_POINT).status = "Rejected"
		qi.overall_result = "FAIL"
		qi.save()
		qi.reload()

		row = self.reading(qi, ELECTRICAL_POINT)
		self.assertEqual(row.status, "Rejected")  # the inspector's mark is kept
		self.assertEqual(row.responsible_operation, "Electrical")
		self.assertIn("Coach QC Electrician", row.responsible_employees)
		self.assertIn("Coach QC Supervisor", row.responsible_employees)
		self.assertNotIn("Coach QC Welder", row.responsible_employees)
		for other in qi.readings:
			if other.specification != ELECTRICAL_POINT:
				self.assertFalse(other.responsible_employees)

		qi.submit()
		self.assertEqual(qi.status, "Rejected")
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "stage"), "Quality Check")
		comments = frappe.get_all(
			"Comment",
			filters={
				"reference_doctype": "Coach Job",
				"reference_name": self.job.name,
				"comment_type": "Comment",
			},
			pluck="content",
		)
		self.assertTrue(
			any(ELECTRICAL_POINT in text and "Coach QC Electrician" in text for text in comments), comments
		)

	def test_pass_moves_job_to_ready(self):
		self.to_quality_check()
		name = start_qc(self.job.name)
		self.assertEqual(start_qc(self.job.name), name)  # the open draft is reused

		qi = frappe.get_doc("Quality Inspection", name)
		fg = f"BW-{self.job.name}"
		paint_card = frappe.db.get_value(
			"Job Card", {"work_order": self.work_order, "operation": "Paint"}, "name"
		)
		self.assertEqual(qi.inspection_type, "In Process")
		self.assertEqual((qi.reference_type, qi.reference_name), ("Job Card", paint_card))
		self.assertEqual(qi.item_code, fg)
		self.assertEqual(qi.quality_inspection_template, qc_templates.VEHICLE_TEMPLATE)
		self.assertEqual(qi.coach_job, self.job.name)
		self.assertEqual(len(qi.readings), 54)

		mark_all_ok(qi)
		qi.overall_result = "PASS"
		qi.submit()
		self.assertEqual(qi.status, "Accepted")
		self.assertEqual(frappe.db.get_value("Coach Job", self.job.name, "stage"), "Ready")
