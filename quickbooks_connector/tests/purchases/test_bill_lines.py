# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Bill / VendorCredit / Expense / PurchaseOrder lines are booked to the
ERPNext row's expense account (issue #75). QuickBooks is mocked."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.purchases import bill_lines as bill_lines

ACCOUNT_TYPES = {"Repairs - UTC": "Expense Account", "Cost of Goods Sold - UTC": "Cost of Goods Sold",
	"Stock Received But Not Billed - UTC": "Stock Received But Not Billed", "Stores - UTC": "Stock",
	"Asset Received But Not Billed - UTC": "Asset Received But Not Billed", "Office Equipment - UTC": "Fixed Asset",
	"Prepaid Expenses - UTC": None, "Inventory - UTC": None}
COMPANY = {"stock_received_but_not_billed": "Stock Received But Not Billed - UTC",
	"default_inventory_account": "Inventory - UTC", "asset_received_but_not_billed": "Asset Received But Not Billed - UTC"}
QBO_ACCOUNTS = {"Repairs - UTC": "90", "Cost of Goods Sold - UTC": "80", "Office Equipment - UTC": "95",
	"Prepaid Expenses - UTC": "96"}


def cached_value(doctype, name, field):
	"""Account types and the company's stock accounts."""
	return ACCOUNT_TYPES.get(name) if doctype == "Account" else COMPANY.get(field)


def row(account, item_code="Pump", **extra):
	"""A Purchase Invoice Item: 4 pumps at 10."""
	values = dict(item_code=item_code, item_name=item_code, description="Garden pump", qty=4, rate=10, amount=40,
		expense_account=account)
	values.update(extra)
	return frappe._dict(values)


class TestRowAccount(unittest.TestCase):
	def setUp(self):
		"""QuickBooks item Pump (id 11) books to account 80; Fountain can't be bought."""
		self.item_ids = {"Pump": "11", "Fountain": None}
		patches = [
			mock.patch("quickbooks_connector.purchases.bill_lines._purchase_item_id", side_effect=lambda r: self.item_ids.get(r.item_code)),
			mock.patch("quickbooks_connector.purchases.bill_lines._qbo_item_expense_account", side_effect=lambda item_id: {"11": "80"}.get(item_id)),
			mock.patch.object(frappe, "get_cached_value", side_effect=cached_value),
			mock.patch("quickbooks_connector.masters.accounts.qbo_account_for",
				side_effect=lambda a, s, account, create=False: {"Id": QBO_ACCOUNTS[account]}),
		]
		for p in patches:
			p.start()
			self.addCleanup(p.stop)
		self.settings = SimpleNamespace(company="US Test Co")

	def line(self, r):
		return bill_lines._purchase_row_line(r, "7", None, 40, "Pump: Garden pump", SimpleNamespace(), self.settings)

	def test_same_account_keeps_the_item_line(self):
		line = self.line(row("Cost of Goods Sold - UTC"))
		self.assertEqual(line["DetailType"], "ItemBasedExpenseLineDetail")
		self.assertEqual(line["ItemBasedExpenseLineDetail"]["ItemRef"], {"value": "11"})
		self.assertEqual(line["Description"], "Pump: Garden pump")

	def test_other_account_gives_an_account_line_on_the_row_account(self):
		line = self.line(row("Repairs - UTC"))
		self.assertEqual(line["DetailType"], "AccountBasedExpenseLineDetail")
		self.assertEqual(line["AccountBasedExpenseLineDetail"]["AccountRef"], {"value": "90"})
		self.assertEqual((line["Amount"], line["Description"]), (40, "Pump: Garden pump (4 x 10.00)"))

	def test_item_quickbooks_cant_buy_goes_on_the_row_account(self):
		line = self.line(row("Repairs - UTC", item_code="Fountain"))
		self.assertEqual(line["AccountBasedExpenseLineDetail"]["AccountRef"], {"value": "90"})
		self.assertEqual(line["Description"], "Pump: Garden pump")  # no item line was replaced

	def test_stock_and_clearing_rows_are_sent_as_before(self):
		for account in ("Stock Received But Not Billed - UTC", "Stores - UTC", "Asset Received But Not Billed - UTC",
				"Inventory - UTC"):
			with self.subTest(account=account):
				line = self.line(row(account))
				self.assertEqual(line["DetailType"], "ItemBasedExpenseLineDetail")  # the item line, as before
				self.assertEqual(line["ItemBasedExpenseLineDetail"]["ItemRef"], {"value": "11"})
				line = self.line(row(account, item_code="Fountain"))
				self.assertEqual(line["AccountBasedExpenseLineDetail"]["AccountRef"], {"value": "7"})  # the default

	def test_fixed_asset_row_goes_on_the_asset_account(self):
		line = self.line(row("Office Equipment - UTC", item_code="Laptop", item_name="Laptop", description="14 inch",
			qty=1, rate=900))
		self.assertEqual(line["DetailType"], "AccountBasedExpenseLineDetail")
		self.assertEqual(line["AccountBasedExpenseLineDetail"]["AccountRef"], {"value": "95"})
		line = self.line(row("Office Equipment - UTC"))  # an item QuickBooks books to Cost of Goods Sold
		self.assertEqual((line["AccountBasedExpenseLineDetail"]["AccountRef"], line["Description"]),
			({"value": "95"}, "Pump: Garden pump (4 x 10.00)"))

	def test_prepaid_row_goes_on_the_prepaid_account(self):
		line = self.line(row("Prepaid Expenses - UTC"))
		self.assertEqual(line["AccountBasedExpenseLineDetail"]["AccountRef"], {"value": "96"})

	def test_row_without_account_keeps_todays_line(self):
		line = self.line(row(None, item_code="Fountain"))
		self.assertEqual(line["AccountBasedExpenseLineDetail"]["AccountRef"], {"value": "7"})

	def test_description_without_repeating_the_name(self):
		self.assertEqual(bill_lines._row_line_description(row("Repairs - UTC", description="<p>Pump</p>")), "Pump (4 x 10.00)")
		self.assertEqual(bill_lines._row_line_description(row("Repairs - UTC", qty=2.5, rate=3)), "Pump: Garden pump (2.5 x 3.00)")


class TestItemAccountLookup(unittest.TestCase):
	def setUp(self):
		frappe.local.qb_purchasable_items = {}
		self.addCleanup(setattr, frappe.local, "qb_purchasable_items", {})

	def test_expense_account_of_the_item_is_read_once(self):
		fake = mock.MagicMock()
		fake.make_request.return_value = {"Item": {"Id": "11", "ExpenseAccountRef": {"value": "80"}}}
		with mock.patch("quickbooks_connector.core.client.QuickBooksAPI", return_value=fake):
			self.assertEqual(bill_lines._qbo_item_expense_account("11"), "80")
			self.assertEqual(bill_lines._qbo_item_expense_account("11"), "80")
		fake.make_request.assert_called_once()

	def test_sales_only_item_has_none(self):
		fake = mock.MagicMock()
		fake.make_request.return_value = {"Item": {"Id": "4"}}
		with mock.patch("quickbooks_connector.core.client.QuickBooksAPI", return_value=fake):
			self.assertIsNone(bill_lines._qbo_item_expense_account("4"))
