import hashlib
import hmac
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import frappe
from erpnext.tests.utils import ERPNextTestSuite
from frappe.utils import set_request

from coach_works.setup.roles import sync_permissions, sync_roles
from coach_works.tests.factory import make_worker, setup_coach_settings
from coach_works.worker_app import auth, whatsapp

SECRET = "test-app-secret"
OWN_ID = "111222333"


class TestWhatsappLogin(ERPNextTestSuite):
	PHONE = "9847055501"
	SENDER = "919847055501"
	IP = "10.9.8.6"

	def setUp(self):
		setup_coach_settings()
		sync_roles()
		sync_permissions()
		self.addCleanup(frappe.set_user, "Administrator")
		for name in ("login_manager", "request"):
			self.addCleanup(setattr, frappe.local, name, getattr(frappe.local, name, None))
		frappe.local.login_manager = SimpleNamespace(login_as=frappe.set_user)
		frappe.local.request_ip = self.IP
		self.settings = frappe.get_single(whatsapp.SETTINGS)
		self.settings.update(
			{
				"enabled": 1,
				"business_number": "+91 98000 00000",
				"phone_number_id": OWN_ID,
				"app_secret": SECRET,
				"country_code": "91",
			}
		)
		self.settings.save()
		self.user, self.employee = make_worker("Coach Test Whatsapp", ["Coach Worker"])
		frappe.db.set_value("Employee", self.employee, {"cell_number": self.PHONE, "status": "Active"})
		self.addCleanup(self.clear_counters)
		self.clear_counters()

	def clear_counters(self):
		auth._delete(whatsapp._start_ip_key(self.IP))
		for phone in (self.SENDER, "919111111111"):
			auth._delete(whatsapp._start_phone_key(phone))

	def start(self, phone: str | None = None) -> tuple[str, str]:
		"""(request, the message the link holds)"""
		answer = whatsapp.start(phone or self.PHONE)
		url = urlparse(answer["url"])
		self.assertEqual((url.netloc, url.path), ("wa.me", "/919800000000"))
		return answer["request"], parse_qs(url.query)["text"][0]

	def deliver(self, text: str, sender: str | None = SENDER, own: str = OWN_ID, secret: str = SECRET) -> int:
		message = {"id": "wamid.1", "type": "text", "text": {"body": text}}
		if sender:
			message["from"] = sender
		value = {"metadata": {"phone_number_id": own}, "messages": [message]}
		raw = json.dumps({"entry": [{"changes": [{"field": "messages", "value": value}]}]}).encode()
		signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
		set_request(
			method="POST",
			path="/api/method/coach_works.worker_app.whatsapp.webhook",
			data=raw,
			headers={"X-Hub-Signature-256": f"sha256={signature}"},
		)
		return whatsapp.webhook().status_code

	def test_login_after_the_message_arrives(self):
		request, text = self.start()
		self.assertEqual(whatsapp.finish(request), {"ok": False, "status": "waiting"})
		self.assertEqual(self.deliver(text), 200)
		answer = whatsapp.finish(request)
		self.assertEqual((answer["ok"], answer["role"]), (True, "worker"))
		self.assertEqual(frappe.session.user, self.user)

	def test_a_request_logs_in_once(self):
		request, text = self.start()
		self.deliver(text)
		self.assertTrue(whatsapp.finish(request)["ok"])
		self.assertEqual(whatsapp.finish(request)["status"], "expired")
		# Meta may deliver the same message again
		self.deliver(text)
		self.assertEqual(whatsapp.finish(request)["status"], "expired")

	def test_another_number_does_not_log_in(self):
		request, text = self.start()
		self.deliver(text, sender="919847055502")
		self.assertEqual(whatsapp.finish(request)["status"], "wrong_number")
		# the right person can still send it
		self.deliver(text)
		self.assertTrue(whatsapp.finish(request)["ok"])

	def test_same_last_ten_digits_in_another_country_does_not_log_in(self):
		request, text = self.start()
		self.deliver(text, sender="1" + self.PHONE)
		self.assertEqual(whatsapp.finish(request)["status"], "wrong_number")
		# nor when that number is typed in full
		request, text = self.start("1" + self.PHONE)
		self.addCleanup(auth._delete, whatsapp._start_phone_key("1" + self.PHONE))
		self.deliver(text, sender="1" + self.PHONE)
		with self.assertRaises(frappe.AuthenticationError):
			whatsapp.finish(request)

	def test_a_hidden_number_is_told_to_use_the_pin(self):
		request, text = self.start()
		self.assertEqual(self.deliver(text, sender=None), 200)
		self.assertEqual(whatsapp.finish(request)["status"], "no_number")

	def test_unsigned_or_wrongly_signed_messages_are_refused(self):
		request, text = self.start()
		self.assertEqual(self.deliver(text, secret="other"), 403)
		set_request(method="POST", path="/", data=b"{}")
		self.assertEqual(whatsapp.webhook().status_code, 403)
		self.assertEqual(whatsapp.finish(request)["status"], "waiting")

	def test_a_message_to_another_business_number_is_left_alone(self):
		request, text = self.start()
		self.assertEqual(self.deliver(text, own="999"), 200)
		self.assertEqual(whatsapp.finish(request)["status"], "waiting")

	def test_unknown_number_learns_nothing_before_it_is_proved(self):
		request, text = self.start("9111111111")
		self.assertEqual(whatsapp.finish(request)["status"], "waiting")
		self.deliver(text, sender="919111111111")
		with self.assertRaises(frappe.AuthenticationError) as caught:
			whatsapp.finish(request)
		self.assertIn("not in the staff list", str(caught.exception))

	def test_office_users_and_disabled_users_are_refused(self):
		frappe.db.set_value("User", self.user, "enabled", 0)
		request, text = self.start()
		self.deliver(text)
		with self.assertRaises(frappe.AuthenticationError):
			whatsapp.finish(request)
		frappe.db.set_value("User", self.user, "enabled", 1)
		frappe.get_doc("User", self.user).add_roles("Coach Manager")
		request, text = self.start()
		self.deliver(text)
		with self.assertRaises(frappe.AuthenticationError) as caught:
			whatsapp.finish(request)
		self.assertIn("Use your normal login for this account.", str(caught.exception))

	def test_expired_or_unknown_request(self):
		self.assertEqual(whatsapp.finish("nothing")["status"], "expired")
		request, _text = self.start()
		left = frappe.cache.ttl(frappe.cache.make_key(whatsapp._request_key(request)))
		self.assertTrue(0 < left <= whatsapp.REQUEST_SECONDS)
		frappe.cache.delete_value(whatsapp._request_key(request))
		self.assertEqual(whatsapp.finish(request)["status"], "expired")

	def test_starts_are_limited(self):
		for _i in range(whatsapp.PHONE_STARTS_PER_15_MIN):
			whatsapp.start(self.PHONE)
		with self.assertRaises(frappe.AuthenticationError) as caught:
			whatsapp.start(self.PHONE)
		self.assertIn("Too many tries.", str(caught.exception))

	def test_switched_off(self):
		request, text = self.start()
		frappe.db.set_single_value(whatsapp.SETTINGS, "enabled", 0)
		self.assertEqual(self.deliver(text), 403)
		self.assertEqual(whatsapp.finish(request)["status"], "expired")
		with self.assertRaises(frappe.AuthenticationError):
			whatsapp.start(self.PHONE)

	def test_address_check(self):
		token = self.settings.verify_token
		self.assertTrue(token)
		for given, status, text in ((token, 200, "4455"), ("wrong", 403, "")):
			set_request(
				method="GET",
				path=f"/?hub.mode=subscribe&hub.verify_token={given}&hub.challenge=4455",
			)
			answer = whatsapp.webhook()
			self.assertEqual((answer.status_code, answer.get_data(as_text=True)), (status, text))
			self.assertEqual(answer.mimetype, "text/plain")

	def test_settings_need_everything_before_enabled(self):
		self.settings.business_number = "98000 00000"
		with self.assertRaises(frappe.ValidationError):
			self.settings.save()
		self.settings.business_number = ""
		with self.assertRaises(frappe.ValidationError):
			self.settings.save()
