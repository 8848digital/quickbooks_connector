"""Payment Entry push (qb_payment_push). QuickBooks is mocked; database
writes are mocked or rolled back."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.payments import push as pp
from quickbooks_connector.core import refs as qb_refs

M = "quickbooks_connector.payments.push"


class FakeAPI:
	"""Records every call; POSTs return the payload with an Id and SyncToken."""

	def __init__(self, gets=None, fail_post=None):
		self.calls = []
		self.gets = gets or {}
		self.fail_post = fail_post or set()
		self.next_id = 900

	def make_request(self, endpoint, method="GET", data=None, params=None, missing_ok=False, **kw):
		self.calls.append((method, endpoint, data, dict(params or {})))
		if method == "GET":
			entity, _sep, qb_id = endpoint.partition("/")
			for key, value in self.gets.items():
				if key == (entity, qb_id):
					return {value.get("_entity", entity.title()): value}
			return {}
		entity = {"payment": "Payment", "billpayment": "BillPayment", "journalentry": "JournalEntry"}[endpoint]
		op = (params or {}).get("operation")
		if (entity, op) in self.fail_post:
			raise frappe.ValidationError(f"QuickBooks error 6000: {entity} {op}")
		self.next_id += 1
		saved = {**(data or {}), "Id": (data or {}).get("Id") or str(self.next_id), "SyncToken": "5"}
		return {entity: saved}

	def posts(self, entity=None):
		return [c for c in self.calls if c[0] == "POST" and (entity is None or c[1] == entity)]


class FakePE(frappe._dict):
	def add_comment(self, *args, **kwargs):
		self.setdefault("_comments", []).append(args)

	def set(self, key, value):
		self[key] = value


def make_pe(**overrides):
	values = dict(
		name="ACC-PAY-2026-00101", doctype="Payment Entry", docstatus=1, company="US Test Co", payment_type="Receive",
		party_type="Customer", party="Cust A", posting_date="2026-12-15", paid_from="Debtors - UTC",
		paid_to="Checking - UTC", paid_from_account_currency="USD", paid_to_account_currency="USD",
		source_exchange_rate=1, target_exchange_rate=1, paid_amount=120, received_amount=120,
		total_allocated_amount=120, unallocated_amount=0, mode_of_payment="Cheque", reference_no=None, remarks="r",
		references=[], deductions=[], taxes=[], amended_from=None,
	)
	values.update(overrides)
	return FakePE(values)


def ref(doctype, name, amount):
	return frappe._dict(reference_doctype=doctype, reference_name=name, allocated_amount=amount)


QBO_IDS = {
	"SINV-1": ("Invoice", "11"), "SINV-2": ("Invoice", "12"), "SINV-RET": ("CreditMemo", "13"),
	"PINV-1": ("Bill", "21"), "PINV-RET": ("VendorCredit", "22"),
}
ACCOUNTS = {
	"Checking - UTC": {"Id": "35", "AccountType": "Bank", "Name": "Checking"},
	"Visa - UTC": {"Id": "42", "AccountType": "Credit Card", "Name": "Visa"},
	"Cash - UTC": {"Id": "4", "AccountType": "Other Current Asset", "Name": "Undeposited Funds"},
	"Debtors - UTC": {"Id": "84", "AccountType": "Accounts Receivable"},
	"Creditors - UTC": {"Id": "33", "AccountType": "Accounts Payable"},
	"Write Off - UTC": {"Id": "8", "AccountType": "Expense"},
	"Discount - UTC": {"Id": "9", "AccountType": "Income"},
}


class Base(unittest.TestCase):
	def setUp(self):
		self.patches = [
			mock.patch(f"{M}.ensure_reference", side_effect=lambda dt, name, api: QBO_IDS[name]),
			mock.patch("quickbooks_connector.masters.ensure.ensure_master", side_effect=lambda dt, name, api=None: {"Customer": "58", "Supplier": "41"}[dt]),
			mock.patch("quickbooks_connector.masters.accounts.qbo_account_for", side_effect=lambda api, s, acc, create=False: ACCOUNTS[acc]),
			mock.patch("quickbooks_connector.masters.accounts.payment_method_for", return_value="2"),
			mock.patch(f"{M}.qb_entity_map.record"),
			mock.patch(f"{M}.amended_original", return_value=None),
			mock.patch.object(frappe.db, "set_value"),
			mock.patch.object(frappe, "get_cached_value", return_value="USD"),
			mock.patch("quickbooks_connector.core.sync_log.log_action"),
			mock.patch(f"{M}.qb_entity_map.for_document", return_value=None),
			mock.patch(f"{M}.qb_entity_map.forget"),
			mock.patch.object(frappe.db, "commit"),
		]
		self.mocks = [p.start() for p in self.patches]
		self.record = self.mocks[4]
		self.commit = self.mocks[-1]
		self.settings = SimpleNamespace(company="US Test Co", is_connected=1, account_links=[])

	def tearDown(self):
		for p in self.patches:
			p.stop()


class TestReceive(Base):
	def test_several_invoices_partial_and_credit_note(self):
		pe = make_pe(references=[ref("Sales Invoice", "SINV-1", 100), ref("Sales Invoice", "SINV-2", 20),
			ref("Sales Invoice", "SINV-RET", -10)], paid_amount=110, total_allocated_amount=110)
		api = FakeAPI()
		result = pp.create(pe, api, self.settings)
		(_m, endpoint, payload, _p), = api.posts()
		self.assertEqual(endpoint, "payment")
		self.assertEqual(payload["CustomerRef"], {"value": "58"})
		self.assertEqual(payload["TotalAmt"], 110)
		self.assertEqual(payload["DepositToAccountRef"], {"value": "35"})
		self.assertEqual(payload["PaymentMethodRef"], {"value": "2"})
		self.assertEqual(sorted((l["LinkedTxn"][0]["TxnType"], l["Amount"]) for l in payload["Line"]),
			[("CreditMemo", 10), ("Invoice", 20), ("Invoice", 100)])
		self.assertLessEqual(len(payload["PaymentRefNum"]), 21)
		self.assertIn("ACC-PAY-2026-00101", payload["PrivateNote"])
		self.assertNotIn("CurrencyRef", payload)
		self.assertEqual(result["entity"], "Payment")
		self.record.assert_any_call("Payment Entry", pe.name, "Payment", mock.ANY, "Push", origin="ERPNext", role="Main")

	def test_unallocated_customer_advance_is_unapplied_payment(self):
		pe = make_pe(paid_amount=30, total_allocated_amount=0, unallocated_amount=30)
		api = FakeAPI()
		pp.create(pe, api, self.settings)
		payload = api.posts("payment")[0][2]
		self.assertEqual(payload["Line"], [])
		self.assertEqual(payload["TotalAmt"], 30)

	def test_eur_payment_carries_currency_and_rate(self):
		pe = make_pe(paid_from="Debtors - UTC", paid_from_account_currency="EUR", source_exchange_rate=1.12,
			paid_amount=60, references=[ref("Sales Invoice", "SINV-1", 60)], total_allocated_amount=60)
		api = FakeAPI()
		pp.create(pe, api, self.settings)
		payload = api.posts("payment")[0][2]
		self.assertEqual(payload["CurrencyRef"], {"value": "EUR"})
		self.assertEqual(payload["ExchangeRate"], 1.12)
		self.assertEqual(payload["TotalAmt"], 60)

	def test_cash_goes_to_undeposited_funds(self):
		pe = make_pe(paid_to="Cash - UTC", references=[ref("Sales Invoice", "SINV-1", 120)])
		api = FakeAPI()
		pp.create(pe, api, self.settings)
		self.assertEqual(api.posts("payment")[0][2]["DepositToAccountRef"], {"value": "4"})

	def test_deduction_becomes_journal_entry_applied_in_payment(self):
		# invoice 100, paid 95, write-off 5 (ERPNext debits the write-off account)
		pe = make_pe(references=[ref("Sales Invoice", "SINV-1", 100)], paid_amount=95, total_allocated_amount=100,
			deductions=[frappe._dict(account="Write Off - UTC", amount=5, description="small diff")])
		api = FakeAPI()
		pp.create(pe, api, self.settings)
		(_m, _e, je, _p), (_m2, _e2, payment, _p2) = api.posts()
		self.assertEqual(_e, "journalentry")
		dr, cr = je["Line"]
		self.assertEqual((dr["JournalEntryLineDetail"]["PostingType"], dr["JournalEntryLineDetail"]["AccountRef"]["value"], dr["Amount"]),
			("Debit", "8", 5))
		self.assertEqual((cr["JournalEntryLineDetail"]["PostingType"], cr["JournalEntryLineDetail"]["AccountRef"]["value"]), ("Credit", "84"))
		self.assertEqual(cr["JournalEntryLineDetail"]["Entity"], {"Type": "Customer", "EntityRef": {"value": "58"}})
		self.assertIn({"Amount": 5, "LinkedTxn": [{"TxnId": "901", "TxnType": "JournalEntry"}]}, payment["Line"])
		self.assertEqual(payment["TotalAmt"], 95)
		self.record.assert_any_call("Payment Entry", pe.name, "JournalEntry", mock.ANY, "Push", origin="ERPNext", role="Deduction")
		self.assertEqual((pe.quickbooks_journal_id, pe.quickbooks_payment_id), ("901", "902"))

	def test_advance_with_deduction_keeps_journal_out_of_payment(self):
		# no invoice: paid 95 + write-off 5 = advance 100. QuickBooks refuses a
		# credit in a payment that pays no invoice (error 6000)
		pe = make_pe(paid_amount=95, total_allocated_amount=0, unallocated_amount=100,
			deductions=[frappe._dict(account="Write Off - UTC", amount=5)])
		api = FakeAPI()
		pp.create(pe, api, self.settings)
		(_m, entity, je, _p), (_m2, _e2, payment, _p2) = api.posts()
		self.assertEqual((entity, je["Line"][-1]["Amount"]), ("journalentry", 5))
		self.assertEqual((payment["TotalAmt"], payment["Line"]), (95, []))

	def test_supplier_advance_with_deduction_not_supported(self):
		pe = make_pe(payment_type="Pay", party_type="Supplier", party="Supp A", paid_from="Checking - UTC",
			paid_to="Creditors - UTC", received_amount=95, total_allocated_amount=0, unallocated_amount=100,
			deductions=[frappe._dict(account="Discount - UTC", amount=-5)])
		api = FakeAPI()
		with self.assertRaises(pp.NotSupported):
			pp.create(pe, api, self.settings)
		self.assertFalse(api.posts())

	def test_advance_allocated_later_applies_its_deduction_journal(self):
		pe = make_pe(paid_amount=95, total_allocated_amount=100, unallocated_amount=0,
			references=[ref("Sales Invoice", "SINV-1", 100)])
		row = frappe._dict(qbo_entity="Payment", qbo_id="902", status="Linked", origin="ERPNext")
		deduction = frappe._dict(qbo_entity="JournalEntry", qbo_id="901", status="Linked")
		journal = {"Id": "901", "_entity": "JournalEntry", "Line": [
			pp._je_line(5, "Debit", "8"), pp._je_line(5, "Credit", "84", entity=("Customer", "58"))]}
		api = FakeAPI(gets={("payment", "902"): {"Id": "902", "SyncToken": "1", "Line": [], "CustomerRef": {"value": "58"}},
			("journalentry", "901"): journal})
		with mock.patch(f"{M}._linked_main", return_value=row), mock.patch(f"{M}.qb_entity_map.for_document", return_value=deduction):
			pp.update_allocations(pe, api, self.settings)
		lines = api.posts("payment")[0][2]["Line"]
		self.assertEqual(sorted((l["LinkedTxn"][0]["TxnType"], l["Amount"]) for l in lines),
			[("Invoice", 100), ("JournalEntry", 5)])

	def test_failed_payment_removes_its_deduction_journal(self):
		pe = make_pe(references=[ref("Sales Invoice", "SINV-1", 100)], paid_amount=95, total_allocated_amount=100,
			deductions=[frappe._dict(account="Write Off - UTC", amount=5)])
		api = FakeAPI(gets={("journalentry", "901"): {"Id": "901", "SyncToken": "0", "_entity": "JournalEntry"}},
			fail_post={("Payment", None)})
		with self.assertRaises(frappe.ValidationError):
			pp.create(pe, api, self.settings)
		ops = [(c[1], c[3].get("operation")) for c in api.posts()]
		self.assertEqual(ops, [("journalentry", None), ("payment", None), ("journalentry", "delete")])

	def test_amendment_fills_the_same_payment(self):
		pe = make_pe(amended_from="ACC-PAY-2026-00100", references=[ref("Sales Invoice", "SINV-1", 120)])
		api = FakeAPI(gets={("payment", "459"): {"Id": "459", "SyncToken": "3"}})
		with mock.patch(f"{M}.amended_original", return_value="459"):
			result = pp.create(pe, api, self.settings)
		payload = api.posts("payment")[0][2]
		self.assertEqual((payload["Id"], payload["SyncToken"]), ("459", "3"))
		self.assertEqual(result["qb_id"], "459")


class TestPay(Base):
	def test_bank_bill_payment_by_check_with_overpayment(self):
		pe = make_pe(payment_type="Pay", party_type="Supplier", party="Supp A", paid_from="Checking - UTC",
			paid_to="Creditors - UTC", received_amount=100, paid_amount=100, total_allocated_amount=60, unallocated_amount=40,
			references=[ref("Purchase Invoice", "PINV-1", 60)], reference_no="CHK-778")
		api = FakeAPI()
		pp.create(pe, api, self.settings)
		payload = api.posts("billpayment")[0][2]
		self.assertEqual(payload["PayType"], "Check")
		self.assertEqual(payload["CheckPayment"], {"BankAccountRef": {"value": "35"}})
		self.assertEqual(payload["TotalAmt"], 100)
		self.assertEqual(payload["Line"], [{"Amount": 60, "LinkedTxn": [{"TxnId": "21", "TxnType": "Bill"}]}])
		self.assertEqual(payload["DocNumber"], "CHK-778")

	def test_card_bill_payment(self):
		pe = make_pe(payment_type="Pay", party_type="Supplier", party="Supp A", paid_from="Visa - UTC",
			paid_to="Creditors - UTC", received_amount=30, references=[ref("Purchase Invoice", "PINV-1", 30)])
		api = FakeAPI()
		pp.create(pe, api, self.settings)
		payload = api.posts("billpayment")[0][2]
		self.assertEqual((payload["PayType"], payload["CreditCardPayment"]), ("CreditCard", {"CCAccountRef": {"value": "42"}}))

	def test_bill_paid_from_undeposited_funds_is_journal_and_zero_link(self):
		# #22: QuickBooks pays bills only from a bank or card account; Cash - UTC is Undeposited Funds
		pe = make_pe(payment_type="Pay", party_type="Supplier", party="Supp A", paid_from="Cash - UTC",
			paid_to="Creditors - UTC", received_amount=318, paid_amount=318, references=[ref("Purchase Invoice", "PINV-1", 318)])
		api = FakeAPI()
		with mock.patch(f"{M}.qb_entity_map.for_document", return_value=None), \
			mock.patch("quickbooks_connector.payments.credits._bank_account_id", return_value="35"):
			result = pp.create(pe, api, self.settings)
		(_m, endpoint, je, _p), (_m2, endpoint2, link, _p2) = api.posts()
		self.assertEqual((endpoint, endpoint2), ("journalentry", "billpayment"))
		dr, cr = je["Line"]
		self.assertEqual((dr["Amount"], dr["JournalEntryLineDetail"]["AccountRef"]), (318, {"value": "33"}))
		self.assertEqual((cr["JournalEntryLineDetail"]["PostingType"], cr["JournalEntryLineDetail"]["AccountRef"]), ("Credit", {"value": "4"}))
		self.assertIn("supplier payment", je["PrivateNote"])
		self.assertEqual((link["TotalAmt"], link["PayType"], link["CheckPayment"]), (0, "Check", {"BankAccountRef": {"value": "35"}}))
		self.assertEqual(sorted((l["LinkedTxn"][0]["TxnType"], l["Amount"]) for l in link["Line"]), [("Bill", 318), ("JournalEntry", 318)])
		self.assertEqual(result["entity"], "JournalEntry")
		self.record.assert_any_call("Payment Entry", pe.name, "JournalEntry", mock.ANY, "Push", origin="ERPNext", role="Main")
		self.record.assert_any_call("Payment Entry", pe.name, "BillPayment", mock.ANY, "Push", origin="ERPNext", role="Advance Link")

	def test_cash_journal_is_kept_when_its_link_fails(self):
		# #28: the journal is in QuickBooks before the link is made; its map row is
		# committed first, so a retry after a failed link never makes a second journal
		pe = make_pe(payment_type="Pay", party_type="Supplier", party="Supp A", paid_from="Cash - UTC",
			paid_to="Creditors - UTC", received_amount=318, paid_amount=318, references=[ref("Purchase Invoice", "PINV-1", 318)])
		api = FakeAPI()
		order = []
		self.record.side_effect = lambda *a, **k: order.append(("record", k.get("role")))
		self.commit.side_effect = lambda: order.append(("commit", None))
		link_error = frappe.ValidationError("You can't apply more credits than there are bills due")
		with mock.patch(f"{M}._sync_advance_link", side_effect=link_error):
			with self.assertRaisesRegex(frappe.ValidationError, "more credits"):
				pp.create(pe, api, self.settings)
		self.assertEqual([e for _m, e, *_r in api.posts()], ["journalentry"])
		self.assertEqual(order, [("record", "Main"), ("commit", None)])

	def test_bill_payment_from_bank_does_not_commit(self):
		pe = make_pe(payment_type="Pay", party_type="Supplier", party="Supp A", paid_from="Checking - UTC",
			paid_to="Creditors - UTC", received_amount=30, paid_amount=30, references=[ref("Purchase Invoice", "PINV-1", 30)])
		pp.create(pe, FakeAPI(), self.settings)
		self.commit.assert_not_called()

	def test_bill_paid_from_undeposited_funds_with_deduction_is_not_supported(self):
		pe = make_pe(payment_type="Pay", party_type="Supplier", party="Supp A", paid_from="Cash - UTC",
			paid_to="Creditors - UTC", received_amount=95, paid_amount=95, total_allocated_amount=100,
			references=[ref("Purchase Invoice", "PINV-1", 100)], deductions=[frappe._dict(account="Discount - UTC", amount=-5)])
		api = FakeAPI()
		with self.assertRaisesRegex(frappe.ValidationError, "Not supported yet"):
			pp.create(pe, api, self.settings)
		self.assertEqual(api.posts(), [])

	def test_unallocated_supplier_advance_is_journal_entry(self):
		pe = make_pe(payment_type="Pay", party_type="Supplier", party="Supp A", paid_from="Checking - UTC",
			paid_to="Creditors - UTC", received_amount=25, paid_amount=25, total_allocated_amount=0, unallocated_amount=25)
		api = FakeAPI()
		result = pp.create(pe, api, self.settings)
		(_m, endpoint, je, _p), = api.posts()
		self.assertEqual(endpoint, "journalentry")
		dr, cr = je["Line"]
		self.assertEqual(dr["JournalEntryLineDetail"]["AccountRef"], {"value": "33"})
		self.assertEqual(dr["JournalEntryLineDetail"]["Entity"], {"Type": "Vendor", "EntityRef": {"value": "41"}})
		self.assertEqual((cr["JournalEntryLineDetail"]["PostingType"], cr["JournalEntryLineDetail"]["AccountRef"]), ("Credit", {"value": "35"}))
		self.assertEqual(result["entity"], "JournalEntry")

	def test_discount_received_deduction(self):
		# bill 100, paid 95; ERPNext credits the discount account: deduction amount -5
		pe = make_pe(payment_type="Pay", party_type="Supplier", party="Supp A", paid_from="Checking - UTC",
			paid_to="Creditors - UTC", received_amount=95, paid_amount=95, total_allocated_amount=100,
			references=[ref("Purchase Invoice", "PINV-1", 100)], deductions=[frappe._dict(account="Discount - UTC", amount=-5)])
		api = FakeAPI()
		pp.create(pe, api, self.settings)
		je = api.posts("journalentry")[0][2]
		account_line, party_line = je["Line"]
		self.assertEqual(account_line["JournalEntryLineDetail"]["PostingType"], "Credit")
		self.assertEqual((party_line["JournalEntryLineDetail"]["PostingType"], party_line["Amount"]), ("Debit", 5))
		bp = api.posts("billpayment")[0][2]
		self.assertEqual(bp["TotalAmt"], 95)
		self.assertIn("JournalEntry", [l["LinkedTxn"][0]["TxnType"] for l in bp["Line"]])


class TestNotSupported(Base):
	def test_unsupported_kinds_raise_clear_reason(self):
		for overrides, text in (({"party_type": "Shareholder"}, "Shareholder"),):
			with self.assertRaises(pp.NotSupported) as cm:
				pp.kind_of(make_pe(**overrides))
			self.assertIn("Not supported yet", str(cm.exception))
			self.assertIn(text, str(cm.exception))

	def test_push_opens_sync_issue(self):
		pe = make_pe(party_type="Shareholder")  # an Employee is a Check / Deposit (#104)
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=self.settings), \
			mock.patch("quickbooks_connector.core.client.QuickBooksAPI", return_value=FakeAPI()), \
			mock.patch(f"{M}.main_row", return_value=None), \
			mock.patch("quickbooks_connector.core.issues.record_failure") as record_failure:
			with self.assertRaises(pp.NotSupported):
				pp.push(pe)
		self.assertIn("Not supported yet", record_failure.call_args.args[1])
		self.assertEqual(record_failure.call_args.kwargs["reference_name"], pe.name)

	def test_payment_breaking_a_quickbooks_rule_fails_before_any_call(self):
		"""#34: submit is allowed; the push stops with the rule and the fix."""
		from quickbooks_connector.payments import checks as qb_payment_checks

		pe = make_pe(paid_to="EUR Petty Cash - UTC", paid_to_account_currency="EUR")
		api = FakeAPI()
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=self.settings), \
			mock.patch("quickbooks_connector.payments.checks.qbo_account_type", return_value="Bank"), \
			mock.patch("quickbooks_connector.core.issues.record_failure") as record_failure:
			with self.assertRaises(qb_payment_checks.QuickBooksRule):
				pp.push(pe, api=api)
		self.assertEqual(api.calls, [])
		message = record_failure.call_args.args[1]
		self.assertIn("QuickBooks rule: QuickBooks accepts only one foreign currency per payment.", message)
		self.assertIn("How to fix: cancel ACC-PAY-2026-00101, amend it, use an account in USD", message)
		frappe.db.set_value.assert_called_with("Payment Entry", pe.name, {"quickbooks_sync_status": "Error",
			"quickbooks_sync_error": message}, update_modified=False)


class TestUpdateAllocations(Base):
	def test_rewrites_lines_with_sparse_update(self):
		pe = make_pe(references=[ref("Sales Invoice", "SINV-1", 100), ref("Sales Invoice", "SINV-2", 20)])
		row = frappe._dict(qbo_entity="Payment", qbo_id="460", status="Linked", origin="ERPNext")
		api = FakeAPI(gets={("payment", "460"): {"Id": "460", "SyncToken": "1", "Line": [], "CustomerRef": {"value": "58"}}})
		with mock.patch(f"{M}._linked_main", return_value=row), mock.patch(f"{M}.qb_entity_map.for_document", return_value=None):
			pp.update_allocations(pe, api, self.settings)
		payload = api.posts("payment")[0][2]
		self.assertEqual((payload["Id"], payload["SyncToken"], payload["sparse"]), ("460", "1", True))
		# QuickBooks rejects a sparse Payment update without CustomerRef (error 2020)
		self.assertEqual(payload["CustomerRef"], {"value": "58"})
		self.assertEqual(len(payload["Line"]), 2)

	def test_background_failure_keeps_error_status(self):
		with mock.patch(f"{M}.push", side_effect=frappe.ValidationError("QuickBooks error 2020")), \
			mock.patch.object(frappe.db, "rollback") as rollback, mock.patch.object(frappe.db, "commit"):
			pp.push_in_background("ACC-PAY-2026-00101")
		rollback.assert_called_once()
		frappe.db.set_value.assert_called_once_with("Payment Entry", "ACC-PAY-2026-00101",
			{"quickbooks_sync_status": "Error", "quickbooks_sync_error": "QuickBooks error 2020"}, update_modified=False)

	def test_same_lines_send_nothing(self):
		pe = make_pe(references=[ref("Sales Invoice", "SINV-1", 100)])
		row = frappe._dict(qbo_entity="Payment", qbo_id="460", status="Linked", origin="ERPNext")
		current = {"Id": "460", "SyncToken": "4", "Line": [pp.line(100, "11", "Invoice")]}
		api = FakeAPI(gets={("payment", "460"): current})
		with mock.patch(f"{M}._linked_main", return_value=row), mock.patch(f"{M}.qb_entity_map.for_document", return_value=None):
			pp.update_allocations(pe, api, self.settings)
		self.assertEqual(api.posts(), [])

	def _unallocated_supplier_payment(self, api, deductions=()):
		pe = make_pe(payment_type="Pay", party_type="Supplier", party="Supp A", paid_from="Checking - UTC",
			paid_to="Creditors - UTC", paid_amount=30, received_amount=30, references=[], deductions=list(deductions),
			quickbooks_bill_payment_id="479")
		row = frappe._dict(qbo_entity="BillPayment", qbo_id="479", status="Linked", origin="QuickBooks")
		with mock.patch(f"{M}._linked_main", return_value=row), mock.patch(f"{M}.qb_entity_map.for_document", return_value=None), \
			mock.patch(f"{M}.qb_entity_map.set_status") as status, \
			mock.patch(f"{M}.qb_push_registry.remember_deleted") as remember, \
			mock.patch(f"{M}.qb_push_registry.post", side_effect=lambda api, e, data, dt, n, params: api.make_request(
				e.lower(), method="POST", data=data, params=params)[e]):
			result = pp.update_allocations(pe, api, self.settings)
		return pe, result, status, remember

	def test_supplier_payment_losing_every_allocation_becomes_advance(self):
		api = FakeAPI(gets={("billpayment", "479"): {"Id": "479", "SyncToken": "3", "Line": [pp.line(30, "21", "Bill")],
			"VendorRef": {"value": "41"}, "PayType": "Check", "_entity": "BillPayment"}})
		pe, result, status, remember = self._unallocated_supplier_payment(api)
		(_m, _e, journal, _p), (_m2, _e2, delete, params) = api.posts("journalentry")[0], api.posts("billpayment")[0]
		self.assertEqual([(l["JournalEntryLineDetail"]["PostingType"], l["Amount"]) for l in journal["Line"]], [("Debit", 30), ("Credit", 30)])
		self.assertEqual(journal["Line"][0]["JournalEntryLineDetail"]["Entity"], {"Type": "Vendor", "EntityRef": {"value": "41"}})
		self.assertEqual((delete, params["operation"]), ({"Id": "479", "SyncToken": "3"}, "delete"))
		remember.assert_called_once_with("BillPayment", "479", "Payment Entry", pe.name)
		status.assert_called_once_with("BillPayment", "479", "Cancelled")
		self.record.assert_any_call("Payment Entry", pe.name, "JournalEntry", mock.ANY, "Push", origin="ERPNext", role="Main")
		self.assertIsNone(pe.quickbooks_bill_payment_id)
		self.assertEqual((result["entity"], result["status"]), ("JournalEntry", "synced"))

	def test_failed_bill_payment_delete_removes_the_new_journal(self):
		api = FakeAPI(gets={("billpayment", "479"): {"Id": "479", "SyncToken": "3", "Line": [pp.line(30, "21", "Bill")],
			"VendorRef": {"value": "41"}, "PayType": "Check", "_entity": "BillPayment"}, ("journalentry", "901"): {"Id": "901", "SyncToken": "0", "_entity": "JournalEntry"}},
			fail_post={("BillPayment", "delete")})
		with self.assertRaises(frappe.ValidationError):
			self._unallocated_supplier_payment(api)
		deletes = [c for c in api.posts("journalentry") if c[3].get("operation") == "delete"]
		self.assertEqual(deletes[0][2]["Id"], "901")

	def _reallocate_with_credit(self, references, total=30, entity="Payment"):
		current = {"Id": "647", "SyncToken": "2", "TotalAmt": total, "CustomerRef": {"value": "58"},
			"Line": [pp.line(50, "11", "Invoice"), pp.line(20, "13", "CreditMemo")], "_entity": "Payment"}
		pe = make_pe(paid_amount=total, received_amount=total, references=references)
		row = frappe._dict(qbo_entity=entity, qbo_id="647", status="Linked", origin="QuickBooks")
		api = FakeAPI(gets={("payment", "647"): current})
		with mock.patch(f"{M}._linked_main", return_value=row), mock.patch(f"{M}.qb_entity_map.for_document", return_value=None), \
			mock.patch("quickbooks_connector.journals.links.journal_lines", return_value=[]), \
			mock.patch(f"{M}.qb_push_registry.post", side_effect=lambda api, e, data, dt, n, params: api.make_request(
				e.lower(), method="POST", data=data, params=params)[e]):
			pp.update_allocations(pe, api, self.settings)
		return sorted((pp._txn(l), l["Amount"]) for l in api.posts("payment")[0][2]["Line"])

	def test_reallocated_payment_keeps_its_credit(self):
		self.assertEqual(self._reallocate_with_credit([ref("Sales Invoice", "SINV-2", 30)]),
			[(("CreditMemo", "13"), 20), (("Invoice", "11"), 20), (("Invoice", "12"), 30)])

	def test_unallocated_payment_keeps_its_credit_applied(self):
		self.assertEqual(self._reallocate_with_credit([]), [(("CreditMemo", "13"), 20), (("Invoice", "11"), 20)])

	def test_money_moved_within_the_same_invoice_is_merged(self):
		self.assertEqual(self._reallocate_with_credit([ref("Sales Invoice", "SINV-1", 20), ref("Sales Invoice", "SINV-2", 10)]),
			[(("CreditMemo", "13"), 20), (("Invoice", "11"), 40), (("Invoice", "12"), 10)])

	def test_supplier_advance_linked_by_zero_bill_payment(self):
		pe = make_pe(payment_type="Pay", party_type="Supplier", party="Supp A", paid_from="Checking - UTC",
			paid_to="Creditors - UTC", received_amount=25, references=[ref("Purchase Invoice", "PINV-1", 25)])
		row = frappe._dict(qbo_entity="JournalEntry", qbo_id="475", status="Linked", origin="ERPNext")
		api = FakeAPI()
		with mock.patch(f"{M}._linked_main", return_value=row), mock.patch(f"{M}.qb_entity_map.for_document", return_value=None):
			pp.update_allocations(pe, api, self.settings)
		payload = api.posts("billpayment")[0][2]
		self.assertEqual(payload["TotalAmt"], 0)
		self.assertEqual(sorted((l["LinkedTxn"][0]["TxnType"], l["Amount"]) for l in payload["Line"]),
			[("Bill", 25), ("JournalEntry", 25)])
		self.record.assert_any_call("Payment Entry", pe.name, "BillPayment", mock.ANY, "Push", origin="ERPNext", role="Advance Link")
		self.assertEqual(pe.quickbooks_sync_status, "Synced")

	def test_advance_from_undeposited_funds_links_through_a_bank_account(self):
		# #22: the $0 link moves no money; Undeposited Funds can't pay bills, so a bank account is named instead
		pe = make_pe(payment_type="Pay", party_type="Supplier", party="Supp A", paid_from="Cash - UTC",
			paid_to="Creditors - UTC", received_amount=106.25, references=[ref("Purchase Invoice", "PINV-1", 106.25)])
		row = frappe._dict(qbo_entity="JournalEntry", qbo_id="1010", status="Linked", origin="ERPNext")
		api = FakeAPI()
		with mock.patch(f"{M}._linked_main", return_value=row), mock.patch(f"{M}.qb_entity_map.for_document", return_value=None), \
			mock.patch("quickbooks_connector.payments.credits._bank_account_id", return_value="35"):
			pp.update_allocations(pe, api, self.settings)
		payload = api.posts("billpayment")[0][2]
		self.assertEqual((payload["TotalAmt"], payload["PayType"]), (0, "Check"))
		self.assertEqual(payload["CheckPayment"], {"BankAccountRef": {"value": "35"}})
		self.assertEqual(sorted((l["LinkedTxn"][0]["TxnType"], l["Amount"]) for l in payload["Line"]),
			[("Bill", 106.25), ("JournalEntry", 106.25)])

	def test_real_bill_payment_from_undeposited_funds_is_still_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "can't pay bills from Undeposited Funds"):
			pp.bill_payment_source(FakeAPI(), self.settings, "Cash - UTC")

	def test_supplier_advance_already_applied_clears_pending(self):
		# the update hook sets Pending when the advance is allocated on a bill;
		# a re-push that finds the link unchanged must still mark it Synced
		pe = make_pe(payment_type="Pay", party_type="Supplier", party="Supp A", paid_from="Checking - UTC",
			paid_to="Creditors - UTC", received_amount=25, references=[ref("Purchase Invoice", "PINV-1", 25)],
			quickbooks_sync_status="Pending")
		row = frappe._dict(qbo_entity="JournalEntry", qbo_id="475", status="Linked", origin="ERPNext")
		link = frappe._dict(qbo_entity="BillPayment", qbo_id="476", status="Linked")
		current = {"Id": "476", "SyncToken": "0", "_entity": "BillPayment", "Line": [pp.line(25, "21", "Bill"), pp.line(25, "475", "JournalEntry")]}
		api = FakeAPI(gets={("billpayment", "476"): current})
		with mock.patch(f"{M}._linked_main", return_value=row), mock.patch(f"{M}.qb_entity_map.for_document", return_value=link):
			result = pp.update_allocations(pe, api, self.settings)
		self.assertFalse(api.posts("billpayment"))
		self.assertEqual(result["status"], "synced")
		self.assertEqual(pe.quickbooks_sync_status, "Synced")


class TestCancel(Base):
	def rows(self, *rows):
		return [frappe._dict(qbo_entity=e, qbo_id=i, link_role=r, status="Linked") for e, i, r in rows]

	def test_order_links_payment_then_journal_and_payment_set_to_zero(self):
		pe = make_pe()
		api = FakeAPI(gets={("payment", "459"): {"Id": "459", "SyncToken": "2"},
			("journalentry", "461"): {"Id": "461", "SyncToken": "0", "_entity": "JournalEntry"},
			("billpayment", "477"): {"Id": "477", "SyncToken": "0", "_entity": "BillPayment"}},
			fail_post={("Payment", "void")})
		rows = self.rows(("JournalEntry", "461", "Deduction"), ("Payment", "459", "Main"), ("BillPayment", "477", "Advance Link"))
		with mock.patch(f"{M}.qb_entity_map.rows_for_document", return_value=rows), \
			mock.patch(f"{M}.qb_entity_map.set_status"), mock.patch("quickbooks_connector.core.cancel._record_qb_deletion") as recorded:
			done = pp.remove_from_quickbooks(pe, api)
		self.assertEqual([(d[0], d[2]) for d in done], [("BillPayment", "deleted"), ("Payment", "set to 0"), ("JournalEntry", "deleted")])
		zero = [c for c in api.posts("payment") if not c[3].get("operation")][0][2]
		self.assertEqual((zero["TotalAmt"], zero["Line"]), (0, []))
		self.assertEqual(recorded.call_count, 2)  # comment + Sync Log before each delete

	def test_journal_kept_when_payment_removal_fails(self):
		pe = make_pe()
		api = FakeAPI(gets={("billpayment", "467"): {"Id": "467", "SyncToken": "1", "_entity": "BillPayment"}},
			fail_post={("BillPayment", "delete")})
		rows = self.rows(("BillPayment", "467", "Main"), ("JournalEntry", "461", "Deduction"))
		with mock.patch(f"{M}.qb_entity_map.rows_for_document", return_value=rows), \
			mock.patch(f"{M}.qb_entity_map.set_status"), mock.patch("quickbooks_connector.core.cancel._record_qb_deletion"), \
			mock.patch("quickbooks_connector.core.issues.record_failure") as record_failure, \
			mock.patch.object(frappe, "log_error") as log_error:
			done = pp.remove_from_quickbooks(pe, api)
		self.assertEqual(done, [])
		self.assertFalse([c for c in api.calls if c[1].startswith("journalentry")])
		log_error.assert_called_once()  # mocked: a real Error Log row would outlive the test
		self.assertEqual(record_failure.call_args.kwargs["operation"], "Cancel")

	def test_pulled_bill_payment_is_deleted_not_voided(self):
		# the old hook sent "void", which QuickBooks refuses for BillPayment (sandbox V6c)
		pe = make_pe(quickbooks_bill_payment_id="160")
		api = FakeAPI(gets={("billpayment", "160"): {"Id": "160", "SyncToken": "0", "_entity": "BillPayment"}})
		with mock.patch(f"{M}.qb_entity_map.rows_for_document", return_value=[]), \
			mock.patch(f"{M}.qb_entity_map.set_status"), mock.patch("quickbooks_connector.core.cancel._record_qb_deletion"):
			pp.remove_from_quickbooks(pe, api)
		(_m, endpoint, data, params), = api.posts()
		self.assertEqual((endpoint, params["operation"]), ("billpayment", "delete"))


class TestEchoAndLoopGuard(unittest.TestCase):
	def test_pull_skips_own_push_without_any_call(self):
		from quickbooks_connector.payments import pull as qb_payments

		ctx = mock.MagicMock()
		with mock.patch("quickbooks_connector.core.entity_map.is_own_push", return_value=True), \
			mock.patch.object(qb_payments, "linked_payment") as linked:
			qb_payments.apply_payment(ctx, "Payment", {"Id": "459", "SyncToken": "5", "TotalAmt": 120})
		linked.assert_not_called()
		ctx.api.make_request.assert_not_called()
		self.assertEqual(ctx.note.call_args.args[0], "skipped")

	def test_hooks_do_nothing_during_pull(self):
		from quickbooks_connector.payments import hooks

		doc = make_pe(flags=frappe._dict(from_quickbooks=True))
		with mock.patch.object(hooks, "get_settings") as settings, mock.patch.object(frappe, "enqueue") as enqueue, \
			mock.patch(f"{M}.remove_from_quickbooks") as remove:
			hooks.on_payment_entry_submit(doc)
			hooks.on_payment_entry_update_after_submit(doc)
			hooks.on_payment_entry_cancel(doc)
		settings.assert_not_called()
		enqueue.assert_not_called()
		remove.assert_not_called()

	def test_submit_queues_after_commit_only_when_enabled(self):
		from quickbooks_connector.payments import hooks

		doc = make_pe(flags=frappe._dict())
		for auto, queued in ((0, False), (1, True)):
			settings = SimpleNamespace(is_connected=1, company="US Test Co", get=lambda k, a=auto: {"auto_push_payment_entry": a}.get(k))
			with mock.patch.object(hooks, "get_settings", return_value=settings), \
				mock.patch("quickbooks_connector.core.push_lock.queue") as queue, mock.patch.object(frappe.db, "set_value"):
				hooks.on_payment_entry_submit(doc)
			self.assertEqual(queue.called, queued)
			if queued:  # after commit: qb_push_lock.queue registers on frappe.db.after_commit
				self.assertEqual(queue.call_args.args[:2], ("Payment Entry", doc.name))


class TestReferenceNumbers(unittest.TestCase):
	def test_short_names_unchanged_long_names_shortened_stably(self):
		self.assertEqual(qb_refs.doc_number("ACC-PAY-2026-00101"), "ACC-PAY-2026-00101")
		long = "ACC-SINV-2026-00021-12"  # 22 characters
		self.assertEqual(qb_refs.doc_number(long), "SINV-2026-00021-12")
		very_long = "ACC-PAY-2026-00021-1-2-3-4"
		first = qb_refs.doc_number(very_long)
		self.assertLessEqual(len(first), 21)
		self.assertEqual(first, qb_refs.doc_number(very_long))
		self.assertNotEqual(first, qb_refs.doc_number("ACC-PAY-2026-00021-1-2-3-5"))

	def test_used_number_is_not_reused(self):
		long = "ACC-SINV-2026-00021-12"
		with mock.patch.object(qb_refs, "_used_by_other", side_effect=lambda n, *a: n == "SINV-2026-00021-12"):
			number = qb_refs.doc_number(long, "Invoice", "Sales Invoice")
		self.assertNotEqual(number, "SINV-2026-00021-12")
		self.assertLessEqual(len(number), 21)


def tearDownModule():
	from quickbooks_connector.tests.utils import reset_controllers

	reset_controllers()


class TestReissueKeepsQuickBooksRecords(unittest.TestCase):
	def test_remade_supplier_advance_takes_over_its_journal_and_link(self):
		# #22: the pull amended a bill and re-made the advance that paid it; the "-1" payment must own
		# the same JournalEntry and $0 BillPayment, or its next push makes a second payment
		from quickbooks_connector.payments import pull as qb_payments

		old = frappe._dict(name="ACC-PAY-2026-00185", references=[ref("Purchase Invoice", "PINV-1", 106.25)])
		new = mock.MagicMock()
		new.name = "ACC-PAY-2026-00185-1"
		new.get.side_effect = lambda f: {"quickbooks_journal_id": "1010"}.get(f)
		with mock.patch.object(qb_payments, "_draft_copy", return_value=new), \
			mock.patch.object(frappe.db, "get_value", return_value=106.25), \
			mock.patch("quickbooks_connector.core.entity_map.move_rows", return_value=2) as move, \
			mock.patch("quickbooks_connector.core.entity_map.record") as record:
			out = qb_payments.reissue_payments([old], {"PINV-1": "PINV-1-1"})
		self.assertEqual(out, [new])
		move.assert_called_once_with("Payment Entry", "ACC-PAY-2026-00185", "ACC-PAY-2026-00185-1")
		record.assert_not_called()
		new.append.assert_called_once_with("references", {"reference_doctype": "Purchase Invoice",
			"reference_name": "PINV-1-1", "allocated_amount": 106.25})
