# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""No test may change the Quickbooks Setting of the real site.

Step 3 of the regression found "Auto Push Payment Entry" switched off on
site1.local: a live check script set it in a finally block and did not put
the old value back. Tests mock get_settings. A test that really has to
write a setting does it inside tests.utils.preserve_settings(), which puts
every changed value back.
"""

import pathlib
import re
import unittest

import frappe

from quickbooks_connector import tests
from quickbooks_connector.tests.utils import SETTINGS_DOCTYPE, preserve_settings, settings_snapshot

APP = pathlib.Path(__file__).resolve().parents[1]
WRITE = re.compile(r"set_value|set_single_value|db_set|\.save\(|\.insert\(|\.delete\(|delete_doc")
SETTINGS = re.compile(r"[\"']Quickbooks Setting[\"']|SETTINGS_DOCTYPE|get_settings\(\)\.(save|db_set)")
ALLOWED = {"utils.py", "test_zz_settings_guard.py"}


class TestSettingsGuard(unittest.TestCase):
	def test_no_test_writes_settings_outside_preserve_settings(self):
		offenders = []
		for path in sorted(APP.rglob("test_*.py")) + [APP / "tests" / "utils.py"]:
			if path.name in ALLOWED:
				continue
			text = path.read_text()
			for number, line in enumerate(text.splitlines(), 1):
				if SETTINGS.search(line) and WRITE.search(line) and "preserve_settings" not in text:
					offenders.append(f"{path.relative_to(APP)}:{number}: {line.strip()}")
		self.assertEqual(offenders, [], "write Quickbooks Setting only inside preserve_settings()")

	def test_preserve_settings_puts_changed_values_back(self):
		name = frappe.db.get_value(SETTINGS_DOCTYPE, {}, "name")
		if not name:
			self.skipTest("no Quickbooks Setting on this site")
		before = frappe.db.get_value(SETTINGS_DOCTYPE, name, "auto_push_journal_entry")
		with self.assertRaises(RuntimeError), preserve_settings():
			frappe.db.set_value(SETTINGS_DOCTYPE, name, "auto_push_journal_entry", 0 if before else 1, update_modified=False)
			frappe.db.commit()
			raise RuntimeError("a failing test")
		self.assertEqual(frappe.db.get_value(SETTINGS_DOCTYPE, name, "auto_push_journal_entry"), before)

	def test_settings_unchanged_since_the_run_started(self):
		"""Runs last (file name): the values match those at the first import."""
		if tests.SETTINGS_AT_START is None:
			self.skipTest("the run started without a database connection")
		self.assertEqual(settings_snapshot(), tests.SETTINGS_AT_START)
