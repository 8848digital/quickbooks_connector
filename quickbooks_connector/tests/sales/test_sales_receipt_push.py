# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Paid (POS) Sales Invoice → QuickBooks SalesReceipt (qb_sales_receipt_push,
api.create_qb_invoice_from_sales_invoice). QuickBooks and the database are
mocked; nothing is written."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.core import cancel as qb_cancel
from quickbooks_connector.sales import invoice_push as invoice_push
from quickbooks_connector.sales import manual as sales_manual
from quickbooks_connector.sales import invoice_hooks as qb_invoice_hooks
from quickbooks_connector.sales import sales_receipt_push as srp
from quickbooks_connector.tests.utils import Capture, make_si

M = "quickbooks_connector.sales.sales_receipt_push"
ACCOUNT_CURRENCY = {"Cash - TC": "USD", "Checking - TC": "USD", "Petty Cash EUR - TC": "EUR",
	"Bank GBP - TC": "GBP"}


def paid(account="Cash - TC", amount=120, mode="Cash"):
	"""A POS payment row."""
	return SimpleNamespace(account=account, amount=amount, mode_of_payment=mode)


def pos_si(**overrides):
	"""A paid (POS) Sales Invoice in USD for company "Test Co" (USD)."""
	values = dict(is_pos=1, company="Test Co", currency="USD", conversion_rate=1, outstanding_amount=0,
		write_off_amount=0, payments=[paid()], payment_terms_template="Net 30", grand_total=120)
	values.update(overrides)
	return make_si(rate=20, **values)


def cached_value(doctype, name, field):
	"""Company currency USD; account currencies from ACCOUNT_CURRENCY."""
	if doctype == "Company":
		return "USD"
	return ACCOUNT_CURRENCY.get(name)


class CheckBase(unittest.TestCase):
	def setUp(self):
		p = mock.patch("frappe.get_cached_value", side_effect=cached_value)
		p.start()
		self.addCleanup(p.stop)


class TestCheck(CheckBase):
	def assert_refused(self, si, text):
		with self.assertRaises(srp.NotSupported) as caught:
			srp.check(si)
		self.assertIn("Not supported yet", str(caught.exception))
		self.assertIn(text, str(caught.exception))

	def test_fully_paid_invoice_passes(self):
		srp.check(pos_si())
		self.assertEqual(srp.deposit_account(pos_si()), "Cash - TC")

	def test_return_is_refused(self):
		self.assert_refused(pos_si(is_return=1), "RefundReceipt")

	def test_part_paid_is_refused(self):
		self.assert_refused(pos_si(outstanding_amount=20), "not fully paid (outstanding 20.0)")

	def test_write_off_is_refused(self):
		self.assert_refused(pos_si(write_off_amount=1), "write-off")

	def test_no_payment_is_refused(self):
		self.assert_refused(pos_si(payments=[paid(amount=0)]), "without a payment")

	def test_two_accounts_are_refused(self):
		si = pos_si(payments=[paid(amount=100), paid("Checking - TC", 20, "Cheque")])
		self.assert_refused(si, "more than one account (Cash - TC, Checking - TC)")

	def test_two_rows_on_one_account_pass(self):
		srp.check(pos_si(payments=[paid(amount=100), paid(amount=20, mode="Cheque")]))

	def test_third_currency_is_refused(self):
		si = pos_si(currency="EUR", conversion_rate=1.1, payments=[paid("Bank GBP - TC")])
		self.assert_refused(si, "one foreign currency per transaction: use an account in USD or EUR")

	def test_foreign_invoice_into_same_currency_account_passes(self):
		srp.check(pos_si(currency="EUR", conversion_rate=1.1, payments=[paid("Petty Cash EUR - TC")]))

	def test_foreign_invoice_into_home_account_passes(self):
		srp.check(pos_si(currency="EUR", conversion_rate=1.1))

	def test_only_a_paid_non_return_is_a_sales_receipt(self):
		self.assertTrue(srp.is_sales_receipt(pos_si()))
		self.assertFalse(srp.is_sales_receipt(pos_si(is_pos=0)))
		self.assertFalse(srp.is_sales_receipt(pos_si(is_return=1)))


class TestPush(CheckBase):
	def setUp(self):
		super().setUp()
		for target, kw in (("quickbooks_connector.masters.accounts.qbo_account_for", {"return_value": {"Id": "4"}}),
				("quickbooks_connector.masters.accounts.payment_method_for", {"return_value": "1"})):
			p = mock.patch(target, **kw)
			self.addCleanup(p.stop)
			setattr(self, target.rsplit(".", 1)[1], p.start())

	def push(self, si):
		with Capture() as cap:
			result = invoice_push.create_qb_invoice_from_sales_invoice(si)
			return cap, result, cap.posted("salesreceipt")

	def test_paid_invoice_becomes_a_sales_receipt(self):
		si = pos_si()
		cap, result, payload = self.push(si)
		self.assertEqual(result, {"qb_invoice_id": "150", "entity": "SalesReceipt"})
		self.assertEqual(payload["DepositToAccountRef"], {"value": "4"})
		self.assertEqual(payload["PaymentMethodRef"], {"value": "1"})
		self.assertEqual(payload["CustomerRef"], {"value": "58"})
		self.assertEqual(payload["Line"][0]["SalesItemLineDetail"]["ItemRef"], {"value": "11"})
		self.assertNotIn("DueDate", payload)
		self.assertNotIn("SalesTermRef", payload)
		self.assertEqual(cap.posted_all("invoice"), [])
		self.assertEqual((si.quickbooks_id, si.quickbooks_entity), ("150", "SalesReceipt"))
		self.qbo_account_for.assert_called_once_with(mock.ANY, mock.ANY, "Cash - TC")

	def test_foreign_currency_carries_currency_and_rate(self):
		_cap, _result, payload = self.push(pos_si(currency="EUR", conversion_rate=1.1,
			payments=[paid("Petty Cash EUR - TC")]))
		self.assertEqual((payload["CurrencyRef"], payload["ExchangeRate"]), ({"value": "EUR"}, 1.1))

	def test_unknown_payment_method_is_left_out(self):
		self.payment_method_for.return_value = None
		_cap, _result, payload = self.push(pos_si())
		self.assertNotIn("PaymentMethodRef", payload)

	def test_retry_updates_the_receipt_an_earlier_push_made(self):
		with mock.patch("quickbooks_connector.core.push_state._earlier_push", return_value={"Id": "150", "SyncToken": "2"}) as earlier:
			_cap, _result, payload = self.push(pos_si())
		earlier.assert_called_once_with(mock.ANY, "Sales Invoice", "SINV-0001", "SalesReceipt")
		self.assertEqual((payload["Id"], payload["SyncToken"]), ("150", "2"))

	def test_unsupported_receipt_sends_nothing(self):
		with Capture() as cap:
			with self.assertRaises(srp.NotSupported):
				invoice_push.create_qb_invoice_from_sales_invoice(pos_si(outstanding_amount=5))
			cap.api_instance.make_request.assert_not_called()

	def test_unpaid_invoice_is_still_an_invoice(self):
		with Capture() as cap:
			invoice_push.create_qb_invoice_from_sales_invoice(make_si(rate=20, is_pos=0))
			self.assertEqual(cap.posted_all("salesreceipt"), [])
			cap.posted("invoice")


class TestPosReturn(unittest.TestCase):
	def test_paid_return_is_not_sent_as_a_credit_memo(self):
		si = frappe._dict(name="SINV-0002", is_return=1, is_pos=1, quickbooks_id=None)
		with mock.patch.object(frappe, "get_doc", return_value=si), \
				mock.patch("quickbooks_connector.sales.invoice_push._mark_sales_invoice_sync_error") as mark, \
				mock.patch("quickbooks_connector.core.client.QuickBooksAPI") as client, \
				mock.patch("quickbooks_connector.core.issues._push_failed") as push_failed:
			result = sales_manual.manual_create_credit_memo("SINV-0002")
		self.assertFalse(result["success"])
		self.assertIn("RefundReceipt", result["error"])
		mark.assert_called_once()
		client.assert_not_called()
		push_failed.assert_called_once()


class TestCancelAndAmend(unittest.TestCase):
	def test_cancel_voids_a_sales_receipt(self):
		self.assertEqual(qb_cancel.QB_CANCEL_OPERATION["SalesReceipt"], "void")
		api = mock.Mock()
		api.make_request.side_effect = [{"SalesReceipt": {"Id": "150", "SyncToken": "3"}}, {}]
		self.assertEqual(qb_cancel.remove_qb_transaction(api, "SalesReceipt", "150"), "void")
		args, kwargs = api.make_request.call_args
		self.assertEqual(args[0], "salesreceipt")
		# a SalesReceipt is voided by a sparse update with include=void; "operation=void" voids a card charge
		self.assertEqual((kwargs["params"]["operation"], kwargs["params"]["include"]), ("update", "void"))
		self.assertEqual(kwargs["data"], {"Id": "150", "SyncToken": "3", "sparse": True})

	def test_invoice_void_is_unchanged(self):
		api = mock.Mock()
		api.make_request.side_effect = [{"Invoice": {"Id": "100", "SyncToken": "2"}}, {}]
		self.assertEqual(qb_cancel.remove_qb_transaction(api, "Invoice", "100"), "void")
		params = api.make_request.call_args.kwargs["params"]
		self.assertEqual(params["operation"], "void")
		self.assertNotIn("include", params)

	def amend(self, doc, original_entity):
		with mock.patch.object(frappe.db, "get_value", return_value=original_entity), \
				mock.patch.object(qb_invoice_hooks, "_clear_copied_quickbooks_fields"), \
				mock.patch.object(frappe, "get_doc", return_value=doc), \
				mock.patch.object(qb_invoice_hooks, "create_qb_invoice_from_sales_invoice") as create, \
				mock.patch("quickbooks_connector.sales.manual.manual_amend_invoice", return_value={"success": True}) as update:
			qb_invoice_hooks.sync_amended_sales_invoice(doc)
		return create, update

	def test_amended_pos_invoice_gets_a_new_sales_receipt(self):
		create, update = self.amend(frappe._dict(name="SINV-0001-1", amended_from="SINV-0001", is_pos=1,
			is_return=0), "SalesReceipt")
		create.assert_called_once()
		update.assert_not_called()

	def test_unpaid_amendment_of_a_sales_receipt_gets_a_new_invoice(self):
		create, update = self.amend(frappe._dict(name="SINV-0001-1", amended_from="SINV-0001", is_pos=0,
			is_return=0), "SalesReceipt")
		create.assert_called_once()
		update.assert_not_called()

	def test_unpaid_amendment_of_an_invoice_updates_it(self):
		create, update = self.amend(frappe._dict(name="SINV-0001-1", amended_from="SINV-0001", is_pos=0,
			is_return=0), "Invoice")
		create.assert_not_called()
		update.assert_called_once_with("SINV-0001-1")
