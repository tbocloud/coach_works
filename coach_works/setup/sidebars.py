"""Version 16 sidebars for apps that still ship the old `workspace_sidebar/` fixtures.

Frappe 16 imports a sidebar only from `<app>/<module>/sidebar/`, so a module whose app has not
converted yet (India Compliance's GST India) falls back to a generated flat list of links. Until
the app ships its own, the same sidebar is kept here and written on migrate as a site sidebar
(`standard = 0`), which orphan cleanup leaves alone.

Once the app ships the file, or the sidebar is already standard, nothing is written: the app's
own import wins.
"""

import json
import os

import frappe

DATA_DIR = os.path.join(os.path.dirname(__file__), "sidebar_files")

# file here -> (app, module folder) whose own export makes it unnecessary
SIDEBARS = {"gst_india.json": ("india_compliance", "gst_india")}


def apply():
	for fname, (app, module_folder) in SIDEBARS.items():
		try:
			# audited: a fixed file name in the app's own folder
			with open(os.path.join(DATA_DIR, fname)) as f:  # nosemgrep
				doc = json.load(f)
			if needed(doc, app, module_folder):
				write(doc)
		except Exception:
			# a sidebar is navigation only: never fail the migrate over one
			frappe.log_error(title=f"Sidebar {fname} not written")


def installed(app: str) -> bool:
	return app in frappe.get_installed_apps()


def needed(doc: dict, app: str, module_folder: str) -> bool:
	if not installed(app):
		return False
	slug = frappe.scrub(doc["name"])
	shipped = os.path.join(frappe.get_app_path(app, module_folder), "sidebar", slug, f"{slug}.json")
	if os.path.exists(shipped):
		return False
	return not frappe.db.get_value("Sidebar", doc["name"], "standard")


def write(doc: dict) -> None:
	values = {k: v for k, v in doc.items() if k not in ("creation", "modified", "modified_by", "owner")}
	values["standard"] = 0
	flag = frappe.flags.in_import
	frappe.flags.in_import = True  # a sidebar belongs to its app: only a system write may save one
	try:
		if frappe.db.exists("Sidebar", doc["name"]):
			sidebar = frappe.get_doc("Sidebar", doc["name"])
			sidebar.set("items", [])
			sidebar.update(values)
			sidebar.save(ignore_permissions=True)
		else:
			frappe.get_doc(values).insert(ignore_permissions=True)
	finally:
		frappe.flags.in_import = flag
	frappe.clear_cache()
