"""Journal Entry push, $0 links and Unreconcile (QuickBooks mocked: payloads and call order)."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.journals import push as jp
from quickbooks_connector.payments import push as pp
from quickbooks_connector.tests.payments.test_push import ACCOUNTS, QBO_IDS, FakeAPI, FakePE, make_pe, ref

M = "quickbooks_connector.journals.push"


def row(account, debit=0, credit=0, party_type=None, party=None, reference_type=None, reference_name=None,
		currency="USD", rate=1):
	"""
	A Journal Entry Account row.

	Parameters:
		account (str, required): Account name.
		debit (float, optional): Debit in account currency.
		credit (float, optional): Credit in account currency.
		party_type (str, optional): Customer / Supplier.
		party (str, optional): The party.
		reference_type (str, optional): Referenced doctype.
		reference_name (str, optional): Referenced document.
		currency (str, optional): Account currency.
		rate (float, optional): Exchange rate.

	Returns:
		frappe._dict: The row.
	"""
	return frappe._dict(account=account, debit_in_account_currency=debit, credit_in_account_currency=credit,
		party_type=party_type, party=party, reference_type=reference_type, reference_name=reference_name,
		account_currency=currency, exchange_rate=rate, user_remark=None)


def make_je(accounts, **overrides):
	"""
	A submitted Journal Entry stand-in.

	Parameters:
		accounts (list, required): Its rows.
		overrides (dict, optional): Field values to change.

	Returns:
		FakePE: The Journal Entry.
	"""
	values = dict(name="ACC-JV-2026-00101", doctype="Journal Entry", docstatus=1, company="US Test Co",
		voucher_type="Journal Entry", posting_date="2026-12-16", user_remark="r", is_system_generated=0,
		amended_from=None, quickbooks_entity=None, quickbooks_id=None, accounts=accounts)
	values.update(overrides)
	return FakePE(values)


def map_rows(*rows):
	"""
	Entity Map rows (entity, id, role).

	Parameters:
		rows (tuple, required): (entity, id, role) each.

	Returns:
		list: frappe._dict rows.
	"""
	return [frappe._dict(qbo_entity=e, qbo_id=i, link_role=r, status="Linked", origin="ERPNext") for e, i, r in rows]


class Base(unittest.TestCase):
	def setUp(self):
		"""Mock every ERPNext / QuickBooks dependency the push reaches."""
		self.settings = SimpleNamespace(company="US Test Co", is_connected=1, account_links=[], get=lambda key, default=None: default)
		self.map_rows = {}
		self.patches = [
			mock.patch("quickbooks_connector.core.settings.get_settings", return_value=self.settings),
			mock.patch("quickbooks_connector.payments.push.ensure_reference", side_effect=lambda dt, name, api: QBO_IDS[name]),
			mock.patch("quickbooks_connector.masters.ensure.ensure_master", side_effect=lambda dt, name, api=None: {"Customer": "58", "Supplier": "41"}[dt]),
			mock.patch("quickbooks_connector.masters.accounts.qbo_account_for", side_effect=lambda api, s, acc, create=False: ACCOUNTS[acc]),
			mock.patch("quickbooks_connector.payments.credits._bank_account_id", return_value="35"),
			mock.patch("quickbooks_connector.core.entity_map.record"),
			mock.patch("quickbooks_connector.core.entity_map.set_status"),
			mock.patch("quickbooks_connector.core.entity_map.for_document",
				side_effect=lambda dt, name, role="Main": self.map_rows.get((name, role))),
			mock.patch.object(frappe.db, "set_value"),
			mock.patch.object(frappe, "get_cached_value", return_value="USD"),
			mock.patch("quickbooks_connector.core.sync_log.log_action"),
			mock.patch("quickbooks_connector.core.issues.resolve"),
			mock.patch("quickbooks_connector.core.issues.record_failure"),
			mock.patch("quickbooks_connector.core.issues._push_failed"),
		]
		self.mocks = [p.start() for p in self.patches]
		self.record = self.mocks[5]

	def tearDown(self):
		"""Stop the mocks."""
		for p in self.patches:
			p.stop()


class TestJournalPush(Base):
	def test_write_off_journal_and_link_to_invoice(self):
		# Dr Write Off 5 / Cr Debtors 5 (Cust A) against SINV-1
		je = make_je([row("Write Off - UTC", debit=5), row("Debtors - UTC", credit=5, party_type="Customer", party="Cust A",
			reference_type="Sales Invoice", reference_name="SINV-1")], voucher_type="Write Off Entry")
		api = FakeAPI()
		result = jp.push(je, api=api)
		(_m, entity, journal, _p), (_m2, entity2, link, _p2) = api.posts()
		self.assertEqual((entity, entity2), ("journalentry", "payment"))
		debit, credit = journal["Line"]
		self.assertEqual((debit["JournalEntryLineDetail"]["PostingType"], debit["JournalEntryLineDetail"]["AccountRef"]["value"],
			debit["Amount"]), ("Debit", "8", 5))
		self.assertEqual(credit["JournalEntryLineDetail"]["Entity"], {"Type": "Customer", "EntityRef": {"value": "58"}})
		self.assertEqual(journal["DocNumber"], je.name)
		self.assertEqual(link["TotalAmt"], 0)
		self.assertEqual(sorted((l["LinkedTxn"][0]["TxnType"], l["LinkedTxn"][0]["TxnId"], l["Amount"]) for l in link["Line"]),
			[("Invoice", "11", 5), ("JournalEntry", "901", 5)])
		self.record.assert_any_call("Journal Entry", je.name, "JournalEntry", mock.ANY, "Push", origin="ERPNext", role="Main")
		self.record.assert_any_call("Journal Entry", je.name, "Payment", mock.ANY, "Push", origin="ERPNext", role="Reference Link")
		self.assertEqual((result["status"], je.quickbooks_sync_status), ("synced", "Synced"))

	def test_supplier_journal_links_by_zero_bill_payment(self):
		je = make_je([row("Creditors - UTC", debit=30, party_type="Supplier", party="Supp A", reference_type="Purchase Invoice",
			reference_name="PINV-1"), row("Checking - UTC", credit=30)], voucher_type="Bank Entry")
		api = FakeAPI()
		jp.push(je, api=api)
		link = api.posts("billpayment")[0][2]
		self.assertEqual((link["TotalAmt"], link["PayType"], link["VendorRef"]), (0, "Check", {"value": "41"}))
		self.assertEqual(sorted((l["LinkedTxn"][0]["TxnType"], l["Amount"]) for l in link["Line"]), [("Bill", 30), ("JournalEntry", 30)])

	def eur_accounts(self):
		"""Add EUR accounts to the QuickBooks account mock."""
		p = mock.patch.dict(ACCOUNTS, {"Bank EUR - UTC": {"Id": "77", "AccountType": "Bank"},
			"Sales EUR - UTC": {"Id": "78", "AccountType": "Income"}, "Bank GBP - UTC": {"Id": "79", "AccountType": "Bank"},
			"Debtors EUR - UTC": {"Id": "85", "AccountType": "Accounts Receivable"}})
		p.start()
		self.addCleanup(p.stop)

	def test_two_foreign_currencies_not_supported_and_nothing_sent(self):
		self.eur_accounts()
		je = make_je([row("Bank EUR - UTC", debit=10, currency="EUR", rate=1.1),
			row("Bank GBP - UTC", credit=8.5, currency="GBP", rate=1.3)])
		api = FakeAPI()
		with self.assertRaises(pp.NotSupported) as caught:
			jp.push(je, api=api)
		self.assertIn("two foreign currencies (EUR, GBP)", str(caught.exception))
		self.assertEqual(api.calls, [])
		self.assertEqual(je.quickbooks_sync_status, "Error")

	def test_home_and_one_foreign_currency_is_sent_in_the_foreign_currency(self):
		"""#38: Dr Bank EUR 100 @ 1.1 / Cr Checking USD 110 → a EUR journal, the USD line as EUR 100."""
		self.eur_accounts()
		je = make_je([row("Bank EUR - UTC", debit=100, currency="EUR", rate=1.1), row("Checking - UTC", credit=110)])
		api = FakeAPI()
		jp.push(je, api=api)
		journal = api.posts("journalentry")[0][2]
		self.assertEqual((journal["CurrencyRef"], journal["ExchangeRate"]), ({"value": "EUR"}, 1.1))
		self.assertEqual([(l["JournalEntryLineDetail"]["AccountRef"]["value"], l["JournalEntryLineDetail"]["PostingType"],
			l["Amount"]) for l in journal["Line"]], [("77", "Debit", 100), ("35", "Credit", 100)])

	def test_rounding_cent_goes_on_the_largest_converted_line(self):
		# EUR 33.33 @ 1.0837 = USD 36.12 = 18.06 + 18.06; each 18.06 / 1.0837 = 16.67 → 33.34, one cent too many
		self.eur_accounts()
		je = make_je([row("Bank EUR - UTC", debit=33.33, currency="EUR", rate=1.0837),
			row("Checking - UTC", credit=18.06), row("Write Off - UTC", credit=18.06)])
		api = FakeAPI()
		jp.push(je, api=api)
		lines = api.posts("journalentry")[0][2]["Line"]
		debits = sum(l["Amount"] for l in lines if l["JournalEntryLineDetail"]["PostingType"] == "Debit")
		credits = sum(l["Amount"] for l in lines if l["JournalEntryLineDetail"]["PostingType"] == "Credit")
		self.assertAlmostEqual(debits, credits, places=2)
		self.assertEqual(sorted(l["Amount"] for l in lines), [16.66, 16.67, 33.33])

	def test_home_currency_customer_row_in_a_foreign_journal_not_supported(self):
		self.eur_accounts()
		je = make_je([row("Bank EUR - UTC", debit=10, currency="EUR", rate=1.1),
			row("Debtors - UTC", credit=11, party_type="Customer", party="Cust A")])
		api = FakeAPI()
		with self.assertRaises(pp.NotSupported) as caught:
			jp.push(je, api=api)
		self.assertIn("customer or supplier line in the journal currency", str(caught.exception))
		self.assertEqual(api.posts("journalentry"), [])

	def test_foreign_customer_row_with_home_bank_is_sent(self):
		self.eur_accounts()
		je = make_je([row("Checking - UTC", debit=11), row("Debtors EUR - UTC", credit=10, party_type="Customer",
			party="Cust A", currency="EUR", rate=1.1)])
		api = FakeAPI()
		jp.push(je, api=api)
		journal = api.posts("journalentry")[0][2]
		self.assertEqual(journal["CurrencyRef"], {"value": "EUR"})
		self.assertEqual([l["Amount"] for l in journal["Line"]], [10, 10])

	def test_two_rates_of_the_foreign_currency_not_supported(self):
		self.eur_accounts()
		je = make_je([row("Bank EUR - UTC", debit=10, currency="EUR", rate=1.1),
			row("Sales EUR - UTC", credit=10, currency="EUR", rate=1.2)])
		with self.assertRaises(pp.NotSupported) as caught:
			jp.push(je, api=FakeAPI())
		self.assertIn("more than one exchange rate for EUR", str(caught.exception))

	def test_one_foreign_currency_sends_currency_and_rate(self):
		self.patches.append(mock.patch.dict(ACCOUNTS, {"Bank EUR - UTC": {"Id": "77", "AccountType": "Bank"},
			"Sales EUR - UTC": {"Id": "78", "AccountType": "Income"}}))
		self.patches[-1].start()
		je = make_je([row("Bank EUR - UTC", debit=40, currency="EUR", rate=1.12), row("Sales EUR - UTC", credit=40, currency="EUR", rate=1.12)])
		api = FakeAPI()
		jp.push(je, api=api)
		journal = api.posts("journalentry")[0][2]
		self.assertEqual((journal["CurrencyRef"], journal["ExchangeRate"], journal["Line"][0]["Amount"]), ({"value": "EUR"}, 1.12, 40))

	def test_exchange_gain_loss_and_pulled_journals_are_skipped(self):
		for je in (make_je([row("Write Off - UTC", debit=1), row("Checking - UTC", credit=1)], voucher_type="Exchange Gain Or Loss"),
				make_je([row("Write Off - UTC", debit=1), row("Checking - UTC", credit=1)], quickbooks_entity="Purchase", quickbooks_id="9")):
			api = FakeAPI()
			self.assertEqual(jp.push(je, api=api)["status"], "skipped")
			self.assertEqual((api.calls, je.quickbooks_sync_status), ([], "Skipped"))

	def test_credit_note_allocation_sends_only_the_link(self):
		# Payment Reconciliation: credit note SINV-RET (20) applied to SINV-1
		je = make_je([row("Debtors - UTC", credit=20, party_type="Customer", party="Cust A", reference_type="Sales Invoice", reference_name="SINV-1"),
			row("Debtors - UTC", debit=20, party_type="Customer", party="Cust A", reference_type="Sales Invoice", reference_name="SINV-RET")],
			voucher_type="Credit Note", is_system_generated=1)
		api = FakeAPI()
		result = jp.push(je, api=api)
		self.assertFalse(api.posts("journalentry"))
		link = api.posts("payment")[0][2]
		self.assertEqual(sorted((l["LinkedTxn"][0]["TxnType"], l["Amount"]) for l in link["Line"]), [("CreditMemo", 20), ("Invoice", 20)])
		self.record.assert_any_call("Journal Entry", je.name, "Payment", mock.ANY, "Push", origin="ERPNext", role="Credit Link")
		self.assertEqual(result["entity"], "Payment")

	def test_unreconciled_credit_note_removes_its_link(self):
		# Unreconcile cleared the references (SQL): the $0 payment is deleted
		je = make_je([row("Debtors - UTC", credit=20, party_type="Customer", party="Cust A"),
			row("Debtors - UTC", debit=20, party_type="Customer", party="Cust A")], voucher_type="Credit Note", is_system_generated=1)
		self.map_rows[(je.name, "Credit Link")] = map_rows(("Payment", "950", "Credit Link"))[0]
		api = FakeAPI(gets={("payment", "950"): {"Id": "950", "SyncToken": "0", "Line": []}})
		jp.push(je, api=api)
		self.assertEqual([(c[1], c[3].get("operation")) for c in api.posts()], [("payment", "delete")])

	def test_amendment_updates_the_same_journal_while_it_exists(self):
		je = make_je([row("Write Off - UTC", debit=7), row("Checking - UTC", credit=7)], name="ACC-JV-2026-00101-1",
			amended_from="ACC-JV-2026-00101")
		self.map_rows[("ACC-JV-2026-00101", "Main")] = map_rows(("JournalEntry", "951", "Main"))[0]
		api = FakeAPI(gets={("journalentry", "951"): {"Id": "951", "SyncToken": "3", "_entity": "JournalEntry"}})
		jp.push(je, api=api)
		journal = api.posts("journalentry")[0][2]
		self.assertEqual((journal["Id"], journal["SyncToken"]), ("951", "3"))


class TestJournalCancel(Base):
	def test_links_removed_before_the_journal(self):
		je = make_je([], docstatus=2)
		api = FakeAPI(gets={("payment", "950"): {"Id": "950", "SyncToken": "1"},
			("journalentry", "951"): {"Id": "951", "SyncToken": "0", "_entity": "JournalEntry"}})
		rows = map_rows(("JournalEntry", "951", "Main"), ("Payment", "950", "Reference Link"))
		with mock.patch("quickbooks_connector.core.entity_map.rows_for_document", return_value=rows), \
			mock.patch("quickbooks_connector.core.cancel._record_qb_deletion"):
			done = jp.remove_from_quickbooks(je, api)
		self.assertEqual(done, [("Payment", "950"), ("JournalEntry", "951")])
		self.assertEqual(je.quickbooks_sync_status, "Deleted")

	def test_journal_kept_when_its_link_cannot_be_removed(self):
		je = make_je([], docstatus=2)
		api = FakeAPI(gets={("payment", "950"): {"Id": "950", "SyncToken": "1"}}, fail_post={("Payment", "delete")})
		rows = map_rows(("JournalEntry", "951", "Main"), ("Payment", "950", "Reference Link"))
		with mock.patch("quickbooks_connector.core.entity_map.rows_for_document", return_value=rows), \
			mock.patch("quickbooks_connector.core.cancel._record_qb_deletion"):
			done = jp.remove_from_quickbooks(je, api)
		self.assertEqual(done, [])
		self.assertFalse([c for c in api.calls if c[1].startswith("journalentry")])
		self.mocks[12].assert_called_once()  # record_failure: a Sync Issue


class TestPulledJournalCancel(Base):
	"""Gap audit G7: a Journal Entry that came from the pull is cancelled in
	ERPNext only; QuickBooks is never asked to delete it."""

	def _cancel(self, je, rows):
		api = FakeAPI(gets={("journalentry", "713"): {"Id": "713", "SyncToken": "0", "_entity": "JournalEntry"}})
		with mock.patch("quickbooks_connector.core.entity_map.rows_for_document", return_value=rows), \
			mock.patch.object(type(je), "add_comment") as comment:
			done = jp.remove_from_quickbooks(je, api)
		return done, api, comment

	def test_pulled_journal_entry_is_not_deleted(self):
		rows = map_rows(("JournalEntry", "713", "Main"))
		rows[0].origin = "QuickBooks"
		done, api, comment = self._cancel(make_je([], docstatus=2, quickbooks_entity="JournalEntry", quickbooks_id="713"), rows)
		self.assertEqual((done, api.calls), ([], []))
		self.assertIn("JournalEntry 713", comment.call_args.args[1])

	def test_expense_and_credit_journals_are_not_deleted(self):
		for entity in jp.PULLED_ENTITIES:
			done, api, _comment = self._cancel(make_je([], docstatus=2, quickbooks_entity=entity, quickbooks_id="713"),
				map_rows((entity, "713", "Main")))
			self.assertEqual((done, api.calls), ([], []), entity)


class TestPaymentPaysJournal(Base):
	def test_payment_entry_reference_to_journal_entry_is_a_journal_line(self):
		pe = make_pe(references=[ref("Journal Entry", "ACC-JV-2026-00101", 50)], paid_amount=50, total_allocated_amount=50)
		with mock.patch("quickbooks_connector.journals.push.ensure_pushed", return_value="951"):
			lines = pp.reference_lines(pe, "receive", FakeAPI())
		self.assertEqual(lines, [{"Amount": 50, "LinkedTxn": [{"TxnId": "951", "TxnType": "JournalEntry"}]}])
