# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Transfers both ways: Internal Transfer push, Transfer / CreditCardPayment pull (step 4.2, 4.5)."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.payments import bank_transfers as bt
from quickbooks_connector.payments import push as pp
from quickbooks_connector.payments import transfer_push as tp
from quickbooks_connector.tests.payments.test_push import FakePE, make_pe

ACCOUNTS = {
	"Checking - UTC": {"Id": "35", "AccountType": "Bank"},
	"Savings - UTC": {"Id": "36", "AccountType": "Bank"},
	"EUR Petty Cash - UTC": {"Id": "1150040000", "AccountType": "Bank"},
}
ERP_ACCOUNTS = {
	"Checking - UTC": ("Bank", "USD"), "Savings - UTC": ("Bank", "USD"), "Visa - UTC": ("Bank", "USD"),
	"EUR Petty Cash - UTC": ("Bank", "EUR"), "Sales Tax Payable - UTC": ("Tax", "USD"),
}


class TransferAPI:
	"""POST transfer returns the payload with an Id; can refuse like QuickBooks."""

	def __init__(self, refuse=None):
		self.posts = []
		self.refuse = refuse

	def make_request(self, endpoint, method="GET", data=None, params=None, **kw):
		self.posts.append((endpoint, data))
		if self.refuse:
			raise frappe.ValidationError(self.refuse)
		return {"Transfer": {**data, "Id": "958", "SyncToken": "0"}}


def transfer_pe(**overrides):
	values = dict(payment_type="Internal Transfer", party_type=None, party=None, paid_from="Checking - UTC",
		paid_to="Savings - UTC", paid_amount=25, received_amount=25)
	values.update(overrides)
	return make_pe(**values)


class PushBase(unittest.TestCase):
	def setUp(self):
		patches = [
			mock.patch("quickbooks_connector.masters.accounts.qbo_account_for", side_effect=lambda api, s, acc, create=False: ACCOUNTS[acc]),
			mock.patch.object(pp, "main_row", return_value=None),
			mock.patch.object(pp.qb_entity_map, "record"),
			mock.patch.object(frappe.db, "set_value"),
			mock.patch.object(frappe, "get_cached_value", return_value="USD"),
			mock.patch("quickbooks_connector.core.sync_log.log_action"),
			mock.patch("quickbooks_connector.core.push_registry.remember_pending", return_value=None),
			mock.patch("quickbooks_connector.core.push_registry.remember", return_value=True),
		]
		self.mocks = {p.attribute: p.start() for p in patches}
		for p in patches:
			self.addCleanup(p.stop)
		self.settings = SimpleNamespace(company="US Test Co", is_connected=1)


class TestTransferPush(PushBase):
	def test_same_currency_transfer(self):
		api = TransferAPI()
		result = tp.push_transfer(transfer_pe(), api, self.settings)
		endpoint, payload = api.posts[0]
		self.assertEqual(endpoint, "transfer")
		self.assertEqual(payload["FromAccountRef"], {"value": "35"})
		self.assertEqual(payload["ToAccountRef"], {"value": "36"})
		self.assertEqual(payload["Amount"], 25)
		self.assertNotIn("CurrencyRef", payload)
		self.assertEqual(result["qb_id"], "958")
		self.mocks["record"].assert_called_once_with("Payment Entry", "ACC-PAY-2026-00101", "Transfer", mock.ANY, "Push",
			origin="ERPNext", role="Main")
		self.assertEqual(self.mocks["set_value"].call_args.args[2]["quickbooks_id"], "958")

	def test_usd_to_eur_sends_eur_amount_and_rate(self):
		pe = transfer_pe(paid_to="EUR Petty Cash - UTC", paid_to_account_currency="EUR", paid_amount=110,
			received_amount=100, target_exchange_rate=1.1)
		self.assertEqual(tp.amount_fields(pe), {"Amount": 100, "CurrencyRef": {"value": "EUR"}, "ExchangeRate": 1.1})

	def test_eur_to_usd_sends_eur_amount_and_rate(self):
		pe = transfer_pe(paid_from="EUR Petty Cash - UTC", paid_from_account_currency="EUR", paid_amount=100,
			received_amount=110, source_exchange_rate=1.1)
		self.assertEqual(tp.amount_fields(pe), {"Amount": 100, "CurrencyRef": {"value": "EUR"}, "ExchangeRate": 1.1})

	def test_refused_currency_says_use_a_journal_entry(self):
		pe = transfer_pe(paid_to="EUR Petty Cash - UTC", paid_to_account_currency="EUR", target_exchange_rate=1.1)
		api = TransferAPI(refuse="QuickBooks error 6000: You can only use one foreign currency per transaction.")
		with self.assertRaises(frappe.ValidationError) as cm:
			tp.push_transfer(pe, api, self.settings)
		self.assertIn("use a Journal Entry", str(cm.exception))

	def test_already_pushed_is_skipped(self):
		self.mocks["main_row"].return_value = SimpleNamespace(qbo_entity="Transfer", qbo_id="958", status="Linked")
		api = TransferAPI()
		self.assertEqual(tp.push_transfer(transfer_pe(), api, self.settings)["status"], "skipped")
		self.assertEqual(api.posts, [])

	def test_internal_transfer_is_no_longer_not_supported(self):
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=self.settings), \
			mock.patch("quickbooks_connector.core.client.QuickBooksAPI", return_value=TransferAPI()), \
			mock.patch("quickbooks_connector.core.issues.record_failure") as record_failure, \
			mock.patch("quickbooks_connector.core.issues.resolve"):
			result = pp.push(transfer_pe())
		self.assertEqual(result["entity"], "Transfer")
		record_failure.assert_not_called()


class TestTransferCancel(unittest.TestCase):
	def test_cancel_deletes_the_transfer_from_the_quickbooks_id(self):
		pe = transfer_pe(quickbooks_id="958", quickbooks_entity="Transfer")
		with mock.patch("quickbooks_connector.core.push_lock.hold"), \
			mock.patch.object(pp.qb_entity_map, "rows_for_document", return_value=[]), \
			mock.patch.object(pp.qb_entity_map, "set_status"), \
			mock.patch.object(pp, "_remove", return_value="deleted") as remove, \
			mock.patch.object(pp.qb_issues, "resolve"), mock.patch.object(frappe.db, "set_value"):
			done = pp.remove_from_quickbooks(pe, api=object())
		remove.assert_called_once_with(mock.ANY, pe, "Transfer", "958", "Main")
		self.assertEqual(done, [("Transfer", "958", "deleted")])


class TestTransferPull(unittest.TestCase):
	def setUp(self):
		def cached(doctype, name, field):
			if doctype == "Company":
				return "USD" if field == "default_currency" else "Main - UTC"
			if isinstance(field, list):
				return ERP_ACCOUNTS.get(name)
			return {"account_currency": ERP_ACCOUNTS.get(name, (None, "USD"))[1]}.get(field)

		self.ctx = SimpleNamespace(company="US Test Co", note=mock.Mock())
		patches = [
			mock.patch.object(frappe, "get_cached_value", side_effect=cached),
			mock.patch.object(bt.bj, "account_for", side_effect=lambda ctx, ref, cur, *a: ref["erp"]),
		]
		for p in patches:
			p.start()
			self.addCleanup(p.stop)

	def test_money_accounts_in_one_currency_are_an_internal_transfer(self):
		self.assertTrue(bt.is_internal_transfer("Checking - UTC", "Savings - UTC"))
		self.assertTrue(bt.is_internal_transfer("Checking - UTC", "Visa - UTC"))
		self.assertFalse(bt.is_internal_transfer("Checking - UTC", "Sales Tax Payable - UTC"))
		self.assertFalse(bt.is_internal_transfer("Checking - UTC", "EUR Petty Cash - UTC"))

	def test_transfer_to_bank_becomes_payment_entry(self):
		record = {"Id": "958", "SyncToken": "0", "TxnDate": "2026-12-16", "Amount": 25}
		with mock.patch.object(bt, "internal_transfer", return_value="PE") as it, mock.patch.object(bt.bj, "build") as build:
			result = bt.draft(self.ctx, "Transfer", record, {"erp": "Checking - UTC"}, {"erp": "Savings - UTC"}, "transfer",
				("Payment Entry", "ACC-PAY-1"))
		self.assertEqual(result, "PE")
		self.assertEqual(it.call_args.args[3:5], ("Checking - UTC", "Savings - UTC"))
		self.assertEqual(it.call_args.args[6], "ACC-PAY-1")
		build.assert_not_called()

	def test_transfer_to_tax_liability_becomes_journal(self):
		record = {"Id": "123", "SyncToken": "0", "TxnDate": "2026-11-30", "Amount": 38.4}
		with mock.patch.object(bt.bj, "build", return_value="JE") as build:
			result = bt.draft(self.ctx, "Transfer", record, {"erp": "Checking - UTC"}, {"erp": "Sales Tax Payable - UTC"},
				"transfer", ("Payment Entry", "ACC-PAY-1"))
		self.assertEqual(result, "JE")
		lines = build.call_args.args[3](self.ctx, record, "USD")
		self.assertEqual(lines, [("Sales Tax Payable - UTC", 38.4, 0, None, None), ("Checking - UTC", 0, 38.4, None, None)])
		self.assertIsNone(build.call_args.kwargs["amended_from"])  # it replaces a Payment Entry, not a journal

	def test_credit_card_payment_goes_bank_to_card(self):
		record = {"Id": "7", "BankAccountRef": {"value": "35"}, "CreditCardAccountRef": {"value": "42"}, "Amount": 50}
		with mock.patch.object(bt.bj, "apply") as apply, mock.patch.object(bt, "draft") as draft:
			bt.apply_card_payment(self.ctx, record)
			apply.call_args.args[3](None)
		self.assertEqual(apply.call_args.args[1], "CreditCardPayment")
		self.assertEqual(draft.call_args.args[3:5], ({"value": "35"}, {"value": "42"}))

	def test_missing_account_reference_fails_clearly(self):
		with self.assertRaises(frappe.ValidationError) as cm:
			bt.apply_transfer(self.ctx, {"Id": "9", "FromAccountRef": {"value": "35"}})
		self.assertIn("Missing account", str(cm.exception))


class TestCardPaymentResponseKey(unittest.TestCase):
	def test_records_come_back_as_credit_card_payment_txn(self):
		from quickbooks_connector.pull import fetch as pull_fetch

		block = {"CreditCardPaymentTxn": [{"Id": "982"}], "maxResults": 1}
		self.assertEqual(pull_fetch.records_of(block, "CreditCardPayment"), [{"Id": "982"}])
		self.assertEqual(pull_fetch.records_of({"Transfer": [{"Id": "1"}]}, "Transfer"), [{"Id": "1"}])
		self.assertEqual(pull_fetch.records_of({}, "Deposit"), [])

	def test_fetch_one_reads_the_txn_key(self):
		from quickbooks_connector.pull import fetch as pull_fetch

		api = mock.Mock()
		api.make_request.return_value = {"CreditCardPaymentTxn": {"Id": "982"}, "time": "x"}
		self.assertEqual(pull_fetch.fetch_one(api, "CreditCardPayment", "982"), {"Id": "982"})
		self.assertEqual(api.make_request.call_args.args[0], "creditcardpayment/982")


class TestBankRetry(unittest.TestCase):
	def _retry(self, record, operation="Create / Update"):
		from quickbooks_connector.core import issues as qb_issues

		ctx = mock.MagicMock(failed=[])
		ctx.run_in_savepoint.side_effect = lambda e, r, fn, operation=None: fn()
		issue = frappe._dict(qbo_entity="Deposit", qbo_id="5", qbo_doc_number=None, operation=operation, name="QBI-1")
		with mock.patch("quickbooks_connector.pull.fetch.fetch_one", return_value=record), \
			mock.patch("quickbooks_connector.journals.bank_journals.cancel_deleted", return_value=True) as cancel, \
			mock.patch.object(qb_issues, "resolve"):
			qb_issues._retry_bank_pull(ctx, issue)
		return ctx, cancel

	def test_retry_pulls_the_record_again(self):
		ctx, cancel = self._retry({"Id": "5"})
		ctx.process.assert_called_once_with("Deposit", {"Id": "5"})
		cancel.assert_not_called()

	def test_retry_of_a_deleted_record_cancels_its_document(self):
		ctx, cancel = self._retry(None)
		cancel.assert_called_once()
		ctx.process.assert_not_called()


REPORT = {"Rows": {"Row": [
	{"ColData": [{"value": "2026-09-17"}, {"value": "Sales Tax Payment", "id": "123"}]},
	{"ColData": [{"value": "2026-09-17"}, {"value": "Transfer", "id": "958"}]},
	{"Rows": {"Row": [{"ColData": [{"value": "2026-09-17"}, {"value": "Sales Tax Payment", "id": "124"}]},
		{"ColData": [{"value": "2026-09-18"}, {"value": "Sales Tax Payment", "id": "123"}]}]}},
]}}


class TestSalesTaxPayments(unittest.TestCase):
	def test_report_ids_of_one_type_with_sections(self):
		self.assertEqual(bt.report_ids(REPORT["Rows"], "Sales Tax Payment"), ["123", "124"])

	def test_sales_tax_payments_are_fetched_and_marked(self):
		import datetime

		api = mock.Mock()
		api.make_request.return_value = REPORT
		with mock.patch("quickbooks_connector.pull.fetch.fetch_one", side_effect=lambda a, e, i: {"Id": i, "Amount": 38.4}):
			found = bt.sales_tax_payments(api, datetime.datetime(2026, 12, 1, 10, 0))
		self.assertEqual([(r["Id"], r["_qb_txn_type"]) for r in found], [("123", "Sales Tax Payment"), ("124", "Sales Tax Payment")])
		params = api.make_request.call_args.kwargs["params"]
		self.assertEqual((api.make_request.call_args.args[0], params["start_moddate"]), ("reports/TransactionList", "2026-12-01"))

	def test_fetch_changed_adds_them_to_transfers_once(self):
		from quickbooks_connector.pull import fetch as pull_fetch

		ctx = SimpleNamespace(api=mock.Mock())
		with mock.patch("quickbooks_connector.pull.fetch.query_changed", return_value=iter([{"Id": "958"}, {"Id": "123"}])), \
			mock.patch.object(bt, "sales_tax_payments", return_value=[{"Id": "123"}, {"Id": "124"}]):
			self.assertEqual([r["Id"] for r in pull_fetch.fetch_changed(ctx, "Transfer", None)], ["958", "123", "124"])

	def test_report_failure_does_not_stop_the_pull(self):
		from quickbooks_connector.pull import fetch as pull_fetch

		ctx = SimpleNamespace(api=mock.Mock())
		with mock.patch("quickbooks_connector.pull.fetch.query_changed", return_value=iter([{"Id": "958"}])), \
			mock.patch.object(bt, "sales_tax_payments", side_effect=frappe.ValidationError("report down")), \
			mock.patch("quickbooks_connector.core.sync_log.log_action") as log:
			self.assertEqual([r["Id"] for r in pull_fetch.fetch_changed(ctx, "Transfer", None)], ["958"])
		log.assert_called_once()

	def test_journal_remark_says_sales_tax_payment(self):
		with mock.patch.object(bt.bj, "apply") as apply:
			bt.apply_transfer(SimpleNamespace(), {"Id": "123", "FromAccountRef": {"value": "35"}, "ToAccountRef": {"value": "89"},
				"_qb_txn_type": "Sales Tax Payment"})
		self.assertEqual(apply.call_args.args[4], "sales tax payment")
