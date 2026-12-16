"""Tests of the QuickBooks connector.

The first import of this package records the site's Quickbooks Setting
values; test_zz_settings_guard checks that no test changed them.
"""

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
