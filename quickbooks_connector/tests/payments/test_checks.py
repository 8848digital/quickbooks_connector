# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Payment Entry rules of QuickBooks (qb_payment_checks): warning on save,
failure of the push. Settings and account types are mocked; nothing is
written."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.payments import checks as pc

M = "quickbooks_connector.payments.checks"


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
		self.assertIn("one foreign currency", found[0].rule)
		self.assertEqual(found[0].fix, "use an account in USD")

	def test_eur_customer_into_eur_account_passes(self):
		doc = payment(paid_from_account_currency="EUR", paid_to="Petty Cash EUR - C", paid_to_account_currency="EUR")
		self.assertEqual(pc.problems(doc), [])

	def test_eur_customer_into_usd_account_passes(self):
		self.assertEqual(pc.problems(payment(paid_from_account_currency="EUR")), [])

	def test_eur_customer_into_gbp_account_is_refused(self):
		doc = payment(paid_from_account_currency="EUR", paid_to="Bank GBP - C", paid_to_account_currency="GBP")
		found = pc.problems(doc)
		self.assertEqual(len(found), 1)
		self.assertEqual(found[0].fix, "use an account in USD or EUR")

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
		self.assertIn("Credit Card", found[0].rule)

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
		self.assertIn("one foreign currency per transfer", found[0].rule)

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
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=settings):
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



class TestWarningAndPush(unittest.TestCase):
	"""Submit is never blocked: save warns, the push fails with the fix (#34)."""

	def setUp(self):
		for p in (mock.patch("frappe.get_cached_value", return_value="USD"),
				mock.patch(f"{M}.qbo_account_type", return_value="Bank")):
			p.start()
			self.addCleanup(p.stop)
		self.eur = payment(name="ACC-PAY-T-1", docstatus=0, paid_to="Petty Cash EUR - C", paid_to_account_currency="EUR")

	def test_save_of_a_draft_warns_without_stopping(self):
		with mock.patch(f"{M}.applies", return_value=True), mock.patch("frappe.msgprint") as msgprint:
			pc.validate(self.eur)
		msgprint.assert_called_once()
		self.assertEqual(msgprint.call_args.kwargs["indicator"], "orange")
		self.assertIn("use an account in USD", msgprint.call_args.args[0])

	def test_submit_does_not_warn_or_stop(self):
		self.eur.docstatus = 1
		with mock.patch(f"{M}.applies", return_value=True), mock.patch("frappe.msgprint") as msgprint:
			pc.validate(self.eur)
		msgprint.assert_not_called()

	def test_no_warning_when_not_applied(self):
		with mock.patch(f"{M}.applies", return_value=False), mock.patch("frappe.msgprint") as msgprint:
			pc.validate(self.eur)
		msgprint.assert_not_called()

	def test_no_warning_for_an_accepted_payment(self):
		with mock.patch(f"{M}.applies", return_value=True), mock.patch("frappe.msgprint") as msgprint:
			pc.validate(payment(docstatus=0))
		msgprint.assert_not_called()

	def test_push_check_states_rule_and_fix(self):
		with self.assertRaises(pc.QuickBooksRule) as caught:
			pc.check_before_push(self.eur)
		message = str(caught.exception)
		self.assertIn("QuickBooks rule: QuickBooks accepts only one foreign currency per payment.", message)
		self.assertIn("How to fix: cancel ACC-PAY-T-1, amend it, use an account in USD, and submit it again.", message)

	def test_push_check_passes_an_accepted_payment(self):
		pc.check_before_push(payment(name="ACC-PAY-T-2"))


class TestAccountType(unittest.TestCase):
	def test_account_link_type_wins(self):
		with mock.patch("frappe.db.get_value", return_value="Credit Card"):
			self.assertEqual(pc.qbo_account_type("Mastercard - C"), "Credit Card")

	def test_falls_back_to_local_mapping(self):
		with mock.patch("frappe.db.get_value", return_value=None), \
				mock.patch("frappe.get_cached_doc", return_value=SimpleNamespace()), \
				mock.patch("quickbooks_connector.masters.accounts.qbo_account_type_for", return_value="Bank"):
			self.assertEqual(pc.qbo_account_type("Checking - C"), "Bank")


class TestRuleIssue(unittest.TestCase):
	"""#34: a "QuickBooks rule" Sync Issue never retries by itself and closes when the payment is cancelled.
	Real Sync Issue rows on the test site, removed afterwards."""

	NAME = "ACC-PAY-RULE-TEST-1"

	def tearDown(self):
		frappe.db.rollback()
		for name in frappe.get_all("QuickBooks Sync Issue", filters={"reference_name": self.NAME}, pluck="name"):
			frappe.delete_doc("QuickBooks Sync Issue", name, force=True, ignore_permissions=True)
		frappe.db.commit()

	def record(self, message):
		from quickbooks_connector.core import issues as qb_issues

		qb_issues.record_failure("Push", message, reference_doctype="Payment Entry", reference_name=self.NAME)
		return frappe.get_all("QuickBooks Sync Issue", filters={"reference_name": self.NAME, "resolution": "Open"},
			fields=["name", "next_retry_at", "attempts", "resolution"])[0]

	def test_rule_issue_has_no_next_retry(self):
		issue = self.record("QuickBooks rule: QuickBooks accepts only one foreign currency per payment. How to fix: …")
		self.assertIsNone(issue.next_retry_at)
		again = self.record("QuickBooks rule: QuickBooks accepts only one foreign currency per payment. How to fix: …")
		self.assertEqual((again.name, again.attempts, again.next_retry_at), (issue.name, 2, None))

	def test_other_failure_still_retries(self):
		self.assertIsNotNone(self.record("QuickBooks error 6000: something").next_retry_at)

	def test_cancel_closes_the_rule_issue(self):
		issue = self.record("QuickBooks rule: QuickBooks can't deposit a customer payment into a credit card account.")
		pc.on_cancel(frappe._dict(doctype="Payment Entry", name=self.NAME))
		self.assertEqual(frappe.db.get_value("QuickBooks Sync Issue", issue.name, "resolution"), "Resolved")

	def test_cancel_leaves_other_issues_open(self):
		issue = self.record("QuickBooks error 6000: something")
		pc.on_cancel(frappe._dict(doctype="Payment Entry", name=self.NAME))
		self.assertEqual(frappe.db.get_value("QuickBooks Sync Issue", issue.name, "resolution"), "Open")
