# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Demo reset (#69): run code check, whole-word match, cancel order, and the
dry-run simulation's guards. QuickBooks and the database are mocked; nothing
is written."""

import unittest
from unittest import mock

import frappe

from quickbooks_connector.repairs import demo_reset as dr


class TestDemoReset(unittest.TestCase):
	"""Pure helpers of quickbooks_connector.repairs.demo_reset."""

	def test_run_code_is_checked(self):
		"""A code is 2–12 letters, digits or dashes, returned in capitals."""
		self.assertEqual(dr._check_code(" p1 "), "P1")
		self.assertEqual(dr._check_code("DEMO-2"), "DEMO-2")
		for bad in ("", "X", "P 1", "P1;--", "ABCDEFGHIJKLM"):
			with self.assertRaises(frappe.ValidationError):
				dr._check_code(bad)

	def test_whole_word_only(self):
		"""P1 matches "Sunrise Landscaping P1" and "HOSE-P1", never "P10" or "SP1"."""
		word = dr._word("P1")
		for text in ("Sunrise Landscaping P1", "HOSE-P1", "December rent P1", "TR-P1-1"):
			self.assertTrue(word.search(text), text)
		for text in ("Sunrise Landscaping P10", "SP1 Ltd", "HOSE-P1A", "PREPAID"):
			self.assertFalse(word.search(text), text)
		self.assertFalse(dr._word("PREP").search("Prepaid PREPAID"))

	def test_cancel_order(self):
		"""QuickBooks-made journals (deposits) first, then payments, other
		journals, returns, invoices; exchange gain / loss journals last."""
		docs = [
			{"doctype": "Sales Invoice", "name": "SI-1", "is_return": 0, "origin": "ERPNext"},
			{"doctype": "Journal Entry", "name": "JV-3", "voucher_type": "Exchange Gain Or Loss", "origin": None},
			{"doctype": "Sales Invoice", "name": "SI-2", "is_return": 1, "origin": "ERPNext"},
			{"doctype": "Journal Entry", "name": "JV-2", "voucher_type": "Journal Entry", "origin": "ERPNext"},
			{"doctype": "Payment Entry", "name": "PE-1", "origin": "QuickBooks"},
			{"doctype": "Journal Entry", "name": "JV-1", "voucher_type": "Bank Entry", "origin": "QuickBooks"},
		]
		self.assertEqual([d["name"] for d in sorted(docs, key=dr._phase)], ["JV-1", "PE-1", "JV-2", "SI-2", "SI-1", "JV-3"])

	def test_simulation_blocks_commits_and_rolls_back(self):
		"""A commit inside the simulation aborts it; the transaction is rolled
		back and commit, enqueue and the pull flag are restored."""
		real_commit, real_enqueue = frappe.db.commit, frappe.enqueue
		doc = mock.Mock()
		doc.cancel.side_effect = lambda: frappe.db.commit()
		with mock.patch.object(frappe.db, "get_value", return_value=1), \
				mock.patch.object(frappe.db, "savepoint"), \
				mock.patch.object(frappe.db, "rollback") as rollback, \
				mock.patch.object(frappe, "get_doc", return_value=doc):
			with self.assertRaises(dr.SimulationCommit):
				dr.simulate([{"doctype": "Sales Invoice", "name": "SI-1", "origin": "ERPNext"}])
			rollback.assert_called_with()
		self.assertNotIn("commit", vars(frappe.db))
		self.assertEqual(frappe.db.commit, real_commit)
		self.assertIs(frappe.enqueue, real_enqueue)
		self.assertFalse(frappe.flags.get("in_quickbooks_pull"))

	def test_simulation_retries_and_reports_blocked(self):
		"""A document refused first is tried again after the others; one that
		is always refused is reported as blocked with its error."""
		done = []

		def make(name):
			doc = mock.Mock()

			def cancel():
				if name == "SI-0" and "SI-1" not in done:
					raise frappe.LinkExistsError("linked with SI-1")
				if name == "SI-9":
					raise frappe.ValidationError("never")
				done.append(name)
			doc.cancel.side_effect = cancel
			return doc

		docs = [{"doctype": "Sales Invoice", "name": n, "origin": "ERPNext"} for n in ("SI-9", "SI-1", "SI-0")]
		docs.append({"doctype": "Payment Entry", "name": "PE-1", "origin": "ERPNext"})
		with mock.patch.object(frappe.db, "get_value", return_value=1), \
				mock.patch.object(frappe.db, "savepoint"), \
				mock.patch.object(frappe.db, "rollback"), \
				mock.patch.object(frappe, "get_doc", side_effect=lambda dt, n: make(n)):
			order, blocked = dr.simulate(docs)
		self.assertEqual([d["name"] for d in order], ["PE-1", "SI-1", "SI-0"])
		self.assertEqual([(d["name"], d["error"]) for d in blocked], [("SI-9", "never")])
