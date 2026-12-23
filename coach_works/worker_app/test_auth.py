from types import SimpleNamespace
from unittest.mock import patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite
from werkzeug.exceptions import HTTPException

from coach_works.setup.roles import sync_permissions, sync_roles
from coach_works.tests.factory import make_worker, setup_coach_settings
from coach_works.worker_app.auth import keep_workers_out_of_desk


class TestKeepWorkersOutOfDesk(ERPNextTestSuite):
	def setUp(self):
		setup_coach_settings()
		sync_roles()
		sync_permissions()
		self.addCleanup(frappe.set_user, "Administrator")
		self.worker_user, _ = make_worker("Coach Test Labourer", ["Coach Worker"])
		self.supervisor_user, _ = make_worker("Coach Test Boss", ["Coach Supervisor"])

	def call(self, user: str, path: str):
		frappe.set_user(user)
		with patch.object(frappe.local, "request", SimpleNamespace(path=path), create=True):
			return keep_workers_out_of_desk()

	def test_worker_is_sent_from_the_desk_to_the_worker_page(self):
		for path in ("/app", "/app/job-card", "/desk/job-card"):
			with self.assertRaises(HTTPException) as caught:
				self.call(self.worker_user, path)
			response = caught.exception.get_response()
			self.assertEqual(response.status_code, 302)
			self.assertEqual(response.headers["Location"], "/cw")

	def test_supervisor_is_left_alone(self):
		self.assertIsNone(self.call(self.supervisor_user, "/app/job-card"))

	def test_worker_page_and_api_are_left_alone(self):
		for path in ("/cw", "/api/method/ping", "/application"):
			self.assertIsNone(self.call(self.worker_user, path), path)
