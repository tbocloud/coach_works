"""Login and keeping workers out of the desk."""

import frappe
from werkzeug.exceptions import HTTPException
from werkzeug.utils import redirect

from coach_works.services.access import _is_worker_only

WORKER_HOME = "/cw"
DESK_PREFIXES = ("/app", "/desk")


def keep_workers_out_of_desk() -> None:
	"""before_request: send a worker-only user who opens the desk to the worker page.

	Raising `frappe.Redirect` here would not redirect: Frappe's `handle_exception` only knows
	redirects raised while a web page renders, and answers this one with an error page. A werkzeug
	HTTPException that carries its own response is returned to the client as it is.
	"""
	request = getattr(frappe.local, "request", None)
	path = getattr(request, "path", "") or ""
	if not any(path == prefix or path.startswith(prefix + "/") for prefix in DESK_PREFIXES):
		return
	if not _is_worker_only(frappe.session.user):
		return
	raise HTTPException(response=redirect(WORKER_HOME, 302))
