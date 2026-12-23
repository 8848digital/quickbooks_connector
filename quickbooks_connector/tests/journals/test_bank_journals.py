# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""QuickBooks bank records pulled as Journal Entries (qb_bank_journals):
Deposit rows, and create / memo-only / amend / delete. Database mocked."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.journals import bank_journals as bj

ACCOUNTS = {"35": "Checking - UTC", "36": "Savings - UTC", "34": "Opening Balance Equity - UTC", "79": "Sales - UTC"}


def deposit(**kw):
	record = {"Id": "121", "SyncToken": "0", "TxnDate": "2026-10-31", "TotalAmt": 868.15,
		"DepositToAccountRef": {"value": "35"}, "CashBack": {"AccountRef": {"value": "36"}, "Amount": 200},
		"Line": [{"Amount": 1000, "LinkedTxn": [{"TxnId": "97", "TxnType": "Payment"}]},
			{"Amount": 68.15, "LinkedTxn": [{"TxnId": "38", "TxnType": "SalesReceipt"}]}]}
	record.update(kw)
	return record


class TestDepositLines(unittest.TestCase):
	def setUp(self):
		patches = [
			mock.patch.object(bj, "account_for", side_effect=lambda ctx, ref, cur, pt=None, p=None: ACCOUNTS[ref["value"]]),
			mock.patch.object(bj, "undeposited_account", return_value="Cash - UTC"),
			mock.patch.object(bj, "party_of", return_value=(None, None)),
			mock.patch.object(frappe, "get_cached_value", return_value="Income Account"),
		]
		for p in patches:
			p.start()
			self.addCleanup(p.stop)

	def test_payments_come_out_of_undeposited_funds_cash_back_to_savings(self):
		rows = bj.deposit_lines(None, deposit(), "USD")
		self.assertEqual(rows, [("Checking - UTC", 868.15, 0, None, None), ("Savings - UTC", 200, 0, None, None),
			("Cash - UTC", 0, 1068.15, None, None)])
		self.assertAlmostEqual(sum(r[1] for r in rows), sum(r[2] for r in rows))

	def test_other_funds_line_credits_its_own_account(self):
		record = deposit(TotalAmt=5000, CashBack=None, Line=[{"Amount": 5000, "DetailType": "DepositLineDetail",
			"DepositLineDetail": {"AccountRef": {"value": "34"}}}])
		self.assertEqual(bj.deposit_lines(None, record, "USD"),
			[("Checking - UTC", 5000, 0, None, None), ("Opening Balance Equity - UTC", 0, 5000, None, None)])

	def test_negative_other_funds_line_is_a_debit(self):
		record = deposit(TotalAmt=90, CashBack=None, Line=[
			{"Amount": 100, "DepositLineDetail": {"AccountRef": {"value": "79"}}},
			{"Amount": -10, "DepositLineDetail": {"AccountRef": {"value": "34"}}}])
		self.assertIn(("Opening Balance Equity - UTC", 10, 0, None, None), bj.deposit_lines(None, record, "USD"))

	def test_line_without_account_is_missing_mapping(self):
		with self.assertRaises(frappe.ValidationError) as e:
			bj.deposit_lines(None, deposit(CashBack=None, Line=[{"Amount": 5, "DepositLineDetail": {}}]), "USD")
		self.assertIn("Missing account", str(e.exception))


class TestApply(unittest.TestCase):
	def setUp(self):
		self.ctx = SimpleNamespace(note=mock.Mock(), company="US Test Co")
		patches = [
			mock.patch.object(bj, "own_record", return_value=None),
			mock.patch.object(bj, "submit"),
			mock.patch.object(bj, "cancel"),
		]
		self.mocks = {p.attribute: p.start() for p in patches}
		for p in patches:
			self.addCleanup(p.stop)

	def _candidate(self, fp):
		doc = mock.MagicMock(doctype="Journal Entry")
		doc.get.return_value = "QuickBooks deposit 121 · new memo"
		return doc

	def test_new_record_is_created(self):
		make = mock.Mock(return_value=self._candidate(1))
		with mock.patch.object(bj, "linked", return_value=None):
			bj.apply(self.ctx, "Deposit", deposit(), make, "deposit")
		make.assert_called_once_with(None)
		self.mocks["submit"].assert_called_once()
		self.assertEqual(self.ctx.note.call_args[0][0], "created")

	def test_memo_only_change_updates_in_place(self):
		doc = mock.MagicMock()
		with mock.patch.object(bj, "linked", return_value=("Journal Entry", "ACC-JV-1", 1)), \
			mock.patch.object(frappe.db, "get_value", return_value="0"), mock.patch.object(frappe, "get_doc", return_value=doc), \
			mock.patch.object(bj, "fingerprint", return_value=("same",)):
			bj.apply(self.ctx, "Deposit", deposit(SyncToken="1", PrivateNote="new memo"), lambda prev: self._candidate(1), "deposit")
		doc.db_set.assert_called_once_with({"quickbooks_sync_token": "1", "user_remark": "QuickBooks deposit 121 · new memo"})
		self.mocks["cancel"].assert_not_called()

	def test_financial_change_cancels_and_amends(self):
		doc = mock.MagicMock()
		with mock.patch.object(bj, "linked", return_value=("Journal Entry", "ACC-JV-1", 1)), \
			mock.patch.object(frappe.db, "get_value", return_value="0"), mock.patch.object(frappe, "get_doc", return_value=doc), \
			mock.patch.object(bj, "fingerprint", side_effect=[("old",), ("new",)]):
			make = mock.Mock(return_value=self._candidate(2))
			bj.apply(self.ctx, "Deposit", deposit(SyncToken="1", TotalAmt=900), make, "deposit")
		make.assert_called_once_with(("Journal Entry", "ACC-JV-1"))
		self.mocks["cancel"].assert_called_once_with(doc)
		self.mocks["submit"].assert_called_once()

	def test_same_token_is_skipped(self):
		with mock.patch.object(bj, "linked", return_value=("Journal Entry", "ACC-JV-1", 1)), mock.patch.object(frappe.db, "get_value", return_value="0"):
			bj.apply(self.ctx, "Deposit", deposit(), None, "deposit")
		self.assertEqual(self.ctx.note.call_args[0][3], "already in ERPNext")

	def test_deleted_record_cancels_the_journal(self):
		doc = mock.MagicMock()
		with mock.patch.object(bj, "linked", return_value=("Journal Entry", "ACC-JV-1", 1)), mock.patch.object(frappe, "get_doc", return_value=doc), \
			mock.patch("quickbooks_connector.core.entity_map.record"):
			self.assertTrue(bj.cancel_deleted(self.ctx, "Deposit", {"Id": "121"}))
		self.mocks["cancel"].assert_called_once_with(doc)


class TestAmends(unittest.TestCase):
	def test_amended_from_only_within_the_same_doctype(self):
		self.assertEqual(bj.amends(("Journal Entry", "ACC-JV-1"), "Journal Entry"), "ACC-JV-1")
		self.assertIsNone(bj.amends(("Payment Entry", "ACC-PAY-1"), "Journal Entry"))
		self.assertIsNone(bj.amends(None, "Journal Entry"))


class TestOwnRecord(unittest.TestCase):
	def test_record_pushed_from_a_payment_entry_is_not_pulled(self):
		row = SimpleNamespace(reference_doctype="Payment Entry", reference_name="ACC-PAY-1", origin="ERPNext")
		with mock.patch("quickbooks_connector.core.entity_map.get", return_value=row):
			self.assertIn("ACC-PAY-1", bj.own_record("Deposit", {"Id": "5"}))
