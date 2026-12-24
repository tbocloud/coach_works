import ast
import json
import os
import re

import frappe
from erpnext.tests.utils import ERPNextTestSuite
from frappe.utils import get_system_timezone, set_request
from frappe.website.serve import get_response

from coach_works.setup.roles import sync_permissions, sync_roles
from coach_works.tests.factory import make_worker, setup_coach_settings

BUNDLE_JS = re.compile(r'<script[^>]+src="[^"]*cw\.bundle\.[\w.]*js"')
BUNDLE_CSS = re.compile(r'<link[^>]+href="[^"]*cw\.bundle\.[\w.]*css"')
METHOD_PATH = re.compile(r'"(coach_works\.worker_app\.[\w.]+)"')
BOOT = re.compile(r'<script type="application/json" id="cwp-boot">(.*?)</script>', re.S)


# "English": "Malayalam", as server_texts.js lists them
SERVER_TEXT = re.compile(r'^\t("(?:[^"\\]|\\.)*"):\s*("(?:[^"\\]|\\.)*"),$', re.M)
PLACEHOLDER = re.compile(r"\{\d+\}")
# code outside worker_app that the phone's calls run: file -> its functions (None: all)
PHONE_SERVICES = {
	"services/production.py": {
		"get_wip",
		"issue_materials",
		"_transfer_entry",
		"set_missing_values",
		"_refuse_shortage",
		"return_materials",
		"change_wip",
		"finish_operation",
		"require_operating_cost_account",
		"_check_warehouse",
		"_refuse_finished",
		"_refuse_out_of_order",
	},
	"services/quality.py": {"start_qc", "final_job_card", "check_result"},
	"services/company.py": {"get_company_settings"},
	"events.py": {"job_card_validate", "_check_may_log"},
}


def refusals(path: str, functions: set | None = None) -> set[str]:
	"""The texts a file's `frappe.throw(...)` calls can show, without their titles."""
	with open(path, encoding="utf-8") as source:
		tree = ast.parse(source.read())
	roots = [tree]
	if functions is not None:
		roots = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in functions]
		missing = functions - {node.name for node in roots}
		if missing:
			raise AssertionError(f"{path} has no {missing}")
	texts = set()
	for root in roots:
		for call in ast.walk(root):
			if not (isinstance(call, ast.Call) and getattr(call.func, "attr", "") == "throw" and call.args):
				continue
			for node in ast.walk(call.args[0]):
				if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_":
					if isinstance(node.args[0], ast.Constant):
						texts.add(node.args[0].value)
	return texts


class TestWorkerPage(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		sync_roles()
		sync_permissions()
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(setattr, frappe.local, "request", getattr(frappe.local, "request", None))
		session = frappe.local.session
		self.addCleanup(setattr, session, "data", session.get("data"))
		self.addCleanup(setattr, frappe.local, "flags", frappe.local.flags)
		frappe.local.flags = frappe._dict(frappe.local.flags)

	def get(self, path: str, user: str, csrf_token: str | None = None):
		frappe.set_user(user)
		# a fresh session record, as a real request has
		frappe.local.session.data = frappe._dict(csrf_token=csrf_token)
		frappe.local.flags.commit = False
		set_request(method="GET", path=path)
		return get_response(path)

	def page(self, user: str, csrf_token: str | None = None) -> tuple[str, dict]:
		response = self.get("/cw", user, csrf_token)
		self.assertEqual(response.status_code, 200)
		html = response.get_data(as_text=True)
		self.assertRegex(html, BUNDLE_JS)
		self.assertRegex(html, BUNDLE_CSS)
		self.assertIn('href="/cw-manifest.json"', html)
		# the shell is plain: no desk bundles
		self.assertNotIn("desk.bundle", html)
		boot = BOOT.search(html)
		self.assertTrue(boot, "the page carries its boot data")
		return html, json.loads(boot.group(1))

	def test_cw_renders_login_for_guest(self):
		_html, boot = self.page("Guest")
		self.assertEqual(boot["role"], "guest")
		self.assertIsNone(boot["csrf_token"])
		# the phone types supervisor times on the site's clock
		self.assertEqual(boot["time_zone"], get_system_timezone())
		self.assertIsInstance(boot["utc_offset_minutes"], int)

	def test_cw_renders_for_worker(self):
		user, employee = make_worker("Coach Test Page Worker", ["Coach Worker"])
		_html, boot = self.page(user)
		self.assertEqual(boot["role"], "worker")
		self.assertEqual(boot["user"], user)
		self.assertTrue(boot["csrf_token"])
		self.assertEqual(boot["csrf_token"], frappe.local.session.data.csrf_token)
		self.assertEqual(boot["employee_name"], frappe.db.get_value("Employee", employee, "employee_name"))
		# a new token is saved with the session, so this GET must be committed
		self.assertTrue(frappe.local.flags.commit)

	def test_cw_keeps_an_existing_token_without_a_commit(self):
		user, _employee = make_worker("Coach Test Page Token", ["Coach Worker"])
		_html, boot = self.page(user, csrf_token="kept-token")
		self.assertEqual(boot["csrf_token"], "kept-token")
		self.assertFalse(frappe.local.flags.commit)

	def test_cw_guest_page_commits_nothing(self):
		self.page("Guest")
		self.assertFalse(frappe.local.flags.commit)

	def test_cw_renders_for_supervisor(self):
		user, _employee = make_worker("Coach Test Page Boss", ["Coach Supervisor"])
		_html, boot = self.page(user)
		self.assertEqual(boot["role"], "supervisor")

	def test_cw_tells_other_users_it_is_for_workshop_staff(self):
		user, _employee = make_worker("Coach Test Page Office", ["Coach Office"])
		_html, boot = self.page(user)
		self.assertEqual(boot["role"], "none")
		self.assertIsNone(boot["employee_name"])

	def test_boot_data_cannot_break_out_of_its_script_tag(self):
		user, employee = make_worker("Coach Test Page Quote", ["Coach Worker"])
		frappe.db.set_value("Employee", employee, "first_name", "</script><b>x")
		frappe.db.set_value("Employee", employee, "employee_name", "</script><b>x")
		html, boot = self.page(user)
		self.assertEqual(boot["employee_name"], "</script><b>x")
		self.assertNotIn("</script><b>x", html)

	def test_manifest_served(self):
		response = self.get("/cw-manifest.json", "Guest")
		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.mimetype, "application/json")
		manifest = json.loads(response.get_data(as_text=True))
		self.assertEqual(manifest["start_url"], "/cw")
		self.assertEqual(manifest["scope"], "/cw")
		self.assertEqual(manifest["display"], "standalone")
		self.assertEqual(manifest["name"], "Coach Works")
		self.assertEqual(manifest["short_name"], "CW")
		self.assertEqual({icon["sizes"] for icon in manifest["icons"]}, {"192x192", "512x512"})
		for icon in manifest["icons"]:
			path = icon["src"].removeprefix("/assets/coach_works/")
			self.assertTrue(os.path.isfile(frappe.get_app_path("coach_works", "public", path)), icon["src"])

	def test_service_worker_served(self):
		response = self.get("/cw-sw.js", "Guest")
		self.assertEqual(response.status_code, 200)
		self.assertIn("javascript", response.mimetype)
		script = response.get_data(as_text=True)
		self.assertNotIn("{{", script)
		# the cache name changes with every build
		self.assertIn(f'CACHE_PREFIX + "{frappe.utils.get_build_version()}"', script)
		# answers of the API are never kept by the service worker
		self.assertIn('url.pathname.startsWith("/api/")) return;', script)

	def app_source(self, name: str) -> str:
		path = frappe.get_app_path("coach_works", "public", "js", "worker_app", name)
		with open(path, encoding="utf-8") as source:
			return source.read()

	def test_refusals_the_phone_can_get_are_in_malayalam(self):
		texts = {
			json.loads(en): json.loads(ml)
			for en, ml in SERVER_TEXT.findall(self.app_source("server_texts.js"))
		}
		self.assertGreater(len(texts), 60)
		app = frappe.get_app_path("coach_works")
		folder = os.path.join(app, "worker_app")
		wanted = set()
		for name in os.listdir(folder):
			if name.endswith(".py") and not name.startswith("test_"):
				wanted |= refusals(os.path.join(folder, name))
		for name, functions in PHONE_SERVICES.items():
			wanted |= refusals(os.path.join(app, *name.split("/")), functions)
		self.assertIn("This job is not yours.", wanted)
		self.assertEqual(sorted(wanted - set(texts)), [])
		for english, malayalam in texts.items():
			self.assertRegex(malayalam, "[\u0d00-\u0d7f]", english)
			self.assertLessEqual(
				set(PLACEHOLDER.findall(malayalam)), set(PLACEHOLDER.findall(english)), english
			)

	def test_bundle_calls_whitelisted_methods(self):
		paths = set(METHOD_PATH.findall(self.app_source("queue.js")))
		actions = {"card_materials", "issue", "return_items", "places", "move", "finish"}
		self.assertLessEqual({f"coach_works.worker_app.supervisor_actions.{name}" for name in actions}, paths)
		qc = {"qc_jobs", "open_qc", "save_qc", "submit_qc", "attach_qc_photo"}
		self.assertLessEqual({f"coach_works.worker_app.qc.{name}" for name in qc}, paths)
		for path in paths:
			self.assertIn(frappe.get_attr(path), frappe.whitelisted, path)

	def test_card_actions_are_online_only(self):
		source = self.app_source("supervisor_actions.js")
		for name in ("issue", "return_items", "move", "finish"):
			self.assertIn(f'"{name}"', source)
		self.assertIn("queue.callOnline(", source)
		self.assertNotIn("enqueue", source)
		strings = self.app_source("strings.js")
		self.assertIn('needs_network: "നെറ്റ്‌വർക്ക് വേണം"', strings)
		self.assertIn('needs_network: "Needs network"', strings)

	def test_qc_is_online_only_and_photos_go_between_save_and_submit(self):
		source = self.app_source("qc_kept.js")
		self.assertNotIn("enqueue", source)
		order = [source.index(f'"{name}"') for name in ("save_qc", "attach_qc_photo", "submit_qc")]
		self.assertEqual(order, sorted(order))
		self.assertEqual(source.count("queue.callOnline("), 2)
		screen = self.app_source("qc.js")
		for name in ("qc_jobs", "open_qc"):
			self.assertIn(f'readOnline("{name}"', screen)
