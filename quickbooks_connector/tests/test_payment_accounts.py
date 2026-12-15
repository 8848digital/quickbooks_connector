"""Money account of a pulled payment (qb_payment_accounts, gap audit G1).
Reads accounts of the test company; nothing is written."""

import unittest
from unittest import mock

import frappe

from quickbooks_connector import qb_payment_accounts as pa

COMPANY = "US Test Co"


def settings(links=(), default="Cash - UTC"):
	rows = [frappe._dict(erpnext_account=acc, qbo_account_id=qid) for acc, qid in links]
	return frappe._dict(account_links=rows, default_account=default)


class TestPaymentAccount(unittest.TestCase):
	def setUp(self):
		if not frappe.db.exists("Account", "Checking - UTC"):
			self.skipTest("test company accounts missing")
		patcher = mock.patch("quickbooks_connector.qb_entity_map.get", return_value=None)
		patcher.start()
		self.addCleanup(patcher.stop)

	def test_deposit_account_through_account_link(self):
		record = {"DepositToAccountRef": {"value": "35"}}
		self.assertEqual(pa.payment_account(settings([("Checking - UTC", "35")]), COMPANY, record, "USD"), "Checking - UTC")

	def test_bill_payment_card_account_by_name(self):
		record = {"PayType": "CreditCard", "CreditCardPayment": {"CCAccountRef": {"value": "41", "name": "Mastercard"}}}
		self.assertEqual(pa.payment_account(settings(), COMPANY, record, "USD"), "Mastercard - UTC")

	def test_bill_payment_check_account(self):
		record = {"PayType": "Check", "CheckPayment": {"BankAccountRef": {"value": "35", "name": "Checking"}}}
		self.assertEqual(pa.payment_account(settings(), COMPANY, record, "USD"), "Checking - UTC")

	def test_no_deposit_account_uses_default(self):
		self.assertEqual(pa.payment_account(settings(), COMPANY, {"TotalAmt": 10}, "USD"), "Cash - UTC")

	def test_link_to_a_non_money_account_is_ignored(self):
		record = {"DepositToAccountRef": {"value": "84"}}
		self.assertEqual(pa.payment_account(settings([("Debtors - UTC", "84")]), COMPANY, record, "USD"), "Cash - UTC")

	def test_foreign_bank_only_for_its_own_currency(self):
		record = {"DepositToAccountRef": {"value": "1150040000", "name": "EUR Petty Cash"}}
		self.assertEqual(pa.payment_account(settings(), COMPANY, record, "EUR"), "EUR Petty Cash - UTC")
		self.assertEqual(pa.payment_account(settings(), COMPANY, record, "USD"), "Cash - UTC")

	def test_no_default_account_throws(self):
		with self.assertRaises(frappe.ValidationError):
			pa.payment_account(settings(default=None), COMPANY, {}, "USD")
