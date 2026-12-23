# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Keep the test suite away from working sites, real jobs and QuickBooks.

| Layer                      | What it does                                          |
|----------------------------|-------------------------------------------------------|
| site config                | a working site has no `allow_tests`: bench refuses   |
| before_tests / tests/__init__ | the connector's tests run only on a site with      |
|                            | `quickbooks_test_site: 1`; elsewhere they stop before |
|                            | the first test and the scheduler is left as it was    |
| block_side_effects         | frappe.enqueue records the job and queues nothing;    |
|                            | an HTTP call to Intuit raises at once                 |
| bootstrap_site             | a blank test site gets ERPNext's test setup (company, |
|                            | chart of accounts, defaults) once                     |

Make a test site once (the first test run sets it up: bootstrap_site):

	bench new-site qbtest.local --install-app erpnext --install-app quickbooks_connector
	bench --site qbtest.local set-config allow_tests true
	bench --site qbtest.local set-config quickbooks_test_site 1
	bench --site qbtest.local set-config pause_scheduler 1
"""

import inspect
from urllib.parse import urlparse

import frappe

FLAG = "quickbooks_test_site"
INTUIT_HOSTS = ("intuit.com", "intuit.net")
BLOCKED_JOBS = []


def is_test_site():
	"""
	True when the site config marks the site as a test site.

	Returns:
		bool: True for a site with `quickbooks_test_site: 1`.
	"""
	return bool(frappe.get_conf().get(FLAG))


def before_tests():
	"""
	before_tests hook: stop on a site that is not a test site, else block
	real jobs and QuickBooks calls for the run.

	Returns:
		None
	"""
	check_site()
	block_side_effects()
	bootstrap_site()


def bootstrap_site():
	"""
	Give a blank test site the base setup the tests and ERPNext's test
	records need: ERPNext's own test bootstrap (setup wizard with company
	"Wind Power LLC", chart of accounts, defaults) when the site has no
	company, and the connector's test company, accounts and Quickbooks
	Setting (tests/fixtures.py).
	Frappe runs only the before_tests hooks of the app under test, so
	ERPNext's does not run by itself.

	Returns:
		None
	"""
	if not frappe.db.a_row_exists("Company"):
		from erpnext.setup.utils import before_tests as erpnext_bootstrap

		erpnext_bootstrap()
	from quickbooks_connector.tests.fixtures import ensure_base

	ensure_base()


def check_site():
	"""
	Stop the run (SystemExit) on a site that is not a test site. The test
	runner has already turned the scheduler off at this point and turns it
	on again only after a run that ends normally, so turn it back on first.

	Returns:
		None
	"""
	if is_test_site():
		return
	_restore_scheduler()
	raise SystemExit(
		f"QuickBooks connector tests refused on site {frappe.local.site}: it is not a test site.\n"
		f"Run them on a test site with `{FLAG}: 1` in its site config (see quickbooks_connector/test_guard.py)."
	)


def _restore_scheduler():
	"""
	Turn the scheduler back on when the test runner turned it off for this
	run (its local `scheduler_disabled_by_user` is False).

	Returns:
		None
	"""
	frame = inspect.currentframe()
	while frame:
		if "scheduler_disabled_by_user" in frame.f_locals:
			if not frame.f_locals["scheduler_disabled_by_user"]:
				from frappe.utils.scheduler import enable_scheduler

				enable_scheduler()
				frappe.db.commit()
			return
		frame = frame.f_back


def block_side_effects():
	"""
	For the test run: frappe.enqueue records the job in BLOCKED_JOBS and
	queues nothing, and requests refuses Intuit hosts. A test that mocks
	frappe.enqueue still sees its own mock.

	Returns:
		None
	"""
	import requests
	from frappe.utils import background_jobs

	frappe.enqueue = background_jobs.enqueue = _no_enqueue
	if not getattr(requests.Session.request, "_quickbooks_guard", False):
		requests.Session.request = _guarded_request(requests.Session.request)


def _no_enqueue(method, *args, **kwargs):
	"""
	frappe.enqueue during tests: record the job, queue nothing.

	Parameters:
		method (str | Callable, required): The job.

	Returns:
		None
	"""
	BLOCKED_JOBS.append((method, kwargs))


def _guarded_request(original):
	"""
	Wrap requests.Session.request so a call to an Intuit host raises.

	Parameters:
		original (Callable, required): requests.Session.request.

	Returns:
		Callable: The wrapped method.
	"""
	def request(self, method, url, *args, **kwargs):
		host = (urlparse(str(url)).hostname or "").lower()
		if any(host == h or host.endswith("." + h) for h in INTUIT_HOSTS):
			raise RuntimeError(f"QuickBooks call blocked in tests: {method} {url}")
		return original(self, method, url, *args, **kwargs)

	request._quickbooks_guard = True
	return request
