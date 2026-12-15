"""QuickBooks JournalEntry -> ERPNext Journal Entry (pull).

Real ERPNext documents, rolled back after each test. QuickBooks answers only
account lookups from a fake client; any other HTTP call fails the test.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.utils import flt, today

from quickbooks_connector import qb_entity_map, qb_journal_pull

CO = "US Test Co"
EXPENSE, RECEIVABLE = "Advertising - UTC", "Debtors - UTC"


class FakeApi:
	"""Answers account/<id> only."""

	TYPES = {"ar": ("Accounts Receivable (A/R)", "Accounts Receivable"), "exp": ("Advertising", "Expense")}

	def make_request(self, endpoint, **kwargs):
		"""
		Fake QuickBooks read of an account.

		Parameters:
			endpoint (str, required): account/<id>.

		Returns:
			dict: {"Account": {...}}.
		"""
		kind = endpoint.split("/")[-1].split("-")[0]
		if not endpoint.startswith("account/") or kind not in self.TYPES:
			raise AssertionError(f"unexpected QuickBooks call {endpoint}")
		name, account_type = self.TYPES[kind]
		return {"Account": {"Id": endpoint.split("/")[-1], "Name": name, "AccountType": account_type}}


def _line(account_id, posting, amount, customer_id=None):
	"""
	A QuickBooks journal line.

	Parameters:
		account_id (str, required): AccountRef value.
		posting (str, required): Debit or Credit.
		amount (float, required): Amount.
		customer_id (str, optional): Customer entity id.

	Returns:
		dict: The line.
	"""
	detail = {"PostingType": posting, "AccountRef": {"value": account_id, "name": account_id}}
	if customer_id:
		detail["Entity"] = {"Type": "Customer", "EntityRef": {"value": customer_id, "name": "x"}}
	return {"Amount": amount, "DetailType": "JournalEntryLineDetail", "JournalEntryLineDetail": detail}


class TestJournalPull(unittest.TestCase):
	def setUp(self):
		if not frappe.db.exists("Company", CO) or not frappe.db.exists("Account", EXPENSE):
			self.skipTest(f"needs company {CO}")
		frappe.flags.in_quickbooks_pull = True
		self.patches = [mock.patch("requests.request", side_effect=AssertionError("HTTP called")),
			mock.patch("quickbooks_connector.api.log_action")]
		for p in self.patches:
			p.start()
		tag = frappe.generate_hash(length=8)
		self.exp_id, self.ar_id, self.qb_id = f"exp-{tag}", f"ar-{tag}", f"je-{tag}"
		frappe.get_doc({"doctype": "QuickBooks Entity Map", "reference_doctype": "Account", "reference_name": EXPENSE,
			"qbo_entity": "Account", "qbo_id": self.exp_id, "status": "Linked", "origin": "QuickBooks"}).insert(ignore_permissions=True)
		self.customer = frappe.get_doc({"doctype": "Customer", "customer_name": f"JE Pull {tag}",
			"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
			"territory": frappe.db.get_value("Territory", {"is_group": 0}, "name") or "All Territories"}).insert(ignore_permissions=True).name
		self.ctx = SimpleNamespace(company=CO, api=FakeApi(), note=mock.Mock(), ensure_party=lambda spec, ref: self.customer)

	def tearDown(self):
		for p in self.patches:
			p.stop()
		frappe.flags.in_quickbooks_pull = False
		frappe.db.rollback()

	def _record(self, amount=30, token="0", date=None):
		return {"Id": self.qb_id, "SyncToken": token, "TxnDate": date or today(), "DocNumber": "QB-JE-1",
			"Line": [_line(self.exp_id, "Debit", amount), _line(self.ar_id, "Credit", amount, customer_id="1")]}

	def _pulled(self, docstatus=1):
		return frappe.get_all("Journal Entry", filters={"quickbooks_id": self.qb_id, "docstatus": docstatus},
			fields=["name", "amended_from"])

	def _bucket(self):
		return self.ctx.note.call_args.args[0]

	def test_new_journal_is_created_with_party_and_accounts(self):
		qb_journal_pull.apply_journal(self.ctx, self._record())
		[row] = self._pulled()
		je = frappe.get_doc("Journal Entry", row.name)
		self.assertEqual(self._bucket(), "created")
		self.assertEqual(sorted((r.account, r.party or "", flt(r.debit), flt(r.credit)) for r in je.accounts),
			[(EXPENSE, "", 30, 0), (RECEIVABLE, self.customer, 0, 30)])
		self.assertEqual(je.quickbooks_entity, "JournalEntry")
		self.assertEqual(frappe.db.get_value("QuickBooks Entity Map", {"qbo_entity": "JournalEntry", "qbo_id": self.qb_id}, "origin"), "QuickBooks")

	def test_same_token_is_skipped(self):
		qb_journal_pull.apply_journal(self.ctx, self._record())
		qb_journal_pull.apply_journal(self.ctx, self._record())
		self.assertEqual(self._bucket(), "skipped")
		self.assertEqual(len(self._pulled()), 1)

	def test_edit_without_financial_change_only_updates_the_token(self):
		qb_journal_pull.apply_journal(self.ctx, self._record())
		qb_journal_pull.apply_journal(self.ctx, self._record(token="1"))
		[row] = self._pulled()
		self.assertEqual(self._bucket(), "updated")
		self.assertIsNone(row.amended_from)
		self.assertEqual(frappe.db.get_value("Journal Entry", row.name, "quickbooks_sync_token"), "1")

	def test_financial_edit_cancels_and_amends(self):
		qb_journal_pull.apply_journal(self.ctx, self._record())
		[first] = self._pulled()
		qb_journal_pull.apply_journal(self.ctx, self._record(amount=40, token="1"))
		[new] = self._pulled()
		self.assertEqual(new.amended_from, first.name)
		self.assertEqual(frappe.db.get_value("Journal Entry", first.name, "docstatus"), 2)
		self.assertEqual(flt(frappe.db.get_value("Journal Entry", new.name, "total_debit")), 40)

	def test_deleted_in_quickbooks_cancels(self):
		qb_journal_pull.apply_journal(self.ctx, self._record())
		[row] = self._pulled()
		qb_journal_pull.cancel_deleted(self.ctx, {"Id": self.qb_id, "status": "Deleted"})
		self.assertEqual(frappe.db.get_value("Journal Entry", row.name, "docstatus"), 2)

	def test_own_journals_are_skipped(self):
		for doctype, name, origin in (("Payment Entry", "ACC-PAY-X", "ERPNext"), ("Journal Entry", "ACC-JV-X", "ERPNext")):
			frappe.db.delete("QuickBooks Entity Map", {"qbo_entity": "JournalEntry", "qbo_id": self.qb_id})
			row = frappe.get_doc({"doctype": "QuickBooks Entity Map", "reference_doctype": doctype, "reference_name": name,
				"qbo_entity": "JournalEntry", "qbo_id": self.qb_id, "status": "Linked", "origin": origin,
				"realm_id": qb_entity_map.realm_id()})
			row.flags.ignore_links = True
			row.insert(ignore_permissions=True)
			qb_journal_pull.apply_journal(self.ctx, self._record())
			self.assertEqual(self._bucket(), "skipped")
			self.assertEqual(self._pulled(), [])

	def test_receivable_line_without_customer_fails(self):
		record = self._record()
		del record["Line"][1]["JournalEntryLineDetail"]["Entity"]
		with self.assertRaises(frappe.ValidationError):
			qb_journal_pull.apply_journal(self.ctx, record)
