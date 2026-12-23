# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Account check of reconcile.run (bank, cash and card balances)."""

import unittest
from types import SimpleNamespace
from unittest import mock

from quickbooks_connector.reports import account_balances as ra


class TestAccountCheck(unittest.TestCase):
	def _row(self, account, linked="Checking - UTC", gl=0):
		with mock.patch("quickbooks_connector.qb_payment_accounts.linked_account", return_value=linked), \
			mock.patch.object(ra, "gl_balance", return_value=gl), \
			mock.patch("frappe.get_cached_value", return_value="USD"):
			return ra.account_row(account, "US Test Co", SimpleNamespace())

	def test_equal_balances_match(self):
		row = self._row({"Id": "35", "Name": "Checking", "AccountType": "Bank", "CurrentBalance": 1268.2}, gl=1268.2)
		self.assertTrue(row["ok"])

	def test_card_debt_has_the_same_sign(self):
		row = self._row({"Id": "42", "Name": "Visa", "AccountType": "Credit Card", "CurrentBalance": -401.4}, "Visa - UTC", -401.4)
		self.assertTrue(row["ok"])

	def test_difference_and_unlinked_are_mismatches(self):
		self.assertEqual(self._row({"Id": "36", "Name": "Savings", "AccountType": "Bank", "CurrentBalance": 839}, gl=39)["diff"], 800)
		self.assertFalse(self._row({"Id": "9", "Name": "New", "AccountType": "Bank", "CurrentBalance": 0}, linked=None)["ok"])

	def test_only_money_accounts(self):
		api = mock.Mock()
		api.make_request.return_value = {"QueryResponse": {"Account": [
			{"Id": "4", "AccountType": "Other Current Asset", "AccountSubType": "UndepositedFunds"},
			{"Id": "5", "AccountType": "Other Current Asset", "AccountSubType": "Inventory"},
			{"Id": "35", "AccountType": "Bank"}]}}
		self.assertEqual([a["Id"] for a in ra.money_accounts(api)], ["4", "35"])
