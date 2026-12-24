"""Credit entries of a deleted or voided QuickBooks payment (gap audit G5).
Everything is mocked: no database writes, QuickBooks is never called."""

import unittest
from types import SimpleNamespace
from unittest import mock

from quickbooks_connector.payments import credits as qb_credits
from quickbooks_connector.payments import pull as qb_payments
from quickbooks_connector.pull import run as pull_run

SPEC = qb_payments.PAY_SPECS["Payment"]


def make_ctx():
	"""
	A pull context stand-in that records notes.

	Returns:
		SimpleNamespace: ctx with company, notes and note().
	"""
	notes = []
	return SimpleNamespace(company="US Test Co", notes=notes, failed=[],
		note=lambda bucket, entity, record, reason, name=None, doctype=None: notes.append((bucket, reason, name)))


class TestCancelForPayment(unittest.TestCase):
	def test_credit_entries_cancelled_in_erpnext_only(self):
		je = mock.MagicMock(quickbooks_id="900-77", flags=SimpleNamespace())
		ctx = make_ctx()
		with mock.patch.object(qb_credits, "entries_of_payment", return_value=["JE-C1"]), \
			mock.patch("frappe.get_doc", return_value=je), \
			mock.patch("quickbooks_connector.core.entity_map.record") as record:
			self.assertEqual(qb_credits.cancel_for_payment(ctx, SPEC, {"Id": "900"}, "Deleted"), ["JE-C1"])
		je.cancel.assert_called_once()
		self.assertTrue(je.flags.from_quickbooks)  # no push / delete back to QuickBooks
		self.assertEqual(record.call_args.kwargs["status"], "Deleted in QuickBooks")
		self.assertEqual(ctx.notes, [("updated", "deleted in QuickBooks: credit entry cancelled", "JE-C1")])

	def test_cancel_payment_also_cancels_credits_and_the_payment_entry(self):
		with mock.patch.object(qb_credits, "cancel_for_payment") as credits, \
			mock.patch("frappe.get_doc") as get_doc, mock.patch("quickbooks_connector.core.entity_map.record"):
			qb_payments.cancel_payment(make_ctx(), SPEC, "PE-1", {"Id": "900"}, "Voided")
			credits.assert_called_once()
			get_doc.return_value.cancel.assert_called_once()
			credits.reset_mock()
			get_doc.reset_mock()
			qb_payments.cancel_payment(make_ctx(), SPEC, None, {"Id": "901"}, "Deleted")  # credit-only payment
			credits.assert_called_once()
			get_doc.return_value.cancel.assert_not_called()


class TestCreditOnlyPayment(unittest.TestCase):
	def test_deleted_credit_only_payment_is_processed(self):
		ctx = mock.MagicMock(company="US Test Co")
		with mock.patch.object(qb_payments, "linked_payment", return_value=None), \
			mock.patch.object(qb_credits, "entries_of_payment", return_value=["JE-C1"]):
			pull_run._cancel_deleted_payment(ctx, "Payment", {"Id": "901"})
		ctx.run_in_savepoint.assert_called_once()

	def test_deleted_payment_without_anything_in_erpnext_is_ignored(self):
		ctx = mock.MagicMock(company="US Test Co")
		with mock.patch.object(qb_payments, "linked_payment", return_value=None), \
			mock.patch.object(qb_credits, "entries_of_payment", return_value=[]):
			pull_run._cancel_deleted_payment(ctx, "Payment", {"Id": "902"})
		ctx.run_in_savepoint.assert_not_called()

	def test_voided_credit_only_payment_cancels_its_credit(self):
		ctx = make_ctx()
		record = {"Id": "903", "TotalAmt": 0, "PrivateNote": "Voided"}
		with mock.patch("quickbooks_connector.core.entity_map.is_own_push", return_value=False), \
			mock.patch.object(qb_payments, "linked_payment", return_value=None), \
			mock.patch.object(qb_credits, "entries_of_payment", return_value=["JE-C2"]), \
			mock.patch.object(qb_payments, "cancel_payment") as cancel:
			qb_payments.apply_payment(ctx, "Payment", record)
		self.assertEqual(cancel.call_args.args[2:], (None, record, "Voided"))
