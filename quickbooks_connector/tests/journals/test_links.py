# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""G4: a QuickBooks payment line on a JournalEntry reconciles that Journal
Entry in ERPNext. Database and ERPNext reconcile are mocked."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.journals import links as jl
from quickbooks_connector.payments.push import NotSupported
from quickbooks_connector.payments.pull import PAY_SPECS, desired_allocations

SPEC = PAY_SPECS["Payment"]
RECONCILE = "erpnext.accounts.utils.reconcile_against_document"


def payment(total, *lines, pid="842"):
	"""QuickBooks payment with (TxnType, TxnId, Amount) lines."""
	return {"Id": pid, "SyncToken": "0", "TotalAmt": total, "CustomerRef": {"value": "7"},
		"Line": [{"Amount": a, "LinkedTxn": [{"TxnType": t, "TxnId": i}]} for t, i, a in lines]}


class Base(unittest.TestCase):
	def setUp(self):
		self.journals = {"841": ("Journal Entry", "JE-41", 1)}
		self.kinds = {"JE-41": "credit"}
		self.rows = [frappe._dict(name="row1", account="Debtors - UTC", reference_type=None, reference_name=None,
			credit_in_account_currency=15, cost_center="Main - UTC", exchange_rate=1)]
		patches = [
			mock.patch("quickbooks_connector.core.entity_map.linked_document",
				side_effect=lambda e, i, d: self.journals.get(str(i))),
			mock.patch.object(frappe.db, "get_value", side_effect=self.get_value),
			mock.patch.object(frappe, "get_all", side_effect=lambda *a, **k: self.rows),
			mock.patch.object(frappe, "get_doc"),
			mock.patch("quickbooks_connector.core.entity_map.get", return_value=None),
			mock.patch("quickbooks_connector.core.push_registry.lookup", return_value=None),
		]
		for p in patches:
			p.start()
			self.addCleanup(p.stop)
		kind = mock.patch.object(jl, "__kind", side_effect=lambda spec, je: self.kinds[je])
		kind.start()
		self.addCleanup(kind.stop)

	def get_value(self, doctype, filters=None, fieldname=None, *args, **kwargs):
		if doctype == "Sales Invoice":
			return {"640": "SINV-640", "641": "SINV-641"}.get(filters.get("quickbooks_id"))
		return None


class TestCredits(Base):
	def test_zero_payment_reconciles_journal_against_invoice(self):
		record = payment(0, ("Invoice", "640", 15), ("JournalEntry", "841", 15))
		with mock.patch(RECONCILE) as reconcile:
			self.assertEqual(jl.apply_credits(None, SPEC, record, "Cust"), (["JE-41"], True))
		args = reconcile.call_args[0][0][0]
		self.assertEqual((args.voucher_type, args.voucher_no, args.voucher_detail_no), ("Journal Entry", "JE-41", "row1"))
		self.assertEqual((args.against_voucher_type, args.against_voucher, args.allocated_amount), ("Sales Invoice", "SINV-640", 15))
		self.assertEqual(args.dr_or_cr, "credit_in_account_currency")

	def test_credit_memo_pays_first_invoice_journal_the_second(self):
		record = payment(0, ("Invoice", "640", 10), ("Invoice", "641", 15), ("CreditMemo", "99", 10), ("JournalEntry", "841", 15))
		with mock.patch(RECONCILE) as reconcile:
			jl.apply_credits(None, SPEC, record, "Cust")
		self.assertEqual(reconcile.call_args[0][0][0].against_voucher, "SINV-641")

	def test_link_already_in_erpnext_is_left(self):
		self.rows = [frappe._dict(name="row2", account="Debtors - UTC", reference_type="Sales Invoice",
			reference_name="SINV-640", credit_in_account_currency=15)]
		with mock.patch(RECONCILE) as reconcile:
			jl.apply_credits(None, SPEC, payment(0, ("Invoice", "640", 15), ("JournalEntry", "841", 15)), "Cust")
		reconcile.assert_not_called()

	def test_lowered_link_is_not_supported(self):
		self.rows = [frappe._dict(name="row2", account="Debtors - UTC", reference_type="Sales Invoice",
			reference_name="SINV-640", credit_in_account_currency=15)]
		with mock.patch(RECONCILE), self.assertRaises(NotSupported):
			jl.apply_credits(None, SPEC, payment(0, ("Invoice", "640", 10), ("JournalEntry", "841", 10)), "Cust")

	def test_journal_applied_to_journal_is_not_supported(self):
		self.journals["843"] = ("Journal Entry", "JE-43", 1)
		self.kinds["JE-43"] = "charge"
		with mock.patch(RECONCILE), self.assertRaises(NotSupported):
			jl.apply_credits(None, SPEC, payment(0, ("JournalEntry", "843", 15), ("JournalEntry", "841", 15)), "Cust")

	def test_money_allocates_only_what_the_journal_leaves(self):
		record = payment(85, ("Invoice", "640", 100), ("JournalEntry", "841", 15))
		with mock.patch("quickbooks_connector.payments.pull._deduction_credits", return_value=0):
			self.assertEqual(desired_allocations(SPEC, record), {"SINV-640": 85})

	def test_payment_own_deduction_journal_is_not_a_journal_link(self):
		self.journals = {}  # Entity Map links 841 to a Payment Entry, not a Journal Entry
		self.assertEqual(jl.journal_lines(SPEC, payment(0, ("Invoice", "640", 15), ("JournalEntry", "841", 15))), [])

	def test_payment_pushed_from_erpnext_is_left_alone(self):
		with mock.patch("quickbooks_connector.core.entity_map.get", return_value=SimpleNamespace(origin="ERPNext")):
			self.assertTrue(jl.is_from_erpnext(SPEC, payment(0)))
		self.assertFalse(jl.is_from_erpnext(SPEC, payment(0)))


class TestCharges(Base):
	def test_payment_entry_is_allocated_to_the_journal_charge(self):
		self.kinds["JE-41"] = "charge"
		pe = SimpleNamespace(name="PE-1", references=[], unallocated_amount=20, paid_from="Debtors - UTC",
			paid_to="Checking - UTC", party_type="Customer", party="Cust", paid_amount=20, received_amount=20,
			cost_center="Main - UTC", flags=SimpleNamespace())
		frappe.get_doc.return_value = pe
		with mock.patch(RECONCILE) as reconcile:
			self.assertEqual(jl.apply_charges(SPEC, payment(20, ("JournalEntry", "841", 20)), pe), ["JE-41"])
		args = reconcile.call_args[0][0][0]
		self.assertEqual((args.voucher_type, args.voucher_no, args.against_voucher_type, args.against_voucher, args.allocated_amount),
			("Payment Entry", "PE-1", "Journal Entry", "JE-41", 20))


class TestDeleted(unittest.TestCase):
	def test_deleted_link_payment_opens_not_supported(self):
		row = SimpleNamespace(link_role=jl.ROLE, status="Linked", reference_doctype="Journal Entry", reference_name="JE-41")
		with mock.patch("quickbooks_connector.core.entity_map.get", return_value=row), \
			mock.patch.object(jl, "__still_linked", return_value=True), self.assertRaises(NotSupported) as e:
			jl.deleted("Payment", {"Id": "842"})
		self.assertIn("Unreconcile Payment on JE-41", str(e.exception))

	def test_links_removed_by_hand_close_the_case(self):
		row = SimpleNamespace(link_role=jl.ROLE, status="Linked", reference_doctype="Journal Entry", reference_name="JE-41")
		with mock.patch("quickbooks_connector.core.entity_map.get", return_value=row), \
			mock.patch.object(jl, "__still_linked", return_value=False), \
			mock.patch("quickbooks_connector.core.entity_map.set_status") as status:
			self.assertTrue(jl.deleted("Payment", {"Id": "842"}))
		status.assert_called_once_with("Payment", "842", "Cancelled")

	def test_other_payment_is_not_a_link(self):
		with mock.patch("quickbooks_connector.core.entity_map.get", return_value=None):
			self.assertFalse(jl.deleted("Payment", {"Id": "842"}))
