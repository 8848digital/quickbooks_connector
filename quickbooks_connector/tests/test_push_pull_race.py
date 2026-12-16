# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""A QuickBooks record pushed from ERPNext is not pulled back as a second
document while its push is still saving the Entity Map link (regression R1:
deduction JournalEntry 773 of PE ACC-PAY-2026-00117 became JE 00061)."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector import qb_refs


class TestPushedFromErpnext(unittest.TestCase):
	def test_reads_the_document_from_the_private_note(self):
		with mock.patch.object(frappe.db, "exists", side_effect=lambda dt, n: dt == "Payment Entry" and n == "ACC-PAY-1"):
			self.assertEqual(qb_refs.pushed_from_erpnext({"PrivateNote": "ERPNext ACC-PAY-1: deductions of the payment"}),
				("Payment Entry", "ACC-PAY-1"))

	def test_unknown_name_or_other_note_is_not_ours(self):
		with mock.patch.object(frappe.db, "exists", return_value=False):
			self.assertIsNone(qb_refs.pushed_from_erpnext({"PrivateNote": "ERPNext ACC-PAY-404"}))
		self.assertIsNone(qb_refs.pushed_from_erpnext({"PrivateNote": "Paid by phone"}))
		self.assertIsNone(qb_refs.pushed_from_erpnext({}))


class TestPullSkipsPushInProgress(unittest.TestCase):
	def setUp(self):
		self.ctx = SimpleNamespace(note=mock.Mock(), company="US Test Co")

	def test_journal_entry_is_skipped_not_created(self):
		from quickbooks_connector import qb_journal_pull

		record = {"Id": "773", "SyncToken": "0", "PrivateNote": "ERPNext ACC-PAY-1: deductions of the payment", "Line": []}
		with mock.patch("quickbooks_connector.qb_entity_map.get", return_value=None), \
			mock.patch.object(qb_journal_pull, "linked", return_value=None), \
			mock.patch.object(qb_refs, "pushed_from_erpnext", return_value=("Payment Entry", "ACC-PAY-1")), \
			mock.patch.object(qb_journal_pull, "build") as build:
			qb_journal_pull.apply_journal(self.ctx, record)
		build.assert_not_called()
		self.assertEqual(self.ctx.note.call_args[0][0], "skipped")
		self.assertIn("ACC-PAY-1", self.ctx.note.call_args[0][3])

	def test_payment_is_skipped_not_created(self):
		from quickbooks_connector import qb_payments

		record = {"Id": "774", "SyncToken": "0", "TotalAmt": 95, "CustomerRef": {"value": "1"}, "Line": [],
			"PrivateNote": "ERPNext ACC-PAY-1"}
		self.ctx.ensure_party = lambda spec, ref: "Cust"
		with mock.patch("quickbooks_connector.qb_entity_map.is_own_push", return_value=False), \
			mock.patch.object(qb_payments, "linked_payment", return_value=None), \
			mock.patch.object(qb_payments, "desired_allocations", return_value={}), \
			mock.patch.object(qb_refs, "pushed_from_erpnext", return_value=("Payment Entry", "ACC-PAY-1")), \
			mock.patch.object(qb_payments, "build_payment_entry") as build:
			qb_payments.apply_payment(self.ctx, "Payment", record)
		build.assert_not_called()
		self.assertEqual(self.ctx.note.call_args[0][0], "skipped")
