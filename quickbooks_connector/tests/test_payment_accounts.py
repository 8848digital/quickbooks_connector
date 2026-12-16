"""Money account of a pulled payment (qb_payment_accounts, gap audit G1).
Reads accounts of the test company; nothing is written."""

import unittest
from unittest import mock

import frappe

from quickbooks_connector import qb_payment_accounts as pa

COMPANY = "US Test Co"


def settings(links=(), default="Cash - UTC"):
	rows = [frappe._dict(erpnext_account=acc, qbo_account_id=qid) for acc, qid in links]
	return frappe._dict(account_links=rows, pulled_payment_fallback_account=default, company=COMPANY)


def context(links=(), default="Cash - UTC", accounts=None, undeposited=None):
	"""A pull context: QuickBooks accounts by id, Undeposited Funds query result, a partial() recorder."""
	ctx = mock.MagicMock()
	ctx.settings, ctx.company = settings(links, default), COMPANY
	ctx.__dict__["_qbo_accounts"] = dict(accounts or {})
	rows = [undeposited] if undeposited else []
	ctx.api.make_request.return_value = {"QueryResponse": {"Account": rows}}
	return ctx


class TestPaymentAccount(unittest.TestCase):
	def setUp(self):
		if not frappe.db.exists("Account", "Checking - UTC"):
			self.skipTest("test company accounts missing")
		for target in ("quickbooks_connector.qb_entity_map.get", "quickbooks_connector.qb_entity_map.record"):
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
		ctx = context([("Cash - UTC", "4")], default="Checking - UTC", undeposited={"Id": "4", "Name": "Undeposited Funds"})
		self.assertEqual(pa.payment_account(ctx, COMPANY, {"TotalAmt": 10}, "USD"), "Cash - UTC")
		self.assertIn("UndepositedFunds", str(ctx.api.make_request.call_args))
		ctx.partial.assert_not_called()

	def test_unlinked_account_is_created_and_linked(self):
		record = {"_entity": "Payment", "Id": "9", "DepositToAccountRef": {"value": "36", "name": "Savings"}}
		ctx = context(accounts={"36": {"Id": "36", "Name": "Savings", "AccountType": "Bank"}})
		with mock.patch("quickbooks_connector.qb_accounts.ensure_account", return_value="Checking - UTC") as ensure:
			self.assertEqual(pa.payment_account(ctx, COMPANY, record, "USD"), "Checking - UTC")
		ensure.assert_called_once()
		self.record.assert_called_once_with("Account", "Checking - UTC", "Account", "36", "Pull", origin="QuickBooks")
		ctx.partial.assert_not_called()

	def test_created_account_that_cannot_take_payments_falls_back_with_issue(self):
		record = {"_entity": "Payment", "Id": "9", "DepositToAccountRef": {"value": "84", "name": "Debtors"}}
		ctx = context([("Debtors - UTC", "84")], accounts={"84": {"Id": "84", "Name": "Debtors"}})
		with mock.patch("quickbooks_connector.qb_accounts.ensure_account", return_value="Debtors - UTC"):
			self.assertEqual(pa.payment_account(ctx, COMPANY, record, "USD"), "Cash - UTC")
		self.record.assert_not_called()
		ctx.partial.assert_called_once()
		args = ctx.partial.call_args[0]
		self.assertEqual((args[0].entity, args[4]), ("Payment", "Missing Mapping"))
		self.assertIn("Debtors", args[3])

	def test_create_failure_falls_back_with_issue(self):
		record = {"_entity": "BillPayment", "Id": "7", "CheckPayment": {"BankAccountRef": {"value": "77", "name": "New Bank"}}}
		ctx = context(accounts={"77": {"Id": "77", "Name": "New Bank", "AccountType": "Bank"}})
		with mock.patch("quickbooks_connector.qb_accounts.ensure_account", side_effect=frappe.ValidationError("no parent")):
			self.assertEqual(pa.payment_account(ctx, COMPANY, record, "USD"), "Cash - UTC")
		args = ctx.partial.call_args[0]
		self.assertEqual(args[0].entity, "BillPayment")
		self.assertIn("New Bank", args[3])
		self.assertIn("no parent", args[3])

	def test_foreign_bank_only_for_its_own_currency(self):
		record = {"DepositToAccountRef": {"value": "1150040000", "name": "EUR Petty Cash"}}
		self.assertEqual(pa.payment_account(context(), COMPANY, record, "EUR"), "EUR Petty Cash - UTC")

	def test_no_fallback_account_throws(self):
		record = {"DepositToAccountRef": {"value": "77"}}
		ctx = context(default=None)
		with mock.patch("quickbooks_connector.qb_accounts.qbo_account", side_effect=Exception("gone")), \
			self.assertRaises(frappe.ValidationError):
			pa.payment_account(ctx, COMPANY, record, "USD")

	def test_dry_run_plans_the_account_without_creating_it(self):
		record = {"DepositToAccountRef": {"value": "36", "name": "Savings"}}
		ctx = context(accounts={"36": {"Id": "36", "Name": "Savings", "AccountType": "Bank"}})
		with mock.patch("quickbooks_connector.qb_accounts.ensure_account") as ensure:
			found = pa.resolve(ctx, COMPANY, record, "USD", create=False)
		ensure.assert_not_called()
		self.assertEqual((found.source, found.account, found.ref["value"]), ("create", "Savings (new, Bank)", "36"))


class TestAccountTypeFromQuickBooks(unittest.TestCase):
	"""Undeposited Funds becomes a Cash account, a card a Bank ledger under liabilities."""

	def test_types(self):
		from quickbooks_connector import qb_accounts

		self.assertEqual(qb_accounts.SUBTYPE_ACCOUNT_TYPE["UndepositedFunds"], "Cash")
		self.assertEqual(qb_accounts.DEFAULTS["Credit Card"], ("Current Liabilities", "Bank"))
		self.assertEqual(qb_accounts.DEFAULTS["Bank"], ("Bank Accounts", "Bank"))


class TestSplitDefaultAccountPatch(unittest.TestCase):
	"""The old Default Account value goes into both new settings, only where empty."""

	def test_copies_into_empty_fields_only(self):
		from quickbooks_connector.patches import split_default_account as patch

		rows = [frappe._dict(name="S1", default_account="Cash - X")]
		current = frappe._dict(pulled_payment_fallback_account=None, default_income_account="Sales - X")
		with mock.patch.object(frappe.db, "has_column", return_value=True), \
			mock.patch.object(frappe.db, "sql", return_value=rows), \
			mock.patch.object(frappe.db, "get_value", return_value=current), \
			mock.patch.object(frappe.db, "set_value") as set_value:
			patch.execute()
		set_value.assert_called_once_with(patch.DOCTYPE, "S1", {"pulled_payment_fallback_account": "Cash - X"}, update_modified=False)
