"""Money account of a pulled payment (qb_payment_accounts, gap audit G1).
Reads accounts of the test company; nothing is written."""

import unittest
from unittest import mock

import frappe

from quickbooks_connector.core import issues as qb_issues
from quickbooks_connector.payments import accounts as pa

COMPANY = "US Test Co"


def settings(links=()):
	rows = [frappe._dict(erpnext_account=acc, qbo_account_id=qid) for acc, qid in links]
	return frappe._dict(account_links=rows, company=COMPANY)


def context(links=(), accounts=None, undeposited=None):
	"""A pull context: QuickBooks accounts by id and the Undeposited Funds query result."""
	ctx = mock.MagicMock()
	ctx.settings, ctx.company = settings(links), COMPANY
	ctx.__dict__["_qbo_accounts"] = dict(accounts or {})
	rows = [undeposited] if undeposited else []
	ctx.api.make_request.return_value = {"QueryResponse": {"Account": rows}}
	return ctx


class TestPaymentAccount(unittest.TestCase):
	def setUp(self):
		if not frappe.db.exists("Account", "Checking - UTC"):
			self.skipTest("test company accounts missing")
		for target in ("quickbooks_connector.core.entity_map.get", "quickbooks_connector.core.entity_map.record"):
			patcher = mock.patch(target, return_value=None)
			self.addCleanup(patcher.stop)
			setattr(self, target.rsplit(".", 1)[1], patcher.start())

	def test_deposit_account_through_account_link(self):
		record = {"DepositToAccountRef": {"value": "35"}}
		self.assertEqual(pa.payment_account(context([("Checking - UTC", "35")]), COMPANY, record, "USD"), "Checking - UTC")

	def test_bill_payment_card_account_by_name(self):
		record = {"PayType": "CreditCard", "CreditCardPayment": {"CCAccountRef": {"value": "41", "name": "Mastercard"}}}
		self.assertEqual(pa.payment_account(context(), COMPANY, record, "USD"), "Mastercard - UTC")

	def test_bill_payment_check_account(self):
		record = {"PayType": "Check", "CheckPayment": {"BankAccountRef": {"value": "35", "name": "Checking"}}}
		self.assertEqual(pa.payment_account(context(), COMPANY, record, "USD"), "Checking - UTC")

	def test_no_deposit_account_uses_linked_undeposited_funds(self):
		ctx = context([("Cash - UTC", "4")], undeposited={"Id": "4", "Name": "Undeposited Funds"})
		self.assertEqual(pa.payment_account(ctx, COMPANY, {"TotalAmt": 10}, "USD"), "Cash - UTC")
		self.assertIn("UndepositedFunds", str(ctx.api.make_request.call_args))

	def test_unlinked_account_is_created_and_linked(self):
		record = {"_entity": "Payment", "Id": "9", "DepositToAccountRef": {"value": "9036", "name": "QB Test Brokerage"}}
		ctx = context(accounts={"9036": {"Id": "9036", "Name": "QB Test Brokerage", "AccountType": "Bank"}})
		with mock.patch("quickbooks_connector.masters.accounts.ensure_account", return_value="Checking - UTC") as ensure:
			self.assertEqual(pa.payment_account(ctx, COMPANY, record, "USD"), "Checking - UTC")
		ensure.assert_called_once()
		self.record.assert_called_once_with("Account", "Checking - UTC", "Account", "9036", "Pull", origin="QuickBooks")

	def test_created_account_that_cannot_take_payments_fails(self):
		record = {"_entity": "Payment", "Id": "9", "DepositToAccountRef": {"value": "84", "name": "Debtors"}}
		ctx = context([("Debtors - UTC", "84")], accounts={"84": {"Id": "84", "Name": "Debtors"}})
		with mock.patch("quickbooks_connector.masters.accounts.ensure_account", return_value="Debtors - UTC"), \
			self.assertRaises(frappe.ValidationError) as raised:
			pa.payment_account(ctx, COMPANY, record, "USD")
		self.record.assert_not_called()
		self.assertIn("Debtors", str(raised.exception))
		self.assertEqual(qb_issues.classify(str(raised.exception))[1], "Missing Mapping")

	def test_create_failure_fails_with_missing_mapping(self):
		record = {"_entity": "BillPayment", "Id": "7", "CheckPayment": {"BankAccountRef": {"value": "77", "name": "New Bank"}}}
		ctx = context(accounts={"77": {"Id": "77", "Name": "New Bank", "AccountType": "Bank"}})
		with mock.patch("quickbooks_connector.masters.accounts.ensure_account", side_effect=frappe.ValidationError("no parent")), \
			self.assertRaises(frappe.ValidationError) as raised:
			pa.payment_account(ctx, COMPANY, record, "USD")
		message = str(raised.exception)
		self.assertIn("New Bank", message)
		self.assertIn("no parent", message)
		self.assertEqual(qb_issues.classify(message)[1], "Missing Mapping")

	def test_foreign_bank_only_for_its_own_currency(self):
		record = {"DepositToAccountRef": {"value": "1150040000", "name": "EUR Petty Cash"}}
		self.assertEqual(pa.payment_account(context(), COMPANY, record, "EUR"), "EUR Petty Cash - UTC")

	def test_dry_run_plans_the_account_without_creating_it(self):
		record = {"DepositToAccountRef": {"value": "9036", "name": "QB Test Brokerage"}}
		ctx = context(accounts={"9036": {"Id": "9036", "Name": "QB Test Brokerage", "AccountType": "Bank"}})
		with mock.patch("quickbooks_connector.masters.accounts.ensure_account") as ensure:
			found = pa.resolve(ctx, COMPANY, record, "USD", create=False)
		ensure.assert_not_called()
		self.assertEqual((found.source, found.account, found.ref["value"]), ("create", "QB Test Brokerage (new, Bank)", "9036"))


	def test_non_money_quickbooks_type_fails_without_creating(self):
		record = {"_entity": "Payment", "Id": "755", "DepositToAccountRef": {"value": "9037", "name": "QB Test Prepaid"}}
		ctx = context(accounts={"9037": {"Id": "9037", "Name": "QB Test Prepaid", "AccountType": "Other Current Asset"}})
		with mock.patch("quickbooks_connector.masters.accounts.ensure_account") as ensure:
			found = pa.resolve(ctx, COMPANY, record, "USD", create=False)
			self.assertEqual(found.source, "failed")
			self.assertIn("Other Current Asset", found.error)
			with self.assertRaises(frappe.ValidationError) as raised:
				pa.payment_account(ctx, COMPANY, record, "USD")
		ensure.assert_not_called()
		message = str(raised.exception)
		self.assertIn("change the payment's Deposit to", message)
		self.assertEqual(qb_issues.classify(message)[1], "Missing Mapping")

	def test_same_name_non_money_account_fails_in_dry_run(self):
		record = {"DepositToAccountRef": {"value": "84", "name": "Debtors"}}
		ctx = context(accounts={"84": {"Id": "84", "Name": "Debtors", "AccountType": "Bank"}})
		found = pa.resolve(ctx, COMPANY, record, "USD", create=False)
		self.assertEqual(found.source, "failed")
		self.assertIn("Debtors - UTC", found.error)


class TestAccountTypeFromQuickBooks(unittest.TestCase):
	"""Undeposited Funds becomes a Cash account, a card a Bank ledger under liabilities."""

	def test_types(self):
		from quickbooks_connector.masters import accounts as qb_accounts

		self.assertEqual(qb_accounts.SUBTYPE_ACCOUNT_TYPE["UndepositedFunds"], "Cash")
		self.assertEqual(qb_accounts.DEFAULTS["Credit Card"], ("Current Liabilities", "Bank"))
		self.assertEqual(qb_accounts.DEFAULTS["Bank"], ("Bank Accounts", "Bank"))


class TestSplitDefaultAccountPatch(unittest.TestCase):
	"""The old Default Account value goes into both new settings, only where empty."""

	def test_copies_into_empty_income_account_only(self):
		from quickbooks_connector.patches import split_default_account as patch

		rows = [frappe._dict(name="S1", default_account="Sales - X")]
		with mock.patch.object(frappe.db, "has_column", return_value=True), \
			mock.patch.object(frappe.db, "sql", return_value=rows), \
			mock.patch.object(frappe.db, "get_value", return_value=None), \
			mock.patch.object(frappe.db, "set_value") as set_value:
			patch.execute()
		set_value.assert_called_once_with(patch.DOCTYPE, "S1", {"default_income_account": "Sales - X"}, update_modified=False)
		with mock.patch.object(frappe.db, "has_column", return_value=True), \
			mock.patch.object(frappe.db, "sql", return_value=rows), \
			mock.patch.object(frappe.db, "get_value", return_value="Sales - Y"), \
			mock.patch.object(frappe.db, "set_value") as set_value:
			patch.execute()
		set_value.assert_not_called()
