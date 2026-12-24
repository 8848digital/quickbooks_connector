# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Employee as a party (masters.employee_party, masters.employee_payment,
#104): Journal Entry rows both ways, deposits and expenses pulled, Payment
Entries pushed as a Check or a Deposit. Everything is mocked."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.payments import push as qb_payment_push
from quickbooks_connector.masters import employee_party as party
from quickbooks_connector.masters import employee_payment as pay

ACCOUNTS = {
	"Employee Advances - UTC": {"Id": "40", "Name": "Employee Advances", "AccountType": "Other Current Asset"},
	"Creditors - UTC": {"Id": "33", "Name": "Accounts Payable (A/P)", "AccountType": "Accounts Payable"},
	"Checking - UTC": {"Id": "35", "Name": "Checking", "AccountType": "Bank"},
	"Visa - UTC": {"Id": "41", "Name": "Visa", "AccountType": "Credit Card"},
	"Petty Loan - UTC": {"Id": "42", "Name": "Loan", "AccountType": "Other Current Liability"},
}


def qbo_account_for(api, settings, account, create=False):
	"""QuickBooks account of the test accounts."""
	return ACCOUNTS[account]


class TestJournal(unittest.TestCase):
	def setUp(self):
		mock.patch("quickbooks_connector.masters.accounts.qbo_account_for", side_effect=qbo_account_for).start()
		self.ensure = mock.patch("quickbooks_connector.masters.employee_push.ensure", return_value="71").start()

	def tearDown(self):
		mock.patch.stopall()

	def test_employee_row_gets_the_employee_entity(self):
		row = frappe._dict(account="Employee Advances - UTC", party_type="Employee", party="HR-EMP-00007")
		self.assertEqual(party.journal_entity(row, None, None), {"Type": "Employee", "EntityRef": {"value": "71"}})

	def test_employee_on_quickbooks_ap_is_refused_with_the_fix(self):
		row = frappe._dict(account="Creditors - UTC", party_type="Employee", party="HR-EMP-00007")
		with self.assertRaisesRegex(qb_payment_push.NotSupported, "Account Links"):
			party.journal_entity(row, None, None)
		self.ensure.assert_not_called()

	def test_push_sends_the_row_with_the_employee(self):
		from quickbooks_connector.journals import push as qb_journal_push

		je = frappe._dict(accounts=[
			frappe._dict(account="Employee Advances - UTC", party_type="Employee", party="HR-EMP-00007",
				debit_in_account_currency=100, credit_in_account_currency=0, account_currency="USD"),
			frappe._dict(account="Checking - UTC", party_type=None, party=None, debit_in_account_currency=0,
				credit_in_account_currency=100, account_currency="USD")])
		with mock.patch("quickbooks_connector.masters.classes.state", return_value=None), \
			mock.patch("quickbooks_connector.masters.classes.add_line_class", side_effect=lambda line, *a: line):
			lines = getattr(qb_journal_push, "__lines")(je, None, None)
		self.assertEqual(lines[0]["JournalEntryLineDetail"]["Entity"], {"Type": "Employee", "EntityRef": {"value": "71"}})
		self.assertNotIn("Entity", lines[1]["JournalEntryLineDetail"])

	def test_party_id_for_the_pull_comparison(self):
		with mock.patch("quickbooks_connector.masters.employee.linked_id", return_value="71"):
			self.assertEqual(party.party_id(frappe._dict(party_type="Employee", party="HR-EMP-00007")), "71")
		with mock.patch("quickbooks_connector.masters.employee.linked_id", return_value=None):
			self.assertEqual(party.party_id(frappe._dict(party_type="Employee", party="HR-EMP-00007")), "")


class TestPull(unittest.TestCase):
	def setUp(self):
		self.ensure = mock.patch("quickbooks_connector.masters.employee_pull.ensure", return_value="HR-EMP-00007").start()
		self.ctx = SimpleNamespace(api="api")

	def tearDown(self):
		mock.patch.stopall()

	def test_party_of_entity_and_entity_ref(self):
		journal = {"Type": "Employee", "EntityRef": {"value": "71", "name": "Ann Lee"}}
		self.assertEqual(party.party(self.ctx, journal), ("Employee", "HR-EMP-00007"))
		self.assertEqual(party.party(self.ctx, {"type": "EMPLOYEE", "value": "71"}), ("Employee", "HR-EMP-00007"))
		self.ensure.assert_called_with("api", {"type": "EMPLOYEE", "value": "71"})
		self.assertIsNone(party.party(self.ctx, {"Type": "Customer", "EntityRef": {"value": "5"}}))
		self.assertIsNone(party.party(self.ctx, None))

	def test_journal_pull_takes_the_employee(self):
		from quickbooks_connector.journals import pull as qb_journal_pull

		detail = {"Entity": {"Type": "Employee", "EntityRef": {"value": "71"}}}
		self.assertEqual(getattr(qb_journal_pull, "__party")(self.ctx, detail), ("Employee", "HR-EMP-00007"))

	def test_deposit_pull_takes_the_employee(self):
		from quickbooks_connector.journals import bank_journals as qb_bank_journals

		self.assertEqual(qb_bank_journals.party_of(self.ctx, {"type": "Employee", "value": "71"}),
			("Employee", "HR-EMP-00007"))

	def test_expense_payee(self):
		je = frappe._dict(pay_to_recd_from=None, accounts=[frappe._dict(account="Advertising - UTC", party=None),
			frappe._dict(account="Employee Payable - UTC", party=None)])
		types = {"Advertising - UTC": "", "Employee Payable - UTC": "Payable"}
		with mock.patch("frappe.get_cached_value", side_effect=lambda dt, name, field: types[name]), \
			mock.patch("frappe.db.get_value", return_value="Ann Lee"):
			party.mark_payee(self.ctx, je, {"EntityRef": {"type": "Employee", "value": "71"}})
		self.assertEqual(je.pay_to_recd_from, "Ann Lee")
		self.assertIsNone(je.accounts[0].party)
		self.assertEqual((je.accounts[1].party_type, je.accounts[1].party), ("Employee", "HR-EMP-00007"))

	def test_expense_without_employee_is_left_alone(self):
		je = frappe._dict(pay_to_recd_from=None, accounts=[])
		party.mark_payee(self.ctx, je, {"EntityRef": {"type": "Customer", "value": "5"}})
		self.assertIsNone(je.pay_to_recd_from)


def payment_entry(**overrides):
	"""
	A Payment Entry stand-in paying an employee.

	Returns:
		frappe._dict
	"""
	pe = frappe._dict(name="ACC-PAY-2026-00900", doctype="Payment Entry", payment_type="Pay", party_type="Employee",
		party="HR-EMP-00007", company="US Test Co", posting_date="2026-12-20", paid_from="Checking - UTC",
		paid_to="Employee Advances - UTC", paid_amount=250, received_amount=250, paid_from_account_currency="USD",
		paid_to_account_currency="USD", taxes=[], deductions=[], remarks="Travel advance", reference_no="",
		quickbooks_id=None)
	pe.update(overrides)
	return pe


class TestPayment(unittest.TestCase):
	def setUp(self):
		mock.patch("quickbooks_connector.masters.accounts.qbo_account_for", side_effect=qbo_account_for).start()
		mock.patch("frappe.get_cached_value", return_value="USD").start()

	def tearDown(self):
		mock.patch.stopall()

	def test_applies_only_to_employee_pay_and_receive(self):
		self.assertTrue(pay.applies(payment_entry()))
		self.assertTrue(pay.applies(payment_entry(payment_type="Receive")))
		self.assertFalse(pay.applies(payment_entry(party_type="Customer")))

	def test_pay_is_a_check_with_the_employee(self):
		data = pay.payload(payment_entry(), None, None, "71")
		self.assertEqual((data["PaymentType"], data["AccountRef"], data["EntityRef"]), ("Check", {"value": "35"},
			{"value": "71", "type": "Employee"}))
		self.assertEqual(data["Line"][0]["AccountBasedExpenseLineDetail"]["AccountRef"], {"value": "40"})
		self.assertEqual(data["Line"][0]["Amount"], 250)

	def test_card_payment(self):
		self.assertEqual(pay.payload(payment_entry(paid_from="Visa - UTC"), None, None, "71")["PaymentType"], "CreditCard")

	def test_receive_is_a_deposit_with_the_employee(self):
		pe = payment_entry(payment_type="Receive", paid_from="Employee Advances - UTC", paid_to="Checking - UTC")
		data = pay.payload(pe, None, None, "71")
		self.assertEqual(data["DepositToAccountRef"], {"value": "35"})
		self.assertEqual(data["Line"][0]["DepositLineDetail"], {"AccountRef": {"value": "40"},
			"Entity": {"value": "71", "type": "Employee"}})

	def test_quickbooks_ap_and_non_bank_are_refused(self):
		with self.assertRaises(qb_payment_push.NotSupported):
			pay.payload(payment_entry(paid_to="Creditors - UTC"), None, None, "71")
		with self.assertRaisesRegex(frappe.ValidationError, "Bank or Credit Card"):
			pay.payload(payment_entry(paid_from="Petty Loan - UTC"), None, None, "71")

	def test_foreign_currency_and_deductions_are_refused(self):
		with self.assertRaisesRegex(qb_payment_push.NotSupported, "currency"):
			getattr(pay, "__check")(payment_entry(paid_from_account_currency="EUR"))
		with self.assertRaisesRegex(qb_payment_push.NotSupported, "deductions"):
			getattr(pay, "__check")(payment_entry(deductions=[frappe._dict(amount=5)]))

	def test_push_creates_once(self):
		saved = {"Id": "1500", "SyncToken": "0"}
		with mock.patch("quickbooks_connector.payments.push.main_row", return_value=None), \
			mock.patch("quickbooks_connector.masters.employee_push.ensure", return_value="71"), \
			mock.patch("quickbooks_connector.payments.push._post", return_value=saved) as post, \
			mock.patch("quickbooks_connector.payments.push._saved") as mark, \
			mock.patch("quickbooks_connector.payments.push._log"):
			pe = payment_entry()
			pe.add_comment = mock.Mock()
			result = pay.push(pe, None, None)
		self.assertEqual((result["status"], result["entity"]), ("synced", "Purchase"))
		self.assertEqual(post.call_args.args[1], "Purchase")
		mark.assert_called_once_with(pe, "Purchase", saved, "Main")
		with mock.patch("quickbooks_connector.payments.push.main_row",
				return_value=frappe._dict(status="Linked", qbo_entity="Purchase", qbo_id="1500")):
			self.assertEqual(pay.push(payment_entry(), None, None)["status"], "skipped")
