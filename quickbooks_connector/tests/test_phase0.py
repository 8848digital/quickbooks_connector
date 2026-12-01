"""Phase 0 bug-fix tests (docs/TWO_WAY_SYNC_PLAN.md §1.5). QuickBooks is mocked."""

import pathlib
import re
import unittest

from quickbooks_connector.qb_constants import MINOR_VERSION

PACKAGE = pathlib.Path(__file__).resolve().parents[1]


class TestMinorVersion(unittest.TestCase):
	def test_constant_is_75(self):
		self.assertEqual(MINOR_VERSION, 75)

	def test_no_hard_coded_minorversion(self):
		pattern = re.compile(r"""minorversion["']?\s*[:=]\s*["']?\d""")
		offenders = []
		for path in PACKAGE.glob("*.py"):
			for no, line in enumerate(path.read_text().splitlines(), 1):
				if pattern.search(line):
					offenders.append(f"{path.name}:{no}: {line.strip()}")
		self.assertEqual(offenders, [], "use qb_constants.MINOR_VERSION")


class TestLogActionDoesNotCommit(unittest.TestCase):
	"""P0-2: log_action() must not commit the caller's transaction, and its
	entries must survive a rollback of that transaction."""

	ACTION = "Phase0 log test"

	def tearDown(self):
		import frappe

		frappe.db.delete("Quickbooks Sync Log", {"action": ["like", f"{self.ACTION}%"]})
		frappe.db.commit()

	def test_no_commit(self):
		from unittest import mock

		import frappe

		from quickbooks_connector.api import log_action

		with mock.patch.object(frappe.db, "commit") as commit:
			log_action(f"{self.ACTION} no commit", {"x": 1})
		commit.assert_not_called()
		frappe.db.rollback()

	def test_kept_on_commit_once(self):
		import frappe

		from quickbooks_connector.api import log_action

		log_action(f"{self.ACTION} commit", {"x": 1})
		frappe.db.commit()
		frappe.db.rollback()  # a later rollback must not write it a second time
		self.assertEqual(frappe.db.count("Quickbooks Sync Log", {"action": f"{self.ACTION} commit"}), 1)

	def test_survives_rollback_but_caller_work_does_not(self):
		import frappe

		from quickbooks_connector.api import log_action

		frappe.db.commit()
		# caller work in the same transaction
		frappe.get_doc({"doctype": "Quickbooks Sync Log", "action": f"{self.ACTION} caller work"}).insert(
			ignore_permissions=True
		)
		log_action(f"{self.ACTION} failed", {"x": 1}, status="Failed")
		log_action(f"{self.ACTION} second", {"x": 2})
		frappe.db.rollback()

		self.assertEqual(frappe.db.count("Quickbooks Sync Log", {"action": f"{self.ACTION} failed"}), 1)
		self.assertEqual(frappe.db.count("Quickbooks Sync Log", {"action": f"{self.ACTION} second"}), 1)
		self.assertEqual(frappe.db.count("Quickbooks Sync Log", {"action": f"{self.ACTION} caller work"}), 0)
