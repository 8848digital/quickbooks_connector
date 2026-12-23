# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Refunds both ways (step 4.4): refund push as Check / Deposit, RefundReceipt pull."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.journals import bank_journals as bj
from quickbooks_connector.purchases import expense_pull as qb_expenses
from quickbooks_connector.pull import context as pull_context
from quickbooks_connector.pull import specs as pull_specs
from quickbooks_connector.payments import push as pp
from quickbooks_connector.payments import refund_push as rp
from quickbooks_connector.sales import refund_receipts as rr
from quickbooks_connector.tests.payments.test_push import make_pe, ref

ACCOUNTS = {
	"Checking - UTC": {"Id": "35", "AccountType": "Bank", "Name": "Checking"},
	"Visa - UTC": {"Id": "42", "AccountType": "Credit Card", "Name": "Visa"},
	"Cash - UTC": {"Id": "4", "AccountType": "Other Current Asset", "Name": "Undeposited Funds"},
	"Debtors - UTC": {"Id": "84", "AccountType": "Accounts Receivable"},
	"Creditors - UTC": {"Id": "33", "AccountType": "Accounts Payable"},
}


class RefundAPI:
	def __init__(self, fail=None):
		self.posts = []
		self.fail = fail
		self.next_id = 980

	def make_request(self, endpoint, method="GET", data=None, params=None, **kw):
		self.posts.append((endpoint, data))
		if endpoint == self.fail:
			raise frappe.ValidationError(f"QuickBooks error 6000: {endpoint}")
		self.next_id += 1
		entity = {"purchase": "Purchase", "deposit": "Deposit", "payment": "Payment", "billpayment": "BillPayment"}[endpoint]
		return {entity: {**data, "Id": str(self.next_id), "SyncToken": "0"}}


def customer_refund(**overrides):
	values = dict(payment_type="Pay", party_type="Customer", party="Cust A", paid_from="Checking - UTC", paid_to="Debtors - UTC",
		paid_amount=40, received_amount=40, references=[ref("Sales Invoice", "SINV-RET", -40)])
	values.update(overrides)
	return make_pe(**values)


def supplier_refund(**overrides):
	values = dict(payment_type="Receive", party_type="Supplier", party="Supp A", paid_from="Creditors - UTC", paid_to="Checking - UTC",
		paid_amount=60, received_amount=60, references=[ref("Purchase Invoice", "PINV-RET", -60)])
	values.update(overrides)
	return make_pe(**values)


class PushBase(unittest.TestCase):
	def setUp(self):
		patches = [
			mock.patch("quickbooks_connector.masters.accounts.qbo_account_for", side_effect=lambda api, s, acc, create=False: ACCOUNTS[acc]),
			mock.patch("quickbooks_connector.masters.ensure.ensure_master", side_effect=lambda dt, name, api=None: {"Customer": "58", "Supplier": "41"}[dt]),
			mock.patch.object(pp, "ensure_reference", side_effect=lambda dt, name, api: {"SINV-RET": ("CreditMemo", "13"),
				"PINV-RET": ("VendorCredit", "22"), "SINV-1": ("Invoice", "11")}[name]),
			mock.patch.object(pp, "main_row", return_value=None),
			mock.patch.object(pp, "_delete_quietly"),
			mock.patch("quickbooks_connector.core.entity_map.forget"),
			mock.patch.object(pp.qb_entity_map, "record"),
			mock.patch("quickbooks_connector.core.entity_map.record"),
			mock.patch.object(frappe.db, "set_value"),
			mock.patch.object(frappe, "get_cached_value", return_value="USD"),
			mock.patch("quickbooks_connector.core.sync_log.log_action"),
			mock.patch("quickbooks_connector.core.push_registry.remember_pending", return_value=None),
			mock.patch("quickbooks_connector.core.push_registry.remember", return_value=True),
		]
		self.mocks = {}
		for p in patches:
			self.mocks.setdefault(p.attribute, p.start())
			self.addCleanup(p.stop)
		self.settings = SimpleNamespace(company="US Test Co", is_connected=1)


class TestCustomerRefund(PushBase):
	def test_check_with_ar_line_and_link_to_the_credit_memo(self):
		api = RefundAPI()
		result = rp.push_refund(customer_refund(), api, self.settings)
		(e1, check), (e2, link) = api.posts
		self.assertEqual((e1, e2), ("purchase", "payment"))
		self.assertEqual(check["PaymentType"], "Check")
		self.assertEqual(check["AccountRef"], {"value": "35"})
		self.assertEqual(check["EntityRef"], {"value": "58", "type": "Customer"})
		self.assertEqual(check["Line"][0]["AccountBasedExpenseLineDetail"]["AccountRef"], {"value": "84"})
		self.assertEqual(check["Line"][0]["Amount"], 40)
		self.assertEqual(link["TotalAmt"], 0)
		self.assertEqual([(l["LinkedTxn"][0]["TxnType"], l["Amount"]) for l in link["Line"]], [("CreditMemo", 40), ("Check", 40)])
		self.assertEqual(result["entity"], "Purchase")

	def test_card_account_pays_as_credit_card(self):
		api = RefundAPI()
		rp.push_refund(customer_refund(paid_from="Visa - UTC", references=[]), api, self.settings)
		self.assertEqual(api.posts[0][1]["PaymentType"], "CreditCard")
		self.assertEqual(len(api.posts), 1)  # nothing to link

	def test_refund_from_undeposited_funds_is_refused_clearly(self):
		with self.assertRaises(frappe.ValidationError) as cm:
			rp.push_refund(customer_refund(paid_from="Cash - UTC"), RefundAPI(), self.settings)
		self.assertIn("only from a Bank or Credit Card", str(cm.exception))

	def test_failed_link_deletes_the_check_again(self):
		api = RefundAPI(fail="payment")
		with self.assertRaises(frappe.ValidationError):
			rp.push_refund(customer_refund(), api, self.settings)
		self.mocks["_delete_quietly"].assert_called_once_with(api, "Purchase", "981")

	def test_refund_against_a_normal_invoice_is_not_supported(self):
		with self.assertRaises(pp.NotSupported):
			rp.push_refund(customer_refund(references=[ref("Sales Invoice", "SINV-1", 40)]), RefundAPI(), self.settings)


class TestSupplierRefund(PushBase):
	def test_deposit_with_ap_line_and_link_to_the_vendor_credit(self):
		api = RefundAPI()
		rp.push_refund(supplier_refund(), api, self.settings)
		(e1, deposit), (e2, link) = api.posts
		self.assertEqual((e1, e2), ("deposit", "billpayment"))
		self.assertEqual(deposit["DepositToAccountRef"], {"value": "35"})
		line = deposit["Line"][0]["DepositLineDetail"]
		self.assertEqual((line["AccountRef"], line["Entity"]), ({"value": "33"}, {"value": "41", "type": "Vendor"}))
		self.assertEqual(link["VendorRef"], {"value": "41"})
		self.assertEqual([(l["LinkedTxn"][0]["TxnType"], l["Amount"]) for l in link["Line"]], [("VendorCredit", 60), ("Deposit", 60)])

	def test_routing_from_push(self):
		self.assertTrue(rp.is_refund(supplier_refund()))
		self.assertTrue(rp.is_refund(customer_refund()))
		self.assertFalse(rp.is_refund(make_pe()))


class TestPushedCheckIsNotPulledBack(unittest.TestCase):
	def test_check_linked_to_a_payment_entry_is_skipped(self):
		row = SimpleNamespace(reference_doctype="Payment Entry", reference_name="ACC-PAY-9")
		with mock.patch("quickbooks_connector.core.entity_map.get", return_value=row):
			self.assertIn("ACC-PAY-9", qb_expenses.pushed_refund({"Id": "981"}))

	def test_vendor_entity_in_capitals_is_a_supplier(self):
		ctx = SimpleNamespace(ensure_party=mock.Mock(return_value="ABC"))
		self.assertEqual(bj.party_of(ctx, {"value": "200000051", "type": "VENDOR"}), ("Supplier", "ABC"))


class TestRefundReceiptPull(unittest.TestCase):
	def test_spec_is_a_return_pulled_and_voidable(self):
		spec = pull_specs.SPECS["RefundReceipt"]
		self.assertEqual((spec.doctype, spec.is_return), ("Sales Invoice", 1))
		self.assertIn("RefundReceipt", pull_specs.VOIDABLE_ENTITIES)
		self.assertIn("RefundReceipt", pull_specs.PULL_ORDER)

	def test_created_credit_note_gets_its_refund_payment(self):
		ctx = pull_context.PullContext(mock.MagicMock(), SimpleNamespace(company="C"))
		doc = mock.MagicMock(grand_total=-87.5)
		with mock.patch.object(rr, "make_refund_payment") as make, mock.patch("quickbooks_connector.core.entity_map.record"), \
			mock.patch("quickbooks_connector.core.sync_log.log_action"), mock.patch("quickbooks_connector.pull.edits.check_totals", return_value=""):
			ctx.after_create(pull_specs.SPECS["RefundReceipt"], doc, {"Id": "66", "TotalAmt": 87.5})
		make.assert_called_once_with(ctx, doc, {"Id": "66", "TotalAmt": 87.5})

	def test_financial_edit_remakes_the_refund(self):
		ctx = pull_context.PullContext(mock.MagicMock(), SimpleNamespace(company="C"))
		ctx.amend_with_payments = mock.MagicMock()
		with mock.patch.object(frappe, "db", mock.MagicMock()), mock.patch.object(frappe, "get_doc", return_value=mock.MagicMock()), \
			mock.patch("quickbooks_connector.pull.edits.financial_changes", return_value=["total"]), \
			mock.patch.object(rr, "amend") as amend:
			ctx.on_edit(pull_specs.SPECS["RefundReceipt"], "SI-RET", {"Id": "66", "SyncToken": "1"}, "1")
		amend.assert_called_once()
		ctx.amend_with_payments.assert_not_called()

	def test_delete_cancels_the_refund_without_keeping_an_advance(self):
		ctx = pull_context.PullContext(mock.MagicMock(), SimpleNamespace(company="C"))
		order = []
		doc = mock.MagicMock()
		doc.cancel.side_effect = lambda: order.append("credit note")
		with mock.patch.object(frappe, "get_doc", return_value=doc), \
			mock.patch.object(rr, "cancel_refunds", side_effect=lambda n: order.append("refund")), \
			mock.patch("quickbooks_connector.payments.pull.payments_of", return_value=[]), \
			mock.patch("quickbooks_connector.payments.pull.reissue_payments", return_value=[]) as reissue, \
			mock.patch("quickbooks_connector.core.entity_map.record"), mock.patch("quickbooks_connector.core.sync_log.log_action"):
			ctx.cancel_linked(pull_specs.SPECS["RefundReceipt"], "SI-RET", {"Id": "66"}, "Deleted")
		self.assertEqual(order, ["refund", "credit note"])
		self.assertEqual(reissue.call_args.args[0], [])

	def test_amend_cancels_refund_then_pays_the_new_credit_note(self):
		ctx = mock.MagicMock()
		spec = pull_specs.SPECS["RefundReceipt"]
		doc = mock.MagicMock()
		new_doc = mock.MagicMock()
		with mock.patch.object(rr, "cancel_refunds", return_value=["ACC-PAY-1"]), \
			mock.patch("quickbooks_connector.pull.documents.linked_doc", return_value=frappe._dict(name="SI-RET-1")), \
			mock.patch.object(frappe, "get_doc", return_value=new_doc), mock.patch.object(rr, "make_refund_payment") as make:
			rr.amend(ctx, spec, doc, {"Id": "66"}, ["total"])
		ctx.amend_from_qbo.assert_called_once_with(spec, doc, {"Id": "66"}, ["total"])
		make.assert_called_once_with(ctx, new_doc, {"Id": "66"}, amended_from="ACC-PAY-1")
