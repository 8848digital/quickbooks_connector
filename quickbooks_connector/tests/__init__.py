"""Tests of the QuickBooks connector.

They run only on a test site (`quickbooks_test_site: 1` in its site
config): see quickbooks_connector/test_guard.py. During a test run the
import checks the site again (also with --skip-before-tests) and blocks
real jobs and QuickBooks calls.

The first import of this package records the site's Quickbooks Setting
values; test_zz_settings_guard checks that no test changed them.
"""

import frappe

if frappe.flags.in_test:
	from quickbooks_connector import test_guard

	test_guard.check_site()
	test_guard.block_side_effects()

SETTINGS_AT_START = None


def remember_settings():
	"""Record the Quickbooks Setting values once, at the start of the run."""
	global SETTINGS_AT_START
	if SETTINGS_AT_START is None:
		try:
			from quickbooks_connector.tests.utils import settings_snapshot

			SETTINGS_AT_START = settings_snapshot()
		except Exception:  # no database connection yet: the guard test takes it
			SETTINGS_AT_START = None


remember_settings()
