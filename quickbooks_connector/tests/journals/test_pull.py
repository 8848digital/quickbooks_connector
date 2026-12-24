"""QuickBooks JournalEntry -> ERPNext Journal Entry (pull).

Real ERPNext documents, rolled back after each test. QuickBooks answers only
account lookups from a fake client; any other HTTP call fails the test.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.utils import flt, today

from quickbooks_connector.core import entity_map as qb_entity_map
from quickbooks_connector.journals import pull as qb_journal_pull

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
			mock.patch("quickbooks_connector.core.sync_log.log_action")]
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

	def test_payment_entry_journals_are_skipped(self):
		row = frappe.get_doc({"doctype": "QuickBooks Entity Map", "reference_doctype": "Payment Entry",
			"reference_name": "ACC-PAY-X", "qbo_entity": "JournalEntry", "qbo_id": self.qb_id, "status": "Linked",
			"origin": "ERPNext", "realm_id": qb_entity_map.realm_id()})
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


class TestPushedJournalEdit(TestJournalPull):
	"""#78: a Journal Entry made in ERPNext and pushed, then edited in QuickBooks."""

	def setUp(self):
		super().setUp()
		self.alt = frappe.db.get_value("Account", {"company": CO, "root_type": "Expense", "is_group": 0,
			"account_type": "", "name": ["!=", EXPENSE]}, "name")
		if not self.alt:
			self.skipTest("needs a second expense account")
		frappe.get_doc({"doctype": "QuickBooks Entity Map", "reference_doctype": "Account", "reference_name": RECEIVABLE,
			"qbo_entity": "Account", "qbo_id": self.ar_id, "status": "Linked", "origin": "QuickBooks"}).insert(ignore_permissions=True)
		frappe.db.set_value("Customer", self.customer, "quickbooks_id", "1")
		# the ERPNext account is linked to the same QuickBooks account as EXPENSE (Account Links)
		self.ctx.settings = frappe._dict(account_links=[frappe._dict(erpnext_account=self.alt, qbo_account_id=self.exp_id)])
		self.cost_center = frappe.get_cached_value("Company", CO, "cost_center")
		self.issue = mock.patch("quickbooks_connector.core.issues.record_failure").start()
		self.remove = mock.patch("quickbooks_connector.journals.push.remove_from_quickbooks").start()
		self.addCleanup(mock.patch.stopall)
		self.je = self._pushed_journal()

	def _pushed_journal(self, reference=None):
		"""A submitted Journal Entry pushed as JournalEntry self.qb_id (SyncToken 0); reference: set on its
		receivable row afterwards (as an allocation would)."""
		receivable = {"account": RECEIVABLE, "party_type": "Customer", "party": self.customer, "credit_in_account_currency": 30}
		je = frappe.get_doc({"doctype": "Journal Entry", "company": CO, "posting_date": today(),
			"voucher_type": "Journal Entry", "user_remark": "December rent",
			"accounts": [{"account": self.alt, "debit_in_account_currency": 30, "cost_center": self.cost_center,
				"user_remark": "rent row"}, receivable]})
		je.flags.ignore_permissions = True
		je.insert()
		je.submit()
		if reference:
			frappe.db.set_value("Journal Entry Account", je.accounts[1].name, reference)
		frappe.db.set_value("Journal Entry", je.name, {"quickbooks_id": self.qb_id, "quickbooks_entity": "JournalEntry",
			"quickbooks_sync_token": "0"})
		frappe.db.delete("QuickBooks Entity Map", {"qbo_entity": "JournalEntry", "qbo_id": self.qb_id})
		qb_entity_map.record("Journal Entry", je.name, "JournalEntry", {"Id": self.qb_id, "SyncToken": "0"}, "Push",
			origin="ERPNext", role="Main")
		return frappe.get_doc("Journal Entry", je.name)

	def _map(self):
		return frappe.db.get_value("QuickBooks Entity Map", {"qbo_entity": "JournalEntry", "qbo_id": self.qb_id},
			["reference_name", "origin", "sync_token"], as_dict=True)

	def test_same_token_is_our_own_push(self):
		qb_journal_pull.apply_journal(self.ctx, self._record(token="0"))
		self.assertEqual(self._bucket(), "skipped")
		self.assertIn("own push", self.ctx.note.call_args.args[3])
		self.assertEqual(len(self._pulled()), 1)

	def test_new_token_same_lines_updates_the_token_only(self):
		"""Its ERPNext account differs from the one the pull would pick, but maps to the same QuickBooks account."""
		qb_journal_pull.apply_journal(self.ctx, self._record(token="1"))
		self.assertEqual(self._bucket(), "updated")
		[row] = self._pulled()
		self.assertEqual(row.name, self.je.name)
		self.assertEqual(frappe.db.get_value("Journal Entry", self.je.name, "quickbooks_sync_token"), "1")
		self.assertEqual(self._map().sync_token, "1")

	def test_amount_edit_cancels_and_amends_keeping_erpnext_values(self):
		qb_journal_pull.apply_journal(self.ctx, self._record(amount=60, token="1"))
		self.assertEqual(self._bucket(), "updated")
		[new] = self._pulled()
		self.assertEqual(new.amended_from, self.je.name)
		self.assertEqual(frappe.db.get_value("Journal Entry", self.je.name, "docstatus"), 2)
		self.remove.assert_not_called()  # the cancel does not delete the QuickBooks record
		amended = frappe.get_doc("Journal Entry", new.name)
		self.assertEqual(flt(amended.total_debit), 60)
		self.assertEqual(amended.user_remark, "December rent")
		[debit] = [r for r in amended.accounts if flt(r.debit)]
		self.assertEqual((debit.account, debit.cost_center, debit.user_remark), (self.alt, self.cost_center, "rent row"))
		self.assertEqual(amended.quickbooks_sync_token, "1")
		self.assertEqual(self._map(), {"reference_name": new.name, "origin": "ERPNext", "sync_token": "1"})

	def test_rows_with_references_ask_for_a_manual_amend(self):
		self.je.cancel()
		self.je = self._pushed_journal(reference={"reference_type": "Sales Invoice", "reference_name": "ACC-SINV-X"})
		qb_journal_pull.apply_journal(self.ctx, self._record(amount=60, token="1"))
		self.assertEqual(self._bucket(), "skipped")
		self.assertEqual([r.name for r in self._pulled()], [self.je.name])
		self.assertEqual(self.issue.call_args.kwargs["error_type"], "Has Payments")
		self.assertEqual(frappe.db.get_value("Journal Entry", self.je.name, "quickbooks_sync_token"), "1")

	def test_cancelled_journal_is_skipped(self):
		self.je.flags.from_quickbooks = True
		self.je.cancel()
		qb_journal_pull.apply_journal(self.ctx, self._record(amount=60, token="1"))
		self.assertEqual(self._bucket(), "skipped")
		self.assertEqual(self._pulled(), [])

	# the inherited tests are about journals made in QuickBooks
	test_new_journal_is_created_with_party_and_accounts = None
	test_same_token_is_skipped = None
	test_edit_without_financial_change_only_updates_the_token = None
	test_financial_edit_cancels_and_amends = None
	test_deleted_in_quickbooks_cancels = None
	test_payment_entry_journals_are_skipped = None
	test_receivable_line_without_customer_fails = None

