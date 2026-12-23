# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""QuickBooks SalesReceipt → paid Sales Invoice (step 4.3)."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.pull import context as pull_context
from quickbooks_connector.pull import edits as pull_edits
from quickbooks_connector.pull import specs as pull_specs
from quickbooks_connector.sales import sales_receipt_pull as sr


def receipt(**extra):
	record = {"Id": "47", "SyncToken": "0", "TxnDate": "2026-10-29", "DocNumber": "1014", "TotalAmt": 140,
		"CustomerRef": {"value": "4"}, "DepositToAccountRef": {"value": "4", "name": "Undeposited Funds"},
		"Line": [{"DetailType": "SalesItemLineDetail", "Amount": 140, "SalesItemLineDetail": {"ItemRef": {"value": "42"}, "Qty": 1}}],
		"TxnTaxDetail": {"TotalTax": 0}, "CurrencyRef": {"value": "USD"}}
	record.update(extra)
	return record


class TestPayment(unittest.TestCase):
	def test_paid_invoice_with_one_row_on_the_deposit_account(self):
		doc = frappe._dict(quickbooks_entity="SalesReceipt", payments=[], flags=frappe._dict())
		doc.set = lambda field, value: doc.__setitem__(field, value)
		doc.append = lambda field, row: doc[field].append(row)
		with mock.patch.object(sr.bj, "account_for", return_value="Cash - UTC") as account_for, \
			mock.patch.object(sr, "mode_of_payment", return_value="Cash"):
			sr.add_payment(SimpleNamespace(), doc, receipt(), "USD")
		self.assertEqual(doc.is_pos, 1)
		self.assertTrue(doc.flags.ignore_pos_profile)
		self.assertEqual(doc.payments, [{"mode_of_payment": "Cash", "account": "Cash - UTC", "amount": 140}])
		self.assertEqual(account_for.call_args.args[1], {"value": "4", "name": "Undeposited Funds"})

	def test_no_deposit_account_is_missing_account(self):
		doc = frappe._dict(quickbooks_entity="SalesReceipt")
		with self.assertRaises(frappe.ValidationError) as cm:
			sr.add_payment(SimpleNamespace(), doc, receipt(DepositToAccountRef=None), "USD")
		self.assertIn("Missing account", str(cm.exception))

	def test_mode_of_payment_is_one_whose_default_account_is_the_deposit_account(self):
		rows = {"Checking - UTC": ["Cheque", "Wire Transfer"], "Savings - UTC": []}
		with mock.patch.object(frappe, "get_all", side_effect=lambda dt, filters, **k: rows[filters["default_account"]]), \
			mock.patch.object(frappe.db, "get_value", return_value=1), \
			mock.patch.object(sr, "make_mode_of_payment", return_value="QuickBooks Savings") as make:
			self.assertEqual(sr.mode_of_payment({"PaymentMethodRef": {"name": "Wire Transfer"}}, "Checking - UTC", "C"), "Wire Transfer")
			self.assertEqual(sr.mode_of_payment({"PaymentMethodRef": {"name": "Venmo"}}, "Checking - UTC", "C"), "Cheque")
			self.assertEqual(sr.mode_of_payment({}, "Savings - UTC", "C"), "QuickBooks Savings")
		make.assert_called_once_with("Savings - UTC", "C")

	def test_deposit_account_change_is_detected(self):
		doc = SimpleNamespace(company="US Test Co", currency="USD", get=lambda f: [SimpleNamespace(account="Cash - UTC")])
		with mock.patch("quickbooks_connector.core.settings.get_settings"), \
			mock.patch.object(sr, "known_account", side_effect=lambda s, c, ref, cur: {"4": "Cash - UTC", "35": "Checking - UTC"}[ref["value"]]):
			self.assertFalse(sr.deposit_changed(doc, receipt()))
			self.assertTrue(sr.deposit_changed(doc, receipt(DepositToAccountRef={"value": "35"})))


class TestPullRouting(unittest.TestCase):
	def test_spec_is_a_sales_invoice_pulled_before_deposits(self):
		spec = pull_specs.SPECS["SalesReceipt"]
		self.assertEqual((spec.doctype, spec.is_return, spec.party_ref), ("Sales Invoice", 0, "CustomerRef"))
		self.assertLess(pull_specs.PULL_ORDER.index("SalesReceipt"), pull_specs.PULL_ORDER.index("Deposit"))
		self.assertIn("SalesReceipt", pull_specs.VOIDABLE_ENTITIES)

	def test_financial_edit_amends_even_though_the_invoice_is_paid(self):
		ctx = pull_context.PullContext(mock.MagicMock(), SimpleNamespace(company="C"))
		ctx.amend_from_qbo = mock.MagicMock()
		ctx.amend_with_payments = mock.MagicMock()
		si = mock.MagicMock()
		with mock.patch.object(frappe, "db", mock.MagicMock()), mock.patch.object(frappe, "get_doc", return_value=si), \
			mock.patch("quickbooks_connector.pull.edits.financial_changes", return_value=["total"]), \
			mock.patch("quickbooks_connector.pull.documents.has_payments", return_value=True):
			ctx.on_edit(pull_specs.SPECS["SalesReceipt"], "SI-1", receipt(SyncToken="1"), "1")
		ctx.amend_from_qbo.assert_called_once()
		ctx.amend_with_payments.assert_not_called()

	def test_voided_receipt_cancels_the_invoice(self):
		ctx = pull_context.PullContext(mock.MagicMock(), SimpleNamespace(company="C"))
		ctx.cancel_linked = mock.MagicMock()
		ctx.on_linked(pull_specs.SPECS["SalesReceipt"], receipt(TotalAmt=0, PrivateNote="Voided"), frappe._dict(name="SI-1", docstatus=1))
		ctx.cancel_linked.assert_called_once_with(pull_specs.SPECS["SalesReceipt"], "SI-1", mock.ANY, "Voided")

	def test_deposit_account_is_a_financial_change(self):
		doc = SimpleNamespace(items=[SimpleNamespace(item_code="KIT", qty=1, amount=140)], total_taxes_and_charges=0,
			grand_total=140, currency="USD", posting_date="2026-10-29", customer="Diego")
		ids = {("Item", "KIT"): "42", ("Customer", "Diego"): "4"}
		with mock.patch.object(frappe, "db", mock.MagicMock()), mock.patch.object(sr, "deposit_changed", return_value=True):
			frappe.db.get_value.side_effect = lambda dt, name, field: ids[(dt, name)]
			self.assertEqual(pull_edits.financial_changes(doc, receipt(), pull_specs.SPECS["SalesReceipt"]), ["deposit account"])


class TestPosInvoicePush(unittest.TestCase):
	def test_pos_invoice_not_fully_paid_is_not_pushed(self):
		"""A paid POS invoice is a SalesReceipt (test_sales_receipt_push); one with an outstanding amount is
		refused before any QuickBooks call."""
		from quickbooks_connector.sales import invoice_push as invoice_push

		si = frappe._dict(name="SI-POS", is_pos=1, quickbooks_id=None, outstanding_amount=10)
		with mock.patch("quickbooks_connector.sales.invoice_push._mark_sales_invoice_sync_error") as mark, mock.patch("quickbooks_connector.core.client.QuickBooksAPI") as client, \
			mock.patch("quickbooks_connector.core.issues._push_failed") as push_failed:  # no real Sync Issue from a test
			with self.assertRaises(frappe.ValidationError) as cm:
				invoice_push.create_qb_invoice_from_sales_invoice(si)
		self.assertIn("Not supported yet: a POS invoice that is not fully paid", str(cm.exception))
		mark.assert_called_once()
		client.assert_not_called()
		push_failed.assert_called_once()
