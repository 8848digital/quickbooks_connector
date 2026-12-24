# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Total check after a push (qb_totals.check_pushed, qb_issues.track_push).

The QuickBooks TotalAmt of each pushed record is compared with the ERPNext
total; a difference marks the document Synced with Warning and opens a
Total Mismatch Sync Issue. The database is mocked; nothing is written.
"""

import unittest
from unittest import mock

import frappe

from quickbooks_connector.core import issues as qb_issues
from quickbooks_connector.tax import totals as qb_totals

SI = frappe._dict(doctype="Sales Invoice", name="SINV-1", grand_total=95.4, rounded_total=0)


def pushed(doctype="Sales Invoice", name="SINV-1", entity="Invoice", total=95.4, role=None, **extra):
	"""Keep a pushed record the way qb_entity_map.record does."""
	qb_totals.note_pushed(doctype, name, entity, role, {"Id": "1079", "DocNumber": name, "TotalAmt": total, **extra})


class Base(unittest.TestCase):
	def setUp(self):
		qb_totals.forget_pushed()
		self.addCleanup(qb_totals.forget_pushed)
		self.docs = {("Sales Invoice", "SINV-1"): SI}
		self.set_value = self.patch("frappe.db.set_value")
		self.get_value = self.patch("frappe.db.get_value", return_value="")
		self.record_failure = self.patch("quickbooks_connector.core.issues.record_failure")
		self.patch("frappe.get_doc", side_effect=lambda doctype, name: self.docs[(doctype, name)])
		self.patch("frappe.get_cached_value", return_value="USD")

	def patch(self, target, **kwargs):
		p = mock.patch(target, **kwargs)
		self.addCleanup(p.stop)
		return p.start()


class TestCheck(Base):
	def test_equal_totals_do_nothing(self):
		pushed(total=95.4)
		self.assertEqual(qb_totals.check_pushed(), [])
		self.set_value.assert_not_called()
		self.record_failure.assert_not_called()

	def test_difference_warns_with_both_totals(self):
		pushed(total=105.4)
		found = qb_totals.check_pushed()
		message = ("Total check: QuickBooks Invoice 1079 total is 105.40, ERPNext total is 95.40 (difference 10.00). "
			"The document is synced; review it in QuickBooks.")
		self.assertEqual(found, [("Sales Invoice", "SINV-1", message)])
		self.set_value.assert_called_once_with("Sales Invoice", "SINV-1", {"quickbooks_sync_status": "Synced with Warning",
			"quickbooks_sync_error": message}, update_modified=False)
		self.record_failure.assert_called_once_with("Push", message, entity="Invoice", qbo_id="1079", doc_number="SINV-1",
			reference_doctype="Sales Invoice", reference_name="SINV-1", operation="total check", status="Partial",
			error_type="Total Mismatch")

	def test_a_cent_counts_and_float_noise_does_not(self):
		pushed(total=95.41)
		self.assertEqual(len(qb_totals.check_pushed()), 1)
		pushed(total=95.40000000001)
		self.assertEqual(qb_totals.check_pushed(), [])

	def test_sales_tax_warning_is_kept(self):
		self.get_value.return_value = "Sales tax mismatch: QuickBooks TotalTax 6.00"
		pushed(total=105.4)
		qb_totals.check_pushed()
		error = self.set_value.call_args.args[2]["quickbooks_sync_error"]
		self.assertTrue(error.startswith("Sales tax mismatch: QuickBooks TotalTax 6.00\nTotal check:"))

	def test_links_deductions_and_unknown_records_are_not_kept(self):
		pushed("Payment Entry", "PE-1", "BillPayment", total=0, role="Advance Link")
		pushed("Payment Entry", "PE-1", "JournalEntry", total=5, role="Deduction")
		pushed("Payment Entry", "PE-1", "Transfer", total=5, role="Main")
		pushed("Sales Invoice", "SINV-1", "Invoice", total=None)
		self.assertEqual(qb_totals.check_pushed(), [])
		self.get_value.assert_not_called()

	def test_the_last_version_of_a_record_counts(self):
		pushed(total=100.0)  # before the AST follow-up
		pushed(total=95.4)   # as finally saved
		self.assertEqual(qb_totals.check_pushed(), [])

	def test_a_failing_check_never_raises(self):
		self.docs.clear()
		pushed(total=1)
		with mock.patch("frappe.log_error") as log:
			self.assertEqual(qb_totals.check_pushed(), [])
		log.assert_called_once()


class TestEntityMapFeedsTheCheck(Base):
	def test_a_pushed_record_is_kept_and_a_pulled_one_is_not(self):
		from quickbooks_connector.core import entity_map as qb_entity_map

		with mock.patch.object(qb_entity_map, "_record"), mock.patch.object(qb_entity_map, "_keep_on_rollback"), \
				mock.patch.object(qb_entity_map, "realm_id", return_value="1"):
			qb_entity_map.record("Sales Invoice", "SINV-1", "Invoice", {"Id": "1079", "TotalAmt": 105.4}, "Push")
			qb_entity_map.record("Sales Invoice", "SINV-2", "Invoice", {"Id": "1080", "TotalAmt": 1}, "Pull")
		self.assertEqual([f[:2] for f in qb_totals.check_pushed()], [("Sales Invoice", "SINV-1")])


class TestExpectedTotal(Base):
	def expected(self, doc, entity, qbo=None):
		return qb_totals.expected_total(frappe._dict(doc), entity, qbo or {})

	def test_sales_invoice_rounded_else_grand(self):
		self.assertEqual(self.expected(dict(doctype="Sales Invoice", grand_total=105.74, rounded_total=106), "Invoice"), 106)
		self.assertEqual(self.expected(dict(doctype="Sales Invoice", grand_total=-95.4, rounded_total=0), "CreditMemo"), 95.4)

	def test_purchase_invoice_less_write_off(self):
		self.assertEqual(self.expected(dict(doctype="Purchase Invoice", grand_total=100, rounded_total=0,
			write_off_amount=6), "Bill"), 94)

	def test_payment_entry_party_amount(self):
		receive = dict(doctype="Payment Entry", payment_type="Receive", paid_from_account_currency="EUR",
			source_exchange_rate=1.1, paid_amount=50)
		pay = dict(doctype="Payment Entry", payment_type="Pay", paid_to_account_currency="USD", target_exchange_rate=1,
			received_amount=120)
		self.assertEqual(self.expected(receive, "Payment"), 50)
		self.assertEqual(self.expected(pay, "JournalEntry"), 120)

	def test_journal_entry_in_company_currency_only(self):
		je = dict(doctype="Journal Entry", company="Test Co", total_debit=250)
		self.assertEqual(self.expected(je, "JournalEntry"), 250)
		self.assertEqual(self.expected(je, "JournalEntry", {"CurrencyRef": {"value": "USD"}}), 250)
		self.assertIsNone(self.expected(je, "JournalEntry", {"CurrencyRef": {"value": "EUR"}}))


class TestTrackPush(Base):
	"""The check runs once, at the end of the outermost tracked push, after resolve."""

	def setUp(self):
		super().setUp()
		self.resolve = self.patch("quickbooks_connector.core.issues.resolve")
		self.patch("quickbooks_connector.core.issues._push_failed")

	def push(self, result=None, error=None, total=105.4):
		@qb_issues.track_push("Sales Invoice")
		def fake_push(name):
			pushed(total=total)
			if error:
				raise error
			return result

		return fake_push("SINV-1")

	def test_success_resolves_then_warns(self):
		order = mock.Mock()
		order.attach_mock(self.resolve, "resolve")
		order.attach_mock(self.record_failure, "record_failure")
		self.push({"qb_invoice_id": "1079"})
		self.assertEqual([c[0] for c in order.mock_calls], ["resolve", "record_failure"])

	def test_failure_checks_nothing(self):
		with self.assertRaises(frappe.ValidationError):
			self.push(error=frappe.ValidationError("refused"))
		self.push({"success": False, "error": "refused"})
		self.record_failure.assert_not_called()
		self.assertEqual(qb_totals.check_pushed(), [])

	def test_skipped_push_checks_nothing(self):
		self.push({"status": "skipped"})
		self.record_failure.assert_not_called()


class TestNoAutomaticRetry(unittest.TestCase):
	def upsert(self, direction):
		with mock.patch("frappe.db.get_value", return_value=None), \
				mock.patch("frappe.get_doc") as get_doc:
			qb_issues._upsert(dict(direction=direction, message="Total check: ...", reference_doctype="Sales Invoice",
				reference_name="SINV-1", status="Partial", error_type="Total Mismatch"))
		return get_doc.call_args.args[0]

	def test_push_total_mismatch_waits_for_a_person(self):
		self.assertIsNone(self.upsert("Push")["next_retry_at"])

	def test_pull_total_mismatch_keeps_its_retry(self):
		self.assertIsNotNone(self.upsert("Pull")["next_retry_at"])


def journal(*lines):
	"""A QuickBooks JournalEntry as read back: TotalAmt 0, (posting type, amount) lines."""
	return [{"DetailType": "JournalEntryLineDetail", "Amount": amount,
		"JournalEntryLineDetail": {"PostingType": posting}} for posting, amount in lines]


class TestJournalTotal(Base):
	"""Issue #71: QuickBooks returns TotalAmt 0 for every JournalEntry."""

	def setUp(self):
		super().setUp()
		self.docs[("Journal Entry", "JV-1")] = frappe._dict(doctype="Journal Entry", name="JV-1", company="Test Co",
			total_debit=300)
		self.docs[("Payment Entry", "PE-1")] = frappe._dict(doctype="Payment Entry", name="PE-1", payment_type="Pay",
			paid_to_account_currency="USD", target_exchange_rate=1, received_amount=30)

	def test_journal_entry_matching_debit_lines_is_not_flagged(self):
		pushed("Journal Entry", "JV-1", "JournalEntry", total=0, Line=journal(("Debit", 300), ("Credit", 300)))
		self.assertEqual(qb_totals.check_pushed(), [])
		self.record_failure.assert_not_called()

	def test_supplier_advance_and_cash_payment_journals_are_not_flagged(self):
		pushed("Payment Entry", "PE-1", "JournalEntry", total=0, Line=journal(("Debit", 30), ("Credit", 30)))
		self.assertEqual(qb_totals.check_pushed(), [])
		self.docs[("Payment Entry", "PE-1")].received_amount = 20
		pushed("Payment Entry", "PE-1", "JournalEntry", total=0, Line=journal(("Credit", 20), ("Debit", 20)))
		self.assertEqual(qb_totals.check_pushed(), [])
		self.record_failure.assert_not_called()

	def test_split_debit_lines_are_added(self):
		pushed("Journal Entry", "JV-1", "JournalEntry", total=0,
			Line=journal(("Debit", 200), ("Debit", 100), ("Credit", 300)))
		self.assertEqual(qb_totals.check_pushed(), [])

	def test_a_real_journal_difference_is_still_flagged(self):
		pushed("Journal Entry", "JV-1", "JournalEntry", total=0, Line=journal(("Debit", 250), ("Credit", 250)))
		found = qb_totals.check_pushed()
		self.assertEqual(len(found), 1)
		self.assertIn("JournalEntry 1079 total is 250.00, ERPNext total is 300.00 (difference -50.00)", found[0][2])

	def test_other_entities_still_use_total_amt(self):
		self.assertEqual(qb_totals.actual_total("Invoice", {"TotalAmt": 95.4, "Line": journal(("Debit", 1))}), 95.4)
