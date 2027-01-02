import frappe
from erpnext.tests.utils import ERPNextTestSuite

from coach_works.services.estimate import copy_from_job, get_template_rows, net_rate
from coach_works.tests.factory import (
	make_coach_job,
	make_operation,
	make_stock_item,
	make_workstation,
	setup_coach_settings,
)


def make_estimate(job=None, **kwargs):
	"""A Build Estimate with one in-house operation, one material and one body-work line."""
	ws = make_workstation("_Test Coach WS", "Work In Progress - _TC", 100)
	op = make_operation("_Test Coach Op", ws)
	item = make_stock_item("_Test Coach Plate", 50)
	values = {
		"doctype": "Build Estimate",
		"coach_job": job or make_coach_job().name,
		"operations": [{"operation": op, "workstation": ws, "planned_hours": 10, "labour_rate": 200}],
		"materials": [{"operation": op, "item_code": item, "qty": 3, "uom": "Nos", "rate": 1000}],
		"quote_lines": [
			{
				"description": "Body work",
				"qty": 1,
				"rate": 59000,
				"price_includes_gst": 1,
				"is_body_work": 1,
			}
		],
	}
	values.update(kwargs)
	return frappe.get_doc(values)


class TestBuildEstimate(ERPNextTestSuite):
	def test_totals(self):
		ws = make_workstation("_Test Coach WS", "Work In Progress - _TC", 100)
		paint = make_operation("_Test Coach Paint", ws)
		doc = make_estimate(overhead_percent=10)
		doc.append(
			"operations",
			{"operation": paint, "workstation": ws, "execution": "Subcontract", "subcontract_rate": 5000},
		)
		doc.insert()

		self.assertEqual(doc.status, "Draft")
		self.assertEqual(doc.labour_cost, 2000)
		self.assertEqual(doc.subcontract_cost, 5000)
		self.assertEqual(doc.material_cost, 3000)
		self.assertEqual(doc.overhead_amount, 1000)
		self.assertEqual(doc.total_cost, 11000)
		self.assertEqual(doc.quoted_price, 50000.0)
		self.assertEqual(doc.margin, 39000)
		self.assertEqual(doc.margin_percent, 78)

	def test_net_rate(self):
		line = frappe._dict(rate=59000, price_includes_gst=1)
		self.assertEqual(net_rate(line), 50000.0)
		self.assertEqual(net_rate(frappe._dict(rate=1000, price_includes_gst=0)), 1000)

	def test_overhead_defaults_from_settings(self):
		setup_coach_settings()
		frappe.db.set_single_value("Coach Works Settings", "overhead_percent", 12)
		doc = make_estimate().insert()
		self.assertEqual(doc.overhead_percent, 12)

	def test_draft_saves_without_body_work_or_supplier(self):
		doc = make_estimate(quote_lines=[]).insert()
		self.assertEqual(doc.quoted_price, 0)
		self.assertEqual(doc.margin_percent, 0)

	def test_fill_from_template(self):
		ws = make_workstation("_Test Coach WS", "Work In Progress - _TC", 100)
		op = make_operation("_Test Coach Op", ws)
		item = make_stock_item("_Test Coach Plate", 50)
		template = frappe.get_doc(
			{
				"doctype": "Build Template",
				"template_name": "_Test Estimate Template",
				"operations": [{"operation": op, "workstation": ws, "planned_hours": 4}],
				"materials": [{"operation": op, "item_code": item, "qty": 2, "uom": "Nos", "rate": 50}],
				"quote_lines": [{"description": "Body work", "qty": 1, "rate": 1000, "is_body_work": 1}],
			}
		).insert()

		doc = frappe.get_doc(
			{"doctype": "Build Estimate", "coach_job": make_coach_job().name, "build_template": template.name}
		).insert()
		self.assertEqual(len(doc.operations), 1)
		self.assertEqual(doc.operations[0].planned_hours, 4)
		self.assertEqual(doc.materials[0].qty, 2)
		self.assertEqual(doc.quote_lines[0].description, "Body work")
		self.assertEqual(doc.material_cost, 100)

		# rows already entered are kept: the template does not overwrite them
		own = make_estimate(build_template=template.name).insert()
		self.assertEqual(own.operations[0].planned_hours, 10)

	def test_template_chosen_on_saved_estimate_fills_rows(self):
		from coach_works.job_work.doctype.coach_job.coach_job import make_estimate as make_job_estimate

		ws = make_workstation("_Test Coach WS", "Work In Progress - _TC", 100)
		op = make_operation("_Test Coach Op", ws)
		item = make_stock_item("_Test Coach Plate", 50)
		template = frappe.get_doc(
			{
				"doctype": "Build Template",
				"template_name": "_Test Late Template",
				"operations": [{"operation": op, "workstation": ws, "planned_hours": 4}],
				"materials": [{"operation": op, "item_code": item, "qty": 2, "uom": "Nos", "rate": 50}],
				"quote_lines": [{"description": "Body work", "qty": 1, "rate": 1000, "is_body_work": 1}],
			}
		).insert()

		# a job without a template, as Start Job on a Lead makes it
		doc = frappe.get_doc("Build Estimate", make_job_estimate(make_coach_job().name))
		self.assertFalse(doc.operations)
		doc.build_template = template.name
		doc.save()
		doc.reload()
		self.assertEqual(doc.operations[0].planned_hours, 4)
		self.assertEqual(doc.materials[0].qty, 2)
		self.assertEqual(doc.quote_lines[0].description, "Body work")
		self.assertEqual(doc.material_cost, 100)

		# rows already entered are kept
		own = make_estimate().insert()
		own.build_template = template.name
		own.save()
		self.assertEqual(own.operations[0].planned_hours, 10)

	def test_template_rows_match_the_saved_estimate(self):
		ws = make_workstation("_Test Coach WS", "Work In Progress - _TC", 100)
		op = make_operation("_Test Coach Op", ws)
		item = make_stock_item("_Test Coach Plate", 50)
		template = frappe.get_doc(
			{
				"doctype": "Build Template",
				"template_name": "_Test Preview Template",
				"operations": [{"operation": op, "workstation": ws, "planned_hours": 4, "labour_rate": 200}],
				"materials": [{"operation": op, "item_code": item, "qty": 2, "uom": "Nos", "rate": 50}],
				"quote_lines": [{"description": "Body work", "qty": 1, "rate": 5000, "is_body_work": 1}],
			}
		).insert()
		job = make_coach_job().name

		shown = get_template_rows(template.name, overhead_percent=10)
		self.assertNotIn("name", shown["rows"]["operations"][0])
		self.assertEqual(shown["totals"]["total_cost"], 990)

		# the form saves the rows it was given: same rows once, same totals
		doc = frappe.get_doc({"doctype": "Build Estimate", "coach_job": job, "overhead_percent": 10}).insert()
		doc.build_template = template.name
		for table, rows in shown["rows"].items():
			for row in rows:
				doc.append(table, row)
		doc.save()
		for table in ("operations", "materials", "quote_lines"):
			self.assertEqual(len(doc.get(table)), 1)
		self.assertEqual(doc.operations[0].labour_rate, 200)
		for field, value in shown["totals"].items():
			self.assertEqual(doc.get(field), value, field)

	def test_template_rows_need_estimate_access(self):
		template = frappe.get_doc(
			{"doctype": "Build Template", "template_name": "_Test Private Template"}
		).insert()
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": "_test_estimate_supervisor@example.com",
				"first_name": "Supervisor",
				"send_welcome_email": 0,
				"roles": [{"role": "Coach Supervisor"}],
			}
		).insert(ignore_permissions=True)
		with self.set_user(user.name):
			with self.assertRaises(frappe.PermissionError):
				get_template_rows(template.name)

	def test_copy_from_job(self):
		source = make_estimate(job=make_coach_job().name).insert()
		source.db_set("status", "Accepted")

		target_job = make_coach_job().name
		target = frappe.get_doc({"doctype": "Build Estimate", "coach_job": target_job}).insert()
		copy_from_job(target.name, source.coach_job)

		target.reload()
		self.assertEqual(target.status, "Draft")
		self.assertEqual(len(target.operations), 1)
		self.assertEqual(target.operations[0].planned_hours, 10)
		self.assertEqual(target.materials[0].item_code, "_Test Coach Plate")
		self.assertEqual(target.quote_lines[0].rate, 59000)
		self.assertEqual(target.total_cost, source.total_cost)

	def test_copy_from_job_needs_an_accepted_estimate(self):
		source = make_estimate(job=make_coach_job().name).insert()  # still Draft
		target = frappe.get_doc({"doctype": "Build Estimate", "coach_job": make_coach_job().name}).insert()
		with self.assertRaises(frappe.ValidationError):
			copy_from_job(target.name, source.coach_job)

	def test_supervisor_has_no_access(self):
		self.assertFalse(
			frappe.db.exists("Custom DocPerm", {"parent": "Build Estimate", "role": "Coach Supervisor"})
		)
		meta = frappe.get_meta("Build Estimate")
		self.assertNotIn("Coach Supervisor", [p.role for p in meta.permissions])

	def test_switched_row_rates_are_ignored(self):
		doc = make_estimate(overhead_percent=0)
		row = doc.operations[0]
		row.execution = "Subcontract"
		row.subcontract_rate = 700
		doc.insert()
		self.assertEqual(doc.labour_cost, 0)
		self.assertEqual(doc.subcontract_cost, 700)

		row = doc.operations[0]
		row.execution = "In-house"
		doc.save()
		self.assertEqual(doc.labour_cost, 2000)
		self.assertEqual(doc.subcontract_cost, 0)

	def test_copy_prefers_initial_estimate(self):
		job = make_coach_job().name
		initial = make_estimate(job=job).insert()
		initial.db_set("status", "Accepted")
		extra = make_estimate(job=job, estimate_type="Additional", overhead_percent=0).insert()
		extra.db_set("status", "Accepted")

		target = frappe.get_doc({"doctype": "Build Estimate", "coach_job": make_coach_job().name}).insert()
		copy_from_job(target.name, job)
		target.reload()
		self.assertEqual(target.quote_lines[0].rate, 59000)
		self.assertEqual(len(target.operations), 1)
