import frappe

from erpnext.tests.utils import ERPNextTestSuite

from coach_works.services.estimate import require_body_work_line, require_subcontract_suppliers
from coach_works.tests.factory import make_operation, make_stock_item, make_workstation


def make_template(materials=None, quote_lines=None, **kwargs):
	ws = make_workstation("_Test Coach WS", "Work In Progress - _TC", 100)
	op = make_operation("_Test Coach Op", ws)
	item = make_stock_item("_Test Coach Plate", 50)
	doc = frappe.get_doc(
		{
			"doctype": "Build Template",
			"template_name": "_Test Coach Template",
			"operations": [{"operation": op, "workstation": ws, "planned_hours": 10}],
			"materials": [{"operation": op, "item_code": item, "qty": 2, "uom": "Nos", "rate": 50}]
			if materials is None
			else materials,
			"quote_lines": [{"description": "Body work", "qty": 1, "rate": 1000, "is_body_work": 1}]
			if quote_lines is None
			else quote_lines,
			**kwargs,
		}
	)
	return doc


class TestBuildTemplate(ERPNextTestSuite):
	def test_template_saves_with_valid_lines(self):
		doc = make_template().insert()
		self.assertEqual(doc.name, "_Test Coach Template")
		self.assertEqual(doc.operations[0].labour_rate, 100)
		self.assertEqual(doc.operations[0].labour_cost, 1000)
		self.assertEqual(doc.materials[0].amount, 100)

	def test_material_operation_must_exist(self):
		other = make_operation(
			"_Test Coach Other Op", make_workstation("_Test Coach WS", "Work In Progress - _TC")
		)
		doc = make_template(
			materials=[{"operation": other, "item_code": make_stock_item("_Test Coach Plate"), "qty": 1}]
		)
		self.assertRaises(frappe.ValidationError, doc.insert)

	def test_one_body_work_line(self):
		two = make_template(
			quote_lines=[
				{"description": "A", "qty": 1, "rate": 10, "is_body_work": 1},
				{"description": "B", "qty": 1, "rate": 10, "is_body_work": 1},
			]
		)
		self.assertRaises(frappe.ValidationError, two.insert)
		# a draft with no body-work line still saves, but quoting is refused
		none = make_template(quote_lines=[{"description": "Extra", "qty": 1, "rate": 10}]).insert()
		self.assertRaises(frappe.ValidationError, require_body_work_line, none)

	def test_subcontract_supplier_needed_only_to_start(self):
		doc = make_template()
		doc.operations[0].execution = "Subcontract"
		doc.insert()
		self.assertRaises(frappe.ValidationError, require_subcontract_suppliers, doc)

	def test_duplicate_operation_refused(self):
		doc = make_template()
		row = doc.operations[0]
		doc.append("operations", {"operation": row.operation, "workstation": row.workstation})
		self.assertRaises(frappe.ValidationError, doc.insert)
