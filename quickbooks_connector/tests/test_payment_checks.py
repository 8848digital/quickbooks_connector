# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Payment Entry checks before submit (qb_payment_checks). Settings and
account types are mocked; nothing is written."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector import qb_payment_checks as pc

M = "quickbooks_connector.qb_payment_checks"


def payment(**kw):
	"""A Payment Entry stand-in for company "US Test Co" (USD)."""
	base = dict(company="C", posting_date="2026-12-17", payment_type="Receive", party_type="Customer",
		party="Cust", paid_from="Debtors - C", paid_to="Checking - C", paid_from_account_currency="USD",
		paid_to_account_currency="USD", flags=frappe._dict())
	base.update(kw)
	return SimpleNamespace(**base)


class TestPaymentChecks(unittest.TestCase):
	def setUp(self):
		patches = [
			mock.patch("frappe.get_cached_value", return_value="USD"),
			mock.patch(f"{M}.qbo_account_type", return_value="Bank"),
		]
		self.type = None
		for p in patches:
			started = p.start()
			self.addCleanup(p.stop)
			if p.attribute == "qbo_account_type":
				self.type = started

	def test_home_currency_receipt_passes(self):
		self.assertEqual(pc.problems(payment()), [])

	def test_usd_customer_into_eur_account_is_refused(self):
		found = pc.problems(payment(paid_to="Petty Cash EUR - C", paid_to_account_currency="EUR"))
		self.assertEqual(len(found), 1)
		self.assertIn("one foreign currency", found[0])
		self.assertIn("use an account in USD.", found[0])

	def test_eur_customer_into_eur_account_passes(self):
		doc = payment(paid_from_account_currency="EUR", paid_to="Petty Cash EUR - C", paid_to_account_currency="EUR")
		self.assertEqual(pc.problems(doc), [])

	def test_eur_customer_into_usd_account_passes(self):
		self.assertEqual(pc.problems(payment(paid_from_account_currency="EUR")), [])

	def test_eur_customer_into_gbp_account_is_refused(self):
		doc = payment(paid_from_account_currency="EUR", paid_to="Bank GBP - C", paid_to_account_currency="GBP")
		found = pc.problems(doc)
		self.assertEqual(len(found), 1)
		self.assertIn("use an account in USD or EUR.", found[0])

	def test_supplier_payment_from_other_foreign_account_is_refused(self):
		doc = payment(payment_type="Pay", party_type="Supplier", paid_from="Bank EUR - C",
			paid_from_account_currency="EUR", paid_to="Creditors GBP - C", paid_to_account_currency="GBP")
		self.assertEqual(len(pc.problems(doc)), 1)

	def test_supplier_payment_from_credit_card_passes(self):
		self.type.return_value = "Credit Card"
		doc = payment(payment_type="Pay", party_type="Supplier", paid_from="Mastercard - C", paid_to="Creditors - C")
		self.assertEqual(pc.problems(doc), [])

	def test_customer_receipt_into_credit_card_is_refused(self):
		self.type.return_value = "Credit Card"
		found = pc.problems(payment(paid_to="Mastercard - C"))
		self.assertEqual(len(found), 1)
		self.assertIn("Credit Card", found[0])

	def test_customer_refund_from_credit_card_passes(self):
		self.type.return_value = "Credit Card"
		doc = payment(payment_type="Pay", paid_from="Mastercard - C", paid_to="Debtors - C")
		self.assertEqual(pc.problems(doc), [])

	def test_other_party_types_are_not_checked(self):
		doc = payment(party_type="Employee", paid_to_account_currency="EUR")
		self.assertEqual(pc.problems(doc), [])

	def test_transfer_between_two_foreign_currencies_is_refused(self):
		doc = payment(payment_type="Internal Transfer", party_type=None, party=None, paid_from="Bank EUR - C",
			paid_from_account_currency="EUR", paid_to="Bank GBP - C", paid_to_account_currency="GBP")
		found = pc.problems(doc)
		self.assertEqual(len(found), 1)
		self.assertIn("one foreign currency per transfer", found[0])

	def test_transfer_with_home_currency_side_passes(self):
		doc = payment(payment_type="Internal Transfer", party_type=None, party=None,
			paid_from_account_currency="EUR", paid_to_account_currency="USD")
		self.assertEqual(pc.problems(doc), [])

	def test_transfer_same_foreign_currency_passes(self):
		doc = payment(payment_type="Internal Transfer", party_type=None, party=None,
			paid_from_account_currency="EUR", paid_to_account_currency="EUR")
		self.assertEqual(pc.problems(doc), [])


class TestApplies(unittest.TestCase):
	def settings(self, **kw):
		base = dict(is_connected=1, company="C", sync_start_date=None)
		base.update(kw)
		return frappe._dict(base)

	def run_applies(self, doc, settings):
		with mock.patch("quickbooks_connector.api.get_settings", return_value=settings):
			return pc.applies(doc)

	def test_connected_company_applies(self):
		self.assertTrue(self.run_applies(payment(), self.settings()))

	def test_not_connected_skips(self):
		self.assertFalse(self.run_applies(payment(), self.settings(is_connected=0)))

	def test_other_company_skips(self):
		self.assertFalse(self.run_applies(payment(company="Other"), self.settings()))

	def test_before_sync_start_skips(self):
		self.assertFalse(self.run_applies(payment(), self.settings(sync_start_date="2027-01-01")))

	def test_pulled_document_skips(self):
		doc = payment(flags=frappe._dict(from_quickbooks=True))
		self.assertFalse(self.run_applies(doc, self.settings()))

	def test_pull_in_progress_skips(self):
		frappe.flags.in_quickbooks_pull = True
		try:
			self.assertFalse(self.run_applies(payment(), self.settings()))
		finally:
			frappe.flags.in_quickbooks_pull = False

	def test_before_submit_throws_with_message(self):
		doc = payment(paid_to="Petty Cash EUR - C", paid_to_account_currency="EUR")
		with mock.patch(f"{M}.applies", return_value=True), mock.patch("frappe.get_cached_value", return_value="USD"), \
				mock.patch(f"{M}.qbo_account_type", return_value="Bank"):
			with self.assertRaises(frappe.ValidationError) as caught:
				pc.before_submit(doc)
		self.assertIn("Petty Cash EUR - C", str(caught.exception))

	def test_before_submit_passes_when_not_applied(self):
		doc = payment(paid_to_account_currency="EUR")
		with mock.patch(f"{M}.applies", return_value=False):
			pc.before_submit(doc)


class TestAccountType(unittest.TestCase):
	def test_account_link_type_wins(self):
		with mock.patch("frappe.db.get_value", return_value="Credit Card"):
			self.assertEqual(pc.qbo_account_type("Mastercard - C"), "Credit Card")

	def test_falls_back_to_local_mapping(self):
		with mock.patch("frappe.db.get_value", return_value=None), \
				mock.patch("frappe.get_cached_doc", return_value=SimpleNamespace()), \
				mock.patch("quickbooks_connector.qb_accounts.qbo_account_type_for", return_value="Bank"):
			self.assertEqual(pc.qbo_account_type("Checking - C"), "Bank")
