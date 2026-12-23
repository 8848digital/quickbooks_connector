"""Sandbox-complete phases: token lock, requestid, paid-document edits and
voids, purchase expenses, multi-currency, hardening. QuickBooks is mocked."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe
import requests
from frappe.utils import flt, add_to_date, now_datetime

from quickbooks_connector import api
from quickbooks_connector.core import client as core_client
from quickbooks_connector.core import oauth as core_oauth
from quickbooks_connector.purchases import bill_lines as bill_lines


def _ok(body):
	r = requests.Response()
	r.status_code = 200
	r._content = frappe.as_json(body).encode()
	return r


def _client():
	from quickbooks_connector.tests.utils import make_settings

	c = core_client.QuickBooksAPI.__new__(core_client.QuickBooksAPI)
	c.settings = make_settings(environment="Sandbox", api_endpoint_sandbox=None)
	c.max_retries, c.timeout = 3, 1
	return c


class TestRequestId(unittest.TestCase):
	def test_write_has_requestid_reused_on_retry(self):
		with mock.patch("quickbooks_connector.core.oauth.get_valid_access_token", return_value="t"), \
			mock.patch.object(api.requests, "request", side_effect=[requests.exceptions.ReadTimeout("slow"), _ok({"Invoice": {"Id": "1"}})]) as req, \
			mock.patch("time.sleep"):
			_client().make_request("invoice", method="POST", data={}, params={"minorversion": 75})
		ids = [c.kwargs["params"]["requestid"] for c in req.call_args_list]
		self.assertEqual(len(ids), 2)
		self.assertEqual(ids[0], ids[1])
		self.assertEqual(len(ids[0]), 32)

	def test_reads_have_no_requestid(self):
		with mock.patch("quickbooks_connector.core.oauth.get_valid_access_token", return_value="t"), \
			mock.patch.object(api.requests, "request", return_value=_ok({"Invoice": {}})) as req:
			_client().make_request("invoice/1", params={"minorversion": 75})
		self.assertNotIn("requestid", req.call_args.kwargs["params"])

	def test_each_write_gets_its_own_id(self):
		with mock.patch("quickbooks_connector.core.oauth.get_valid_access_token", return_value="t"), \
			mock.patch.object(api.requests, "request", return_value=_ok({"Invoice": {}})) as req:
			c = _client()
			c.make_request("invoice", method="POST", data={})
			c.make_request("invoice", method="POST", data={})
		a, b = [x.kwargs["params"]["requestid"] for x in req.call_args_list]
		self.assertNotEqual(a, b)


class TestOnlyTheApiClientCallsQuickBooks(unittest.TestCase):
	"""Every HTTP call to QuickBooks goes through QuickBooksAPI.make_request
	(requestid, Stale Object retry, timeouts, error logging). The only other
	HTTP calls allowed are the two OAuth token-endpoint posts, which are not
	QuickBooks API calls and cannot go through make_request (it needs a token)."""

	ALLOWED = {
		("core/client.py", "QuickBooksAPI.make_request"),
		("core/oauth.py", "exchange_code_for_tokens"),
		("core/oauth.py", "refresh_tokens"),
	}

	def test_no_requests_call_outside_the_client(self):
		import ast
		import os

		root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
		found = []
		for folder, _dirs, files in os.walk(root):
			if os.sep + "tests" in folder or "__pycache__" in folder:
				continue
			for name in files:
				if not name.endswith(".py"):
					continue
				path = os.path.join(folder, name)
				rel = os.path.relpath(path, root)
				if rel == os.path.join("core", "test_guard.py"):  # test-run guard: wraps requests to block Intuit, never calls it
					continue
				tree = ast.parse(open(path).read())
				found += [(rel, where, line) for where, line in _requests_uses(tree)]
		outside = [f for f in found if (f[0], f[1]) not in self.ALLOWED]
		self.assertEqual(outside, [], "requests used outside QuickBooksAPI.make_request: route it through make_request")
		self.assertEqual({(f[0], f[1]) for f in found}, self.ALLOWED)


def _requests_uses(tree):
	"""(enclosing function, line) of every requests.<x> other than
	requests.exceptions, and of `from requests import ...`."""
	import ast

	out = []

	def visit(node, scope):
		for child in ast.iter_child_nodes(node):
			inner = scope
			if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
				inner = f"{scope}.{child.name}" if scope else child.name
			if isinstance(child, ast.Attribute) and isinstance(child.value, ast.Name) and child.value.id == "requests" \
					and child.attr != "exceptions":
				out.append((scope, child.lineno))
			if isinstance(child, ast.ImportFrom) and (child.module or "").split(".")[0] == "requests" \
					and child.module != "requests.exceptions":
				out.append((scope, child.lineno))
			visit(child, inner)

	visit(tree, "")
	return out


class TestTokenRefreshLock(unittest.TestCase):
	def _settings(self):
		return SimpleNamespace(name="QS", client_id="c", token_endpoint="https://oauth/x", access_token="***",
			get_password=lambda f: "secret")

	def test_skips_when_another_process_already_refreshed(self):
		fresh = frappe._dict(expiry=add_to_date(now_datetime(), minutes=50), access_token="new", refresh_token="r")
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=self._settings()), \
			mock.patch("quickbooks_connector.core.oauth._latest_tokens", return_value=fresh), \
			mock.patch("quickbooks_connector.core.oauth._cache_token") as cache, mock.patch.object(api.requests, "post") as post:
			result = core_oauth.refresh_tokens(force=False)
		post.assert_not_called()
		self.assertFalse(result["refreshed"])
		cache.assert_called_once()

	def test_refreshes_when_expired_and_stores_directly(self):
		old = frappe._dict(expiry=add_to_date(now_datetime(), minutes=-1), access_token="old", refresh_token="r1")
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=self._settings()), \
			mock.patch("quickbooks_connector.core.oauth._latest_tokens", return_value=old), \
			mock.patch.object(api.requests, "post", return_value=_ok({"access_token": "a2", "refresh_token": "r2", "expires_in": 3600})) as post, \
			mock.patch("quickbooks_connector.core.oauth._store_tokens") as store, mock.patch("quickbooks_connector.core.sync_log.log_action"):
			result = core_oauth.refresh_tokens(force=False)
		self.assertTrue(result["refreshed"])
		self.assertEqual(post.call_args.kwargs["data"]["refresh_token"], "r1")
		store.assert_called_once()

	def test_lock_not_acquired(self):
		lock = mock.MagicMock()
		lock.acquire.return_value = False
		with mock.patch.object(frappe, "cache") as cache:
			cache.return_value.lock.return_value = lock
			result = core_oauth.refresh_tokens()
		self.assertFalse(result["success"])

	def test_tokens_never_written_to_redis(self):
		cache = mock.MagicMock()
		with mock.patch.object(frappe, "cache", return_value=cache), \
			mock.patch("frappe.utils.password.set_encrypted_password"), mock.patch.object(frappe.db, "set_value"), \
			mock.patch.object(frappe.db, "commit"), mock.patch("quickbooks_connector.core.sync_log.log_action"):
			core_oauth._store_tokens("QS", {"access_token": "a2", "refresh_token": "r2", "expires_in": 3600})
		cache.set_value.assert_not_called()
		cache.hset.assert_not_called()
		self.assertEqual(core_oauth._cached_token(), "a2")  # this request only
		frappe.local.qb_access_token = None

	def test_refresh_removes_legacy_token_keys(self):
		lock = mock.MagicMock()
		lock.acquire.return_value = True
		fresh = frappe._dict(expiry=add_to_date(now_datetime(), minutes=50), access_token="new", refresh_token="r")
		cache = mock.MagicMock()
		cache.lock.return_value = lock
		with mock.patch.object(frappe, "cache", return_value=cache), \
			mock.patch("quickbooks_connector.core.settings.get_settings", return_value=self._settings()), \
			mock.patch("quickbooks_connector.core.oauth._latest_tokens", return_value=fresh):
			core_oauth.refresh_tokens(force=False)
		deleted = {c.args[0] for c in cache.delete_value.call_args_list}
		self.assertEqual(deleted, set(core_oauth.LEGACY_TOKEN_KEYS))
		cache.set_value.assert_not_called()
		frappe.local.qb_access_token = None

	def test_latest_tokens_read_on_a_separate_connection(self):
		seen = {}
		fresh_db = mock.MagicMock()
		fresh_db.get_value.side_effect = lambda *a, **k: seen.setdefault("db", frappe.local.db) and "2026-12-02 10:00:00"
		own = frappe.local.db
		with mock.patch("frappe.database.get_db", return_value=fresh_db), \
			mock.patch("frappe.utils.password.get_decrypted_password", side_effect=lambda dt, n, f, **k: f"{f}-value"):
			tokens = core_oauth._latest_tokens("QS")
		self.assertIs(seen["db"], fresh_db)
		self.assertIs(frappe.local.db, own)
		fresh_db.close.assert_called_once()
		self.assertEqual(tokens.refresh_token, "refresh_token-value")

	def test_cached_token_used_first(self):
		with mock.patch("quickbooks_connector.core.oauth._cached_token", return_value="cached"), mock.patch("quickbooks_connector.core.settings.get_settings") as gs:
			self.assertEqual(core_oauth.get_valid_access_token(), "cached")
		gs.assert_not_called()


class TestPaymentAllocations(unittest.TestCase):
	def _alloc(self, lines, total, names):
		from quickbooks_connector.payments import pull as qb_payments

		record = {"TotalAmt": total, "Line": lines}
		with mock.patch.object(frappe, "db", mock.MagicMock()):
			frappe.db.get_value.side_effect = lambda dt, f, field: names.get(f["quickbooks_id"])
			return qb_payments.desired_allocations(qb_payments.PAY_SPECS["Payment"], record)

	def test_simple(self):
		lines = [{"Amount": 200, "LinkedTxn": [{"TxnId": "201", "TxnType": "Invoice"}]}]
		self.assertEqual(self._alloc(lines, 200, {"201": "SI-1"}), {"SI-1": 200})

	def test_credit_reduces_money_allocation(self):
		lines = [{"Amount": 100, "LinkedTxn": [{"TxnId": "201", "TxnType": "Invoice"}]},
			{"Amount": 30, "LinkedTxn": [{"TxnId": "205", "TxnType": "CreditMemo"}]}]
		self.assertEqual(self._alloc(lines, 70, {"201": "SI-1"}), {"SI-1": 70})

	def test_unknown_invoice_left_unallocated(self):
		lines = [{"Amount": 50, "LinkedTxn": [{"TxnId": "999", "TxnType": "Invoice"}]}]
		self.assertEqual(self._alloc(lines, 50, {}), {})

	def test_capped_at_total(self):
		lines = [{"Amount": 80, "LinkedTxn": [{"TxnId": "1", "TxnType": "Invoice"}]},
			{"Amount": 80, "LinkedTxn": [{"TxnId": "2", "TxnType": "Invoice"}]}]
		self.assertEqual(self._alloc(lines, 100, {"1": "A", "2": "B"}), {"A": 80, "B": 20})

	def test_voided_payment(self):
		from quickbooks_connector.payments import pull as qb_payments

		self.assertTrue(qb_payments.is_voided_payment({"TotalAmt": 0, "PrivateNote": "Voided"}))
		# voided through the API: total 0, no lines, no note (Payment 367 on the sandbox)
		self.assertTrue(qb_payments.is_voided_payment({"TotalAmt": 0, "Line": [], "PrivateNote": None}))
		# a $0 "link credits to charges" payment is not a void
		self.assertFalse(qb_payments.is_voided_payment({"TotalAmt": 0, "Line": [{"Amount": 20, "LinkedTxn": [{"TxnType": "CreditMemo"}]}]}))
		self.assertFalse(qb_payments.is_voided_payment({"TotalAmt": 50, "Line": []}))


class TestPaidDocumentEditAndVoid(unittest.TestCase):
	"""Real ERPNext documents (rolled back afterwards): a paid Sales Invoice
	edited and voided in QuickBooks. Every QuickBooks path raises, so the
	test also proves nothing is sent to QuickBooks."""

	@classmethod
	def setUpClass(cls):
		from quickbooks_connector.tests import fixtures

		cls.company = fixtures.ensure_test_company()
		cls.customer = fixtures.ensure_customer("QB Test Paid Customer", "TEST-C-9001")
		cls.item = fixtures.ensure_service_item("QB-TEST-PAID-ITEM", "TEST-I-9001")
		fixtures.ensure_price_list("Standard Selling USD", "USD")
		frappe.db.commit()

	def setUp(self):
		frappe.db.rollback()
		self.blocked = []
		boom = lambda *a, **k: self.blocked.append((a, k)) or (_ for _ in ()).throw(AssertionError("QuickBooks called"))
		self.patches = [mock.patch.object(core_client.QuickBooksAPI, "make_request", side_effect=boom),
			mock.patch.object(api.requests, "request", side_effect=boom), mock.patch.object(api.requests, "post", side_effect=boom),
			mock.patch.object(api.requests, "get", side_effect=boom)]
		for p in self.patches:
			p.start()
		frappe.flags.in_quickbooks_pull = True

	def tearDown(self):
		frappe.flags.in_quickbooks_pull = False
		for p in self.patches:
			p.stop()
		frappe.db.rollback()

	def _paid_invoice(self, qty=1, paid=60):
		from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

		si = frappe.new_doc("Sales Invoice")
		si.update({"company": self.company, "customer": self.customer.name, "currency": "USD",
			"selling_price_list": "Standard Selling USD", "posting_date": frappe.utils.today(), "due_date": frappe.utils.today(),
			"set_posting_time": 1, "quickbooks_id": "TEST-9001", "quickbooks_entity": "Invoice", "quickbooks_sync_token": "0"})
		si.append("items", {"item_code": self.item.name, "qty": qty, "rate": 120})
		si.flags.from_quickbooks = True
		si.insert(); si.submit()
		pe = get_payment_entry("Sales Invoice", si.name)
		pe.paid_amount = pe.received_amount = paid
		pe.references[0].allocated_amount = paid
		pe.reference_no, pe.reference_date = "T-1", frappe.utils.today()
		pe.quickbooks_payment_id = "TEST-9101"
		pe.flags.from_quickbooks = True
		pe.insert(); pe.submit()
		return si, pe

	def _record(self, qty):
		return {"Id": "TEST-9001", "SyncToken": "1", "DocNumber": "T-9001", "TxnDate": frappe.utils.today(),
			"CustomerRef": {"value": self.customer.quickbooks_id}, "TotalAmt": 120 * qty,
			"Line": [{"DetailType": "SalesItemLineDetail", "Amount": 120 * qty,
				"SalesItemLineDetail": {"ItemRef": {"value": self.item.quickbooks_id}, "Qty": qty, "UnitPrice": 120}}]}

	def _ctx(self):
		from quickbooks_connector import qb_pull
		from quickbooks_connector.pull import context as pull_context

		settings = SimpleNamespace(company=self.company, get=lambda k, d=None: None)
		return qb_pull, pull_context.PullContext(mock.MagicMock(), settings)

	def test_edit_moves_payment_and_calls_nothing(self):
		si, pe = self._paid_invoice()
		qb_pull, ctx = self._ctx()
		with mock.patch("quickbooks_connector.core.sync_log.log_action"):
			ctx.on_edit(qb_pull.SPECS["Invoice"], si.name, self._record(qty=3), "1")
		new_si = frappe.db.get_value("Sales Invoice", {"amended_from": si.name}, ["name", "docstatus", "grand_total", "outstanding_amount"], as_dict=True)
		new_pe = frappe.db.get_value("Payment Entry", {"amended_from": pe.name}, ["name", "docstatus"], as_dict=True)
		self.assertEqual(frappe.db.get_value("Sales Invoice", si.name, "docstatus"), 2)
		self.assertEqual(frappe.db.get_value("Payment Entry", pe.name, "docstatus"), 2)
		self.assertEqual((new_si.docstatus, new_si.grand_total, new_si.outstanding_amount), (1, 360, 300))
		self.assertEqual(new_pe.docstatus, 1)
		refs = frappe.get_all("Payment Entry Reference", filters={"parent": new_pe.name}, fields=["reference_name", "allocated_amount"])
		self.assertEqual([(r.reference_name, r.allocated_amount) for r in refs], [(new_si.name, 60)])
		self.assertEqual(self.blocked, [])

	def test_void_keeps_payment_as_advance_and_calls_nothing(self):
		si, pe = self._paid_invoice()
		qb_pull, ctx = self._ctx()
		with mock.patch("quickbooks_connector.core.sync_log.log_action"):
			ctx.cancel_linked(qb_pull.SPECS["Invoice"], si.name, {"Id": "TEST-9001"}, "Voided")
		self.assertEqual(frappe.db.get_value("Sales Invoice", si.name, "docstatus"), 2)
		advance = frappe.db.get_value("Payment Entry", {"amended_from": pe.name}, ["name", "docstatus", "unallocated_amount"], as_dict=True)
		self.assertEqual((advance.docstatus, advance.unallocated_amount), (1, 60))
		self.assertEqual(frappe.get_all("Payment Entry Reference", filters={"parent": advance.name}), [])
		self.assertEqual(self.blocked, [])


class TestPhase3Purchase(unittest.TestCase):
	def test_parent_group_from_settings_then_default(self):
		from quickbooks_connector.masters import accounts as qb_accounts

		ctx = SimpleNamespace(company="C", settings=SimpleNamespace(get=lambda k: [frappe._dict(qbo_account_type="Expense", parent_account="Ops - C")] if k == "account_type_map" else None))
		self.assertEqual(qb_accounts.parent_group(ctx, "Expense"), "Ops - C")
		ctx.settings = SimpleNamespace(get=lambda k: None)
		with mock.patch.object(frappe, "db", mock.MagicMock()):
			frappe.db.get_value.side_effect = lambda dt, f, field="name": f"{f['account_name']} - C"
			self.assertEqual(qb_accounts.parent_group(ctx, "Credit Card"), "Current Liabilities - C")
			self.assertEqual(qb_accounts.parent_group(ctx, "Bank"), "Bank Accounts - C")
			with self.assertRaises(frappe.ValidationError):
				qb_accounts.parent_group(ctx, "Unknown Type")

	def test_expense_payee_decides_document(self):
		from quickbooks_connector.purchases import expense_pull as qb_expenses

		self.assertTrue(qb_expenses.wants_purchase_invoice({"EntityRef": {"type": "Vendor", "value": "1"}}))
		self.assertFalse(qb_expenses.wants_purchase_invoice({"EntityRef": {"type": "Customer", "value": "1"}}))
		self.assertFalse(qb_expenses.wants_purchase_invoice({}))

	def test_expense_financial_changes(self):
		from quickbooks_connector.purchases import expense_pull as qb_expenses

		pi = SimpleNamespace(doctype="Purchase Invoice", items=[SimpleNamespace(amount=70), SimpleNamespace(amount=45.5)],
			grand_total=115.5, posting_date="2026-12-02")
		record = {"EntityRef": {"type": "Vendor"}, "TotalAmt": 115.5, "TxnDate": "2026-12-02", "Line": [
			{"DetailType": "AccountBasedExpenseLineDetail", "Amount": 70}, {"DetailType": "AccountBasedExpenseLineDetail", "Amount": 45.5}]}
		self.assertEqual(qb_expenses.financial_changes(pi, record), [])
		record["Line"][0]["Amount"] = 90
		record["TotalAmt"] = 135.5
		self.assertEqual(qb_expenses.financial_changes(pi, record), ["lines", "total"])
		record["EntityRef"] = {"type": "Customer"}
		self.assertIn("payee", qb_expenses.financial_changes(pi, record))

	def test_foreign_currency_expense_journal_entry_balances(self):
		from quickbooks_connector.purchases import expense_pull as qb_expenses
		from quickbooks_connector.masters import accounts as qb_accounts

		currency = {"EUR Petty Cash": "EUR", "Meals": "USD", "Office": "USD"}
		cached = {("Company", "default_currency"): "USD", ("Company", "cost_center"): "Main - C"}

		def get_cached_value(doctype, name, field):
			if doctype == "Account":
				return currency[name] if field == "account_currency" else ("Balance Sheet" if name == "EUR Petty Cash" else "Profit and Loss")
			return cached[(doctype, field)]

		refs = {"1": "EUR Petty Cash", "13": "Meals", "15": "Office"}
		record = {"Id": "368", "SyncToken": "0", "TxnDate": "2026-12-02", "CurrencyRef": {"value": "EUR"}, "ExchangeRate": 1.09,
			"AccountRef": {"value": "1"}, "TotalAmt": 80.55, "Line": [
				{"DetailType": "AccountBasedExpenseLineDetail", "Amount": 50, "AccountBasedExpenseLineDetail": {"AccountRef": {"value": "13"}}},
				{"DetailType": "AccountBasedExpenseLineDetail", "Amount": 30.55, "AccountBasedExpenseLineDetail": {"AccountRef": {"value": "15"}}}]}
		with mock.patch.object(qb_accounts, "ensure_account", side_effect=lambda ctx, ref: refs[ref["value"]]), \
			mock.patch.object(frappe, "get_cached_value", side_effect=get_cached_value):
			je = qb_expenses._build_journal_entry(SimpleNamespace(company="C"), record, None)
			rows = {r.account: r for r in je.accounts}
			self.assertEqual((rows["EUR Petty Cash"].credit_in_account_currency, rows["EUR Petty Cash"].exchange_rate), (80.55, 1.09))
			self.assertEqual((rows["Meals"].debit_in_account_currency, rows["Meals"].exchange_rate), (54.5, 1))
			base = lambda r, f: flt(r.get(f + "_in_account_currency") * r.exchange_rate, 2)
			self.assertAlmostEqual(sum(base(r, "debit") for r in je.accounts), sum(base(r, "credit") for r in je.accounts), places=2)
			self.assertTrue(je.multi_currency)
			# the same record pulled again is not an edit
			for r in je.accounts:
				r.debit, r.credit = base(r, "debit"), base(r, "credit")
			self.assertEqual(qb_expenses.financial_changes(je, record), [])
			record["ExchangeRate"] = 1.12
			self.assertIn("total", qb_expenses.financial_changes(je, record))

	def test_card_refund_journal_entry_is_reversed(self):
		from quickbooks_connector.purchases import expense_pull as qb_expenses
		from quickbooks_connector.masters import accounts as qb_accounts

		def get_cached_value(doctype, name, field):
			if doctype == "Account":
				return "USD" if field == "account_currency" else ("Balance Sheet" if name == "Visa" else "Profit and Loss")
			return {"default_currency": "USD", "cost_center": "Main - C"}[field]

		record = {"Id": "9", "SyncToken": "0", "TxnDate": "2026-12-02", "Credit": True, "PaymentType": "CreditCard",
			"AccountRef": {"value": "1"}, "TotalAmt": 25, "Line": [
				{"DetailType": "AccountBasedExpenseLineDetail", "Amount": 25, "AccountBasedExpenseLineDetail": {"AccountRef": {"value": "2"}}}]}
		with mock.patch.object(qb_accounts, "ensure_account", side_effect=lambda ctx, ref: {"1": "Visa", "2": "Fuel"}[ref["value"]]), \
			mock.patch.object(frappe, "get_cached_value", side_effect=get_cached_value):
			je = qb_expenses._build_journal_entry(SimpleNamespace(company="C"), record, None)
		rows = {r.account: (r.debit_in_account_currency, r.credit_in_account_currency) for r in je.accounts}
		self.assertEqual(rows, {"Visa": (25, 0), "Fuel": (0, 25)})
		self.assertIn("card refund", je.user_remark)
		for r in je.accounts:
			r.debit, r.credit = r.debit_in_account_currency, r.credit_in_account_currency
		self.assertEqual(qb_expenses.financial_changes(je, record), [])

	def test_card_refund_to_vendor_is_a_paid_return(self):
		from quickbooks_connector.purchases import expense_pull as qb_expenses

		ctx = mock.MagicMock()
		built = SimpleNamespace(update=lambda d: None, run_method=lambda m: None, grand_total=-25, remarks=None)
		ctx.build.return_value = built
		record = {"Id": "9", "Credit": True, "PaymentType": "CreditCard", "EntityRef": {"value": "5", "type": "Vendor"},
			"AccountRef": {"value": "1"}, "Line": []}
		with mock.patch.object(qb_expenses.qb_accounts, "ensure_account", return_value="Visa"), \
			mock.patch.object(qb_expenses, "mode_of_payment", return_value="Credit Card"):
			doc = qb_expenses._build_purchase_invoice(ctx, record, None)
		self.assertEqual(ctx.build.call_args.args[0].entity, "VendorCredit")  # negative quantities
		self.assertEqual(doc.paid_amount, -25)
		pi = SimpleNamespace(doctype="Purchase Invoice", items=[SimpleNamespace(amount=-25)], grand_total=-25,
			posting_date="2026-12-02", is_return=1)
		record.update({"TotalAmt": 25, "TxnDate": "2026-12-02", "Line": [{"DetailType": "AccountBasedExpenseLineDetail", "Amount": 25}]})
		self.assertEqual(qb_expenses.financial_changes(pi, record), [])

	def test_purchase_line_item_or_account(self):
		from quickbooks_connector.tax import payloads as qb_tax

		row = SimpleNamespace(item_code="HOSE", qty=2, amount=36)
		item = qb_tax.purchase_line(row, "80", None, 36.0, "d", item_id="55")
		self.assertEqual(item["DetailType"], "ItemBasedExpenseLineDetail")
		self.assertEqual(item["ItemBasedExpenseLineDetail"], {"ItemRef": {"value": "55"}, "Qty": 2.0, "UnitPrice": 18.0})
		account = qb_tax.purchase_line(row, "80", "12", 36.0, "d", item_id=None)
		self.assertEqual(account["AccountBasedExpenseLineDetail"], {"AccountRef": {"value": "80"}, "TaxCodeRef": {"value": "12"}})

	def test_sales_only_quickbooks_item_goes_as_account_line(self):
		frappe.local.qb_purchasable_items = {}
		row = SimpleNamespace(item_code="Design")
		client = mock.MagicMock()
		client.make_request.return_value = {"Item": {"Id": "4", "IncomeAccountRef": {"value": "1"}}}
		with mock.patch.object(frappe, "db", mock.MagicMock()), mock.patch("quickbooks_connector.core.client.QuickBooksAPI", return_value=client):
			frappe.db.get_value.return_value = "4"
			self.assertIsNone(bill_lines._purchase_item_id(row))
			frappe.local.qb_purchasable_items = {}
			client.make_request.return_value = {"Item": {"Id": "4", "ExpenseAccountRef": {"value": "80"}}}
			self.assertEqual(bill_lines._purchase_item_id(row), "4")
		frappe.local.qb_purchasable_items = {}
		self.assertIsNone(bill_lines._purchase_item_id(SimpleNamespace(item_code="QuickBooks Expense")))


class TestPhase4Currency(unittest.TestCase):
	def test_payload_gets_currency_only_when_foreign(self):
		from quickbooks_connector.core import currency as qb_currency

		with mock.patch.object(qb_currency, "company_currency", return_value="USD"):
			eur = qb_currency.apply_to_payload({}, SimpleNamespace(currency="EUR", company="C", conversion_rate=1.09))
			usd = qb_currency.apply_to_payload({}, SimpleNamespace(currency="USD", company="C", conversion_rate=1))
		self.assertEqual(eur, {"CurrencyRef": {"value": "EUR"}, "ExchangeRate": 1.09})
		self.assertEqual(usd, {})
		self.assertEqual(qb_currency.apply_to_payload({}, SimpleNamespace()), {})  # test doubles without currency

	def test_existing_party_account_in_currency_reused(self):
		from quickbooks_connector.core import currency as qb_currency

		with mock.patch.object(frappe, "db", mock.MagicMock()), mock.patch.object(frappe, "get_cached_value", return_value="EUR"):
			frappe.db.get_value.return_value = "Debtors EUR - C"
			self.assertEqual(qb_currency.party_account("Customer", "Berlin", "C", "EUR"), "Debtors EUR - C")

	def test_customer_payload_currency(self):
		from quickbooks_connector.masters import ensure as qb_masters

		doc = frappe._dict(name="Lyon", customer_name="Lyon", customer_type="Company", default_currency="EUR")
		doc.get = lambda k, d=None: dict(doc).get(k, d)
		api_ = SimpleNamespace(settings=SimpleNamespace(company="C"))
		with mock.patch.object(qb_masters, "_primary_bill_addr", return_value={}), \
			mock.patch.object(frappe, "get_cached_value", return_value="USD"):
			payload = qb_masters._party_payload("Customer", doc, "Lyon", api_)
		self.assertEqual(payload["CurrencyRef"], {"value": "EUR"})


def _fault(status, code, message="Stale Object Error"):
	r = requests.Response()
	r.status_code = status
	r._content = frappe.as_json({"Fault": {"Error": [{"Message": message, "code": code}]}}).encode()
	return r


class TestPhase5Hardening(unittest.TestCase):
	def test_stale_object_reread_and_retried_once(self):
		calls = []

		def request(method, url, headers=None, json=None, params=None, timeout=None):
			calls.append((method, url.rsplit("/", 1)[-1], dict(json or {}), dict(params or {})))
			if method == "POST" and len([c for c in calls if c[0] == "POST"]) == 1:
				raise requests.exceptions.HTTPError("400", response=_fault(400, "5010"))
			if method == "GET":
				return _ok({"Invoice": {"Id": "9", "SyncToken": "4"}})
			return _ok({"Invoice": {"Id": "9", "SyncToken": "5"}})

		with mock.patch("quickbooks_connector.core.oauth.get_valid_access_token", return_value="t"), \
			mock.patch.object(api.requests, "request", side_effect=request), mock.patch.object(frappe, "log_error"):
			result = _client().make_request("invoice", method="POST", data={"Id": "9", "SyncToken": "2", "sparse": True})
		self.assertEqual(result["Invoice"]["SyncToken"], "5")
		posts = [c for c in calls if c[0] == "POST"]
		self.assertEqual([p[2]["SyncToken"] for p in posts], ["2", "4"])
		self.assertNotEqual(posts[0][3]["requestid"], posts[1][3]["requestid"])

	def test_stale_sandbox_shape_retried(self):
		# the Intuit sandbox sends no code, only Message "StaleObjectError"
		posts = []

		def request(method, url, **kw):
			if method == "GET":
				return _ok({"Vendor": {"Id": "7", "SyncToken": "3"}})
			posts.append(kw["json"]["SyncToken"])
			if len(posts) == 1:
				raise requests.exceptions.HTTPError("400", response=_fault(400, "", "StaleObjectError"))
			return _ok({"Vendor": {"Id": "7", "SyncToken": "4"}})

		with mock.patch("quickbooks_connector.core.oauth.get_valid_access_token", return_value="t"), \
			mock.patch.object(api.requests, "request", side_effect=request), mock.patch.object(frappe, "log_error"):
			_client().make_request("vendor", method="POST", data={"Id": "7", "SyncToken": "1", "sparse": True})
		self.assertEqual(posts, ["1", "3"])

	def test_stale_twice_gives_up(self):
		def request(method, url, **kw):
			if method == "GET":
				return _ok({"Invoice": {"Id": "9", "SyncToken": "4"}})
			raise requests.exceptions.HTTPError("400", response=_fault(400, "5010"))

		with mock.patch("quickbooks_connector.core.oauth.get_valid_access_token", return_value="t"), \
			mock.patch.object(api.requests, "request", side_effect=request), mock.patch.object(frappe, "log_error"):
			with self.assertRaises(frappe.ValidationError) as ctx:
				_client().make_request("invoice", method="POST", data={"Id": "9", "SyncToken": "2"})
		self.assertIn("5010", str(ctx.exception))

	def test_other_errors_not_retried(self):
		with mock.patch("quickbooks_connector.core.oauth.get_valid_access_token", return_value="t"), \
			mock.patch.object(api.requests, "request", side_effect=requests.exceptions.HTTPError("400", response=_fault(400, "6240"))) as req, \
			mock.patch.object(frappe, "log_error"):
			with self.assertRaises(frappe.ValidationError):
				_client().make_request("invoice", method="POST", data={"Id": "9", "SyncToken": "2"})
		self.assertEqual(req.call_count, 1)

	# master push tests: test_master_sync.py


class TestReconcile(unittest.TestCase):
	def test_match_and_mismatch_explained_without_writes(self):
		import io
		from contextlib import redirect_stdout

		from quickbooks_connector.reports import reconcile

		qbo = [
			{"Id": "1", "DocNumber": "A", "Balance": 100, "CustomerRef": {"value": "10"}},
			{"Id": "2", "DocNumber": "B", "Balance": 50, "CustomerRef": {"value": "11"}, "CurrencyRef": {"value": "EUR"}},
			{"Id": "3", "DocNumber": "C", "Balance": 30, "CustomerRef": {"value": "12", "name": "Sample"}},
		]
		erp = [
			frappe._dict(name="SINV-1", customer="Alpha", currency="USD", outstanding_amount=100, quickbooks_id="1"),
			frappe._dict(name="SINV-2", customer="Beta", currency="EUR", outstanding_amount=80, quickbooks_id="2"),
			frappe._dict(name="SINV-3", customer="Beta", currency="EUR", outstanding_amount=20, quickbooks_id=None),
		]
		out = io.StringIO()
		with mock.patch.object(reconcile, "_party_names", return_value={"10": "Alpha", "11": "Beta"}), \
			mock.patch.object(reconcile, "_why_not_open_in_erpnext", return_value="not in ERPNext (not pulled yet)"), \
			mock.patch("quickbooks_connector.core.client.QuickBooksAPI"), mock.patch.object(frappe, "db", mock.MagicMock()) as db, \
			redirect_stdout(out):
			result = reconcile._compare("Customers", "Invoice", "CustomerRef", "Sales Invoice", "Customer", "customer", qbo, erp, "USD")
		self.assertEqual((result["match"], result["mismatch"]), (1, 2))
		beta = next(r for r in result["rows"] if r["party"] == "Beta")
		self.assertEqual((beta["currency"], beta["quickbooks"], beta["erpnext"], beta["diff"]), ("EUR", 50, 100, 50))
		text = out.getvalue()
		self.assertIn("SINV-2 / QuickBooks 2: ERPNext 80.00 vs QuickBooks 50.00", text)
		self.assertIn("SINV-3 open 20.00: never synced", text)
		self.assertIn("QuickBooks Invoice 3 (C) open 30.00: not in ERPNext", text)
		db.set_value.assert_not_called()
		db.commit.assert_not_called()


class TestCreditLinks(unittest.TestCase):
	"""QuickBooks applies a credit memo / vendor credit through a $0 payment."""

	RECORD = {"Id": "164", "TxnDate": "2026-11-27", "Line": [
		{"Amount": 108.25, "LinkedTxn": [{"TxnId": "145", "TxnType": "Invoice"}]},
		{"Amount": 216.5, "LinkedTxn": [{"TxnId": "34", "TxnType": "Invoice"}]},
		{"Amount": 324.75, "LinkedTxn": [{"TxnId": "163", "TxnType": "CreditMemo"}]}]}

	applied = {}

	def _run(self, note, applied=None, invoices=None, outstanding=None):
		from quickbooks_connector.payments import credits as qb_credits
		from quickbooks_connector.payments import pull as qb_payments

		self.applied = applied or {}

		invoices = invoices or {"145": "SINV-6", "34": "SINV-28"}
		outstanding = outstanding or {"SINV-6": 108.25, "SINV-28": 375.0}

		def get_value(doctype, filters, fields=None, **kw):
			if isinstance(filters, dict) and filters.get("is_return") == 0:
				return invoices.get(filters["quickbooks_id"])
			if isinstance(filters, dict) and filters.get("is_return") == 1:
				return note
			return outstanding[filters]

		ctx = mock.MagicMock()
		with mock.patch.object(frappe, "db", mock.MagicMock()) as db, \
			mock.patch.object(qb_credits, "already_applied", side_effect=lambda note, target: self.applied.get(target, 0)), \
			mock.patch.object(qb_credits, "_allocation_entry", side_effect=lambda *a: SimpleNamespace(name="JV")) as alloc:
			db.get_value.side_effect = get_value
			db.exists.return_value = False
			qb_credits.link_credit_notes(ctx, qb_payments.PAY_SPECS["Payment"], self.RECORD, [("163", 324.75)])
		return [(a.args[1], a.args[2], a.args[3]) for a in alloc.call_args_list], ctx

	def test_return_with_its_own_open_credit_is_applied(self):
		# Weiskopf: SINV-11 is a return against paid SINV-10, its credit open on itself
		note = frappe._dict(name="SINV-11", outstanding_amount=-324.75, return_against="SINV-10")
		allocations, ctx = self._run(note)
		self.assertEqual(allocations, [("SINV-11", "SINV-6", 108.25), ("SINV-11", "SINV-28", 216.5)])
		ctx.partial.assert_not_called()

	def test_each_invoice_gets_at_most_what_quickbooks_applied_to_it(self):
		note = frappe._dict(name="SINV-11", outstanding_amount=-324.75, return_against="SINV-10")
		allocations, _ctx = self._run(note, outstanding={"SINV-6": 500.0, "SINV-28": 375.0})
		self.assertEqual(allocations, [("SINV-11", "SINV-6", 108.25), ("SINV-11", "SINV-28", 216.5)])

	def test_applied_invoice_missing_in_erpnext_fails_instead_of_misallocating(self):
		# live: Invoice 145 not in ERPNext put the whole 324.75 on SINV-28
		note = frappe._dict(name="SINV-11", outstanding_amount=-324.75, return_against="SINV-10")
		with self.assertRaises(frappe.ValidationError) as cm:
			self._run(note, invoices={"34": "SINV-28"})
		self.assertIn("Invoice 145 applied by Payment 164 is not in ERPNext", str(cm.exception))

	def test_credit_already_applied_to_the_same_invoices_is_left_alone(self):
		# QBI-00495: applied by hand earlier (Credit Note entry), same invoices as QuickBooks
		note = frappe._dict(name="SINV-11", outstanding_amount=0, return_against="SINV-10")
		allocations, ctx = self._run(note, applied={"SINV-6": 108.25, "SINV-28": 216.5})
		self.assertEqual(allocations, [])
		ctx.partial.assert_not_called()

	def test_credit_already_used_in_erpnext_opens_an_issue(self):
		note = frappe._dict(name="SINV-11", outstanding_amount=0, return_against="SINV-10")
		allocations, ctx = self._run(note)
		self.assertEqual(allocations, [])
		ctx.partial.assert_called_once()
		self.assertIn("already used against SINV-10", ctx.partial.call_args.args[3])


class TestLinkedPaymentsAndImport(unittest.TestCase):
	def _ctx(self, responses):
		from quickbooks_connector.pull import context as pull_context

		ctx = pull_context.PullContext.__new__(pull_context.PullContext)
		ctx.api = mock.MagicMock()
		ctx.api.make_request.side_effect = lambda endpoint, **kw: responses.get(endpoint, {})
		ctx.applied = []
		ctx.apply = lambda entity, record: ctx.applied.append((entity, record["Id"]))
		ctx.run_in_savepoint = lambda entity, record, fn, operation=None: fn()
		return ctx

	def test_document_pull_fetches_its_linked_payments(self):
		ctx = self._ctx({"payment/164": {"Payment": {"Id": "164"}}, "billpayment/160": {"BillPayment": {"Id": "160"}}})
		invoice = {"Id": "34", "LinkedTxn": [{"TxnType": "Payment", "TxnId": "164"}, {"TxnType": "Payment", "TxnId": "164"},
			{"TxnType": "BillPaymentCheck", "TxnId": "160"}, {"TxnType": "Estimate", "TxnId": "9"}]}
		ctx.process("Invoice", invoice)
		self.assertEqual(ctx.applied, [("Invoice", "34"), ("Payment", "164"), ("BillPayment", "160")])

	def test_payment_pull_does_not_recurse(self):
		ctx = self._ctx({})
		ctx.process("Payment", {"Id": "164", "LinkedTxn": [{"TxnType": "Payment", "TxnId": "1"}]})
		self.assertEqual(ctx.applied, [("Payment", "164")])

	def test_deleted_linked_payment_is_ignored(self):
		ctx = self._ctx({})  # GET answers {} (610, missing_ok)
		ctx.process("Bill", {"Id": "159", "LinkedTxn": [{"TxnType": "BillPaymentCheck", "TxnId": "160"}]})
		self.assertEqual(ctx.applied, [("Bill", "159")])

	def test_import_order_and_since(self):
		from quickbooks_connector.pull import first_import as pull_import
		from quickbooks_connector.pull import specs as pull_specs

		order = []
		settings = SimpleNamespace(sync_start_date="2025-01-01", get=lambda k: "2025-01-01" if k == "sync_start_date" else None)
		lock = mock.MagicMock()
		lock.acquire.return_value = True

		def changed(api, entity, since):
			order.append((entity, str(since)))
			return [{"Id": "1"}]

		with mock.patch.object(frappe, "cache") as cache, mock.patch("quickbooks_connector.core.settings.get_settings", return_value=settings), \
			mock.patch("quickbooks_connector.core.client.QuickBooksAPI"), mock.patch("quickbooks_connector.pull.context.PullContext") as ctx_class, \
			mock.patch("quickbooks_connector.pull.fetch.query_changed", side_effect=changed), \
			mock.patch("quickbooks_connector.pull.run.pull_master", return_value="created") as master, \
			mock.patch("quickbooks_connector.pull.run.pull_deleted_and_voided") as deleted, \
			mock.patch("quickbooks_connector.core.currency.pull_currencies"), mock.patch("quickbooks_connector.core.sync_log.log_action"), \
			mock.patch.object(frappe.db, "commit"):
			cache.return_value.lock.return_value = lock
			ctx_class.return_value.summary.return_value = {"failed": 0}
			result = pull_import.run_import()
		# deletes come only from CDC, which answers at most 30 days back
		deleted.assert_called_once()
		cdc_since = deleted.call_args.args[1]
		self.assertGreaterEqual(cdc_since, frappe.utils.add_days(frappe.utils.now_datetime(), -31))
		self.assertEqual([e for e, _ in order], ["Customer", "Vendor", "Item", *pull_specs.PULL_ORDER])
		self.assertTrue(all(s.startswith("2025-01-01") for _, s in order))
		self.assertEqual(master.call_count, 3)
		self.assertEqual(ctx_class.return_value.process.call_count, len(pull_specs.PULL_ORDER))
		self.assertEqual(result["masters"]["Customer"], {"created": 1})
		lock.release.assert_called_once()

	def test_master_failure_opens_issue(self):
		from quickbooks_connector.pull import run as pull_run

		with mock.patch("quickbooks_connector.masters.party_pull.create_or_update_customer", return_value="error"), \
			mock.patch("quickbooks_connector.core.issues.record_failure") as failure, mock.patch.object(frappe.db, "commit"), \
			mock.patch.object(frappe.db, "savepoint"), mock.patch.object(frappe.db, "rollback"):
			self.assertEqual(pull_run.pull_master("Customer", {"Id": "7", "DisplayName": "X"}, "create_or_update_customer"), "failed")
		self.assertEqual(failure.call_args.kwargs["entity"], "Customer")

	def test_first_pull_starts_at_sync_start_date(self):
		from quickbooks_connector.pull import run as pull_run

		seen = []
		settings = frappe._dict(name="QS", is_connected=1, last_pull_at=None, sync_start_date="2025-01-01")
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=settings), \
			mock.patch("quickbooks_connector.core.client.QuickBooksAPI"), mock.patch("quickbooks_connector.pull.context.PullContext"), \
			mock.patch("quickbooks_connector.pull.fetch.query_changed", side_effect=lambda api, e, since: seen.append(since) or []), \
			mock.patch("quickbooks_connector.pull.run.pull_deleted_and_voided"), mock.patch("quickbooks_connector.core.currency.pull_currencies"), \
			mock.patch("quickbooks_connector.core.sync_log.log_action"), mock.patch.object(frappe.db, "set_value"), mock.patch.object(frappe.db, "commit"):
			pull_run._run_pull()
		self.assertTrue(str(seen[0]).startswith("2024-12-31 23:"))  # minus the overlap


class TestPaymentVoidOnlyOnCancel(unittest.TestCase):
	def test_no_void_payment_action(self):
		import os
		import re

		from quickbooks_connector import api

		self.assertFalse(hasattr(api, "manual_void_payment"))
		root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
		for folder, _dirs, files in os.walk(root):
			if os.sep + "tests" in folder:
				continue
			for name in files:
				if name.endswith((".py", ".js", ".json")):
					text = open(os.path.join(folder, name)).read()
					self.assertNotRegex(text, r"void_payment\b", name)
		# the only caller of the void is the Payment Entry cancel hook
		from quickbooks_connector import hooks

		self.assertEqual(hooks.doc_events["Payment Entry"]["on_cancel"],
			["quickbooks_connector.payments.hooks.on_payment_entry_cancel", "quickbooks_connector.pull.deleted.on_cancel",
				"quickbooks_connector.payments.checks.on_cancel"])  # the last one only closes Sync Issues (#34)

	def test_cancel_voids_and_clears_the_link(self):
		from quickbooks_connector.payments import hooks as qb_payment_hooks

		client = mock.MagicMock()
		client.make_request.side_effect = lambda endpoint, **kw: {"Payment": {"SyncToken": "2"}} if "/" in endpoint else {}
		doc = frappe._dict(name="PE-1", quickbooks_payment_id="367", flags=frappe._dict())
		with mock.patch.object(qb_payment_hooks, "get_settings", return_value=SimpleNamespace(is_connected=1)), \
			mock.patch("quickbooks_connector.core.client.QuickBooksAPI", return_value=client), \
			mock.patch("quickbooks_connector.core.entity_map.rows_for_document", return_value=[]), \
			mock.patch("quickbooks_connector.core.entity_map.set_status") as set_status, \
			mock.patch("quickbooks_connector.core.sync_log.log_action"), mock.patch.object(frappe.db, "set_value") as set_value:
			qb_payment_hooks.on_payment_entry_cancel(doc)
		post = client.make_request.call_args_list[1]
		self.assertEqual(post.kwargs["params"]["operation"], "void")
		self.assertEqual(post.kwargs["data"], {"Id": "367", "SyncToken": "2", "sparse": True})
		# the link stays on the cancelled Payment Entry (an amendment fills the same payment again)
		set_status.assert_called_once_with("Payment", "367", "Deleted in QuickBooks")
		set_value.assert_called_once_with("Payment Entry", "PE-1", {"quickbooks_sync_status": "Deleted",
			"quickbooks_sync_error": ""}, update_modified=False)

	def test_void_refused_falls_back_to_zero_without_error_popup(self):
		# B7 in the demo practice: QuickBooks error 6000 on "void" for a payment entered in its own screen
		from quickbooks_connector.payments import hooks as qb_payment_hooks

		client = mock.MagicMock()
		posts = []

		def request(endpoint, method="GET", data=None, params=None, **kw):
			if method == "GET":
				return {"Payment": {"SyncToken": "1"}}
			posts.append((params or {}).get("operation"))
			if (params or {}).get("operation") == "void":
				frappe.msgprint("QuickBooks error 6000: You can't void this credit card amount")
				raise frappe.ValidationError("QuickBooks error 6000")
			return {"Payment": {"Id": "434", "TotalAmt": 0}}

		client.make_request.side_effect = request
		doc = frappe._dict(name="PE-67", quickbooks_payment_id="434", flags=frappe._dict())
		frappe.local.message_log = []
		with mock.patch.object(qb_payment_hooks, "get_settings", return_value=SimpleNamespace(is_connected=1)), \
			mock.patch("quickbooks_connector.core.client.QuickBooksAPI", return_value=client), \
			mock.patch("quickbooks_connector.core.entity_map.rows_for_document", return_value=[]), \
			mock.patch("quickbooks_connector.core.entity_map.set_status"), mock.patch("quickbooks_connector.core.entity_map.record"), \
			mock.patch("quickbooks_connector.core.sync_log.log_action"), mock.patch.object(frappe.db, "set_value"):
			qb_payment_hooks.on_payment_entry_cancel(doc)
		self.assertEqual(posts, ["void", None])
		shown = [str(m) for m in frappe.local.message_log]
		self.assertFalse(any("6000" in m for m in shown), shown)
		self.assertTrue(any("434" in m and "set to 0" in m for m in shown), shown)
		frappe.local.message_log = []


class TestOpenIssuesForFailedSyncs(unittest.TestCase):
	def test_opens_once_per_failed_document(self):
		from quickbooks_connector.patches import open_issues_for_failed_syncs as patch

		failed = {"Purchase Invoice": [frappe._dict(name="PINV-30-1", docstatus=1, is_return=0, quickbooks_sync_error="Network error"),
			frappe._dict(name="PINV-31", docstatus=1, is_return=0, quickbooks_sync_error="x")]}
		with mock.patch.object(frappe.db, "has_column", return_value=True), \
			mock.patch.object(frappe, "get_all", side_effect=lambda dt, **kw: failed.get(dt, [])), \
			mock.patch.object(frappe.db, "exists", side_effect=lambda dt, f: f["reference_name"] == "PINV-31"), \
			mock.patch("quickbooks_connector.core.issues.record_failure", return_value="ISSUE-1") as record, \
			mock.patch.object(frappe.db, "commit"), mock.patch("builtins.print"):
			opened = patch.execute()
		self.assertEqual(opened, ["Purchase Invoice PINV-30-1"])
		self.assertEqual(record.call_args.args[:2], ("Push", "Network error"))
		self.assertEqual(record.call_args.kwargs["entity"], "Bill")
		self.assertEqual(record.call_args.kwargs["reference_name"], "PINV-30-1")


class TestCopiedLinks(unittest.TestCase):
	def _doc(self, doctype="Purchase Invoice", is_return=0):
		return frappe._dict(doctype=doctype, name="PINV-16-1", amended_from="PINV-16", quickbooks_id="180", is_return=is_return)

	def test_detected_only_when_original_record_was_deleted(self):
		from quickbooks_connector.core import issues as qb_issues

		with mock.patch.object(frappe.db, "get_value", return_value=frappe._dict(quickbooks_id="180", quickbooks_sync_status="Deleted")):
			self.assertTrue(qb_issues.copied_link(self._doc()))
			self.assertTrue(qb_issues.copied_link(self._doc("Sales Invoice", is_return=1)))
			self.assertFalse(qb_issues.copied_link(self._doc("Sales Invoice")))  # voided invoice: updated in place
		with mock.patch.object(frappe.db, "get_value", return_value=frappe._dict(quickbooks_id="180", quickbooks_sync_status="Synced")):
			self.assertFalse(qb_issues.copied_link(self._doc()))

	def test_retry_pushes_it_as_an_amendment(self):
		from quickbooks_connector.core import issues as qb_issues
		from quickbooks_connector.purchases import invoice_hooks as qb_purchase_hooks

		doc = mock.MagicMock(doctype="Purchase Invoice", docstatus=1)
		doc.get.side_effect = lambda k: {"amended_from": "PINV-16", "quickbooks_id": "180"}.get(k)
		issue = SimpleNamespace(reference_doctype="Purchase Invoice", reference_name="PINV-16-1")
		with mock.patch.object(frappe, "get_doc", return_value=doc), mock.patch.object(qb_issues, "copied_link", return_value=True), \
			mock.patch.object(qb_purchase_hooks, "sync_amended_purchase_invoice") as amended, \
			mock.patch("quickbooks_connector.purchases.bill_push.push_purchase_invoice_to_quickbooks") as plain:
			qb_issues._retry_push(issue)
		amended.assert_called_once_with(doc)
		plain.assert_not_called()


class TestImportFixes(unittest.TestCase):
	def test_payment_link_is_per_company(self):
		from quickbooks_connector.payments import pull as qb_payments

		with mock.patch.object(frappe.db, "get_value", return_value=None) as get_value, \
			mock.patch("quickbooks_connector.core.entity_map.get", return_value=None):
			qb_payments.linked_payment(qb_payments.PAY_SPECS["Payment"], "32", "US Test Co")
		self.assertEqual(get_value.call_args.args[1]["company"], "US Test Co")

	def test_payment_link_falls_back_to_entity_map(self):
		from quickbooks_connector.core import entity_map as qb_entity_map
		from quickbooks_connector.payments import pull as qb_payments

		def get_value(doctype, filters, fields=None, **kw):
			if isinstance(filters, dict):
				return None  # id field was cleared
			return frappe._dict(docstatus=1, company="US Test Co") if filters == "PE-33" else None

		row = frappe._dict(reference_doctype="Payment Entry", reference_name="PE-33", status="Linked")
		with mock.patch.object(frappe.db, "get_value", side_effect=get_value), mock.patch.object(qb_entity_map, "get", return_value=row):
			self.assertEqual(qb_payments.linked_payment(qb_payments.PAY_SPECS["Payment"], "367", "US Test Co"), "PE-33")
			self.assertIsNone(qb_payments.linked_payment(qb_payments.PAY_SPECS["Payment"], "367", "DTDC (Demo)"))

	def test_fractional_quantity_moves_non_stock_item_to_fraction_uom(self):
		from quickbooks_connector.pull import documents as pull_docs

		item = mock.MagicMock(uoms=[SimpleNamespace(uom="Nos")], stock_uom="Nos")
		item.get.side_effect = lambda k: item.uoms if k == "uoms" else None
		values = {("Item", "Design", "stock_uom"): "Nos", ("UOM", "Nos", "must_be_whole_number"): 1}
		with mock.patch.object(frappe.db, "get_value", side_effect=lambda dt, n, f: values[(dt, n, f)]), \
			mock.patch.object(frappe.db, "exists", side_effect=lambda dt, f=None: dt == "UOM"), \
			mock.patch.object(frappe, "get_all", return_value=["PRICE-1"]) as get_all, \
			mock.patch.object(frappe.db, "set_value") as set_value, \
			mock.patch.object(frappe, "get_doc", return_value=item):
			pull_docs.allow_fractions("Design")
		self.assertEqual(item.stock_uom, pull_docs.FRACTION_UOM)
		self.assertEqual(item.uoms[0].uom, pull_docs.FRACTION_UOM)
		# its Item Prices move to the new unit first (ERPNext refuses otherwise)
		self.assertEqual(get_all.call_args.kwargs["filters"], {"item_code": "Design", "uom": "Nos"})
		set_value.assert_called_once_with("Item Price", "PRICE-1", "uom", pull_docs.FRACTION_UOM)
		item.save.assert_called_once()

	def test_fractional_quantity_on_stock_item_with_transactions_stops(self):
		from quickbooks_connector.pull import documents as pull_docs

		values = {("Item", "Pump", "stock_uom"): "Nos", ("UOM", "Nos", "must_be_whole_number"): 1}
		with mock.patch.object(frappe.db, "get_value", side_effect=lambda dt, n, f: values[(dt, n, f)]), \
			mock.patch.object(frappe.db, "exists", return_value=True):
			with self.assertRaises(frappe.ValidationError):
				pull_docs.allow_fractions("Pump")


class TestPushedCreditApplied(unittest.TestCase):
	"""A credit / debit note ERPNext applied to its original is applied in QuickBooks too."""

	def _run(self, doc, original, credit):
		from quickbooks_connector.payments import credits as qb_credits

		api_ = mock.MagicMock()
		posted = []

		def request(endpoint, method="GET", data=None, params=None, **kw):
			if method == "POST":
				posted.append((endpoint, data))
				return {"Payment": {"Id": "900"}} if endpoint == "payment" else {"BillPayment": {"Id": "901"}}
			if endpoint.startswith(("invoice/", "bill/")):
				return {endpoint.split("/")[0].title(): original}
			if endpoint.startswith(("creditmemo/", "vendorcredit/")):
				return {"CreditMemo" if endpoint.startswith("credit") else "VendorCredit": credit}
			return {"QueryResponse": {"Account": [{"Id": "35"}]}}

		api_.make_request.side_effect = request
		with mock.patch.object(frappe.db, "get_value", return_value="417"), \
			mock.patch("quickbooks_connector.core.entity_map.realm_id", return_value="123"):
			result = qb_credits.apply_pushed_credit(api_, doc, "418")
		return result, posted

	def _doc(self, doctype="Sales Invoice", self_outstanding=0):
		doc = frappe._dict(doctype=doctype, name="RET-1", is_return=1, return_against="INV-1",
			update_outstanding_for_self=self_outstanding)
		doc.add_comment = mock.MagicMock()
		return doc

	def test_credit_memo_applied_to_original_invoice(self):
		result, posted = self._run(self._doc(), {"Balance": 100, "CustomerRef": {"value": "7"}}, {"RemainingCredit": 106})
		self.assertEqual(result, "900")
		endpoint, payload = posted[0]
		self.assertEqual(endpoint, "payment")
		self.assertEqual(payload["TotalAmt"], 0)
		self.assertEqual([l["Amount"] for l in payload["Line"]], [100, 100])  # capped at the invoice balance
		self.assertEqual([l["LinkedTxn"][0]["TxnType"] for l in payload["Line"]], ["Invoice", "CreditMemo"])

	def test_vendor_credit_applied_to_original_bill(self):
		result, posted = self._run(self._doc("Purchase Invoice"), {"Balance": 50, "VendorRef": {"value": "8"}}, {"Balance": 20})
		endpoint, payload = posted[0]
		self.assertEqual((endpoint, payload["PayType"], payload["CheckPayment"]["BankAccountRef"]["value"]), ("billpayment", "Check", "35"))
		self.assertEqual([l["Amount"] for l in payload["Line"]], [20, 20])

	def test_left_unapplied_when_erpnext_keeps_it_on_the_note(self):
		result, posted = self._run(self._doc(self_outstanding=1), {"Balance": 100}, {"RemainingCredit": 100})
		self.assertIsNone(result)
		self.assertEqual(posted, [])


class TestInactiveBlockedByBalance(unittest.TestCase):
	def test_other_changes_saved_and_reason_returned(self):
		from quickbooks_connector.masters import push as qb_master_push

		api_ = mock.MagicMock()
		calls = []

		def request(endpoint, method="GET", data=None, params=None, **kw):
			calls.append(dict(data))
			if data.get("Active") is False:
				raise frappe.ValidationError("QuickBooks error 6220: Delete List Has Balance Error")
			return {"Vendor": {"Id": "311", "Active": True}}

		api_.make_request.side_effect = request
		saved, reason = qb_master_push.post_master(api_, "Vendor", {"Id": "311", "DisplayName": "Greenleaf Ltd", "Active": False},
			SimpleNamespace(name="Greenleaf"))
		self.assertEqual([c["Active"] for c in calls], [False, True])
		self.assertEqual(calls[1]["DisplayName"], "Greenleaf Ltd")
		self.assertIn("open balance", reason)
		self.assertIn("bills", reason)

	def test_other_errors_still_raise(self):
		from quickbooks_connector.masters import push as qb_master_push

		api_ = mock.MagicMock()
		api_.make_request.side_effect = frappe.ValidationError("QuickBooks error 6240: Duplicate Name Exists Error")
		with self.assertRaises(frappe.ValidationError):
			qb_master_push.post_master(api_, "Vendor", {"Id": "311", "Active": False}, SimpleNamespace(name="X"))

	def test_retry_repushes_a_master(self):
		from quickbooks_connector.core import issues as qb_issues
		from quickbooks_connector.masters import push as qb_master_push

		doc = mock.MagicMock(doctype="Supplier", docstatus=0)
		doc.get.side_effect = lambda k: "311" if k == "quickbooks_id" else None
		with mock.patch.object(frappe, "get_doc", return_value=doc), mock.patch.object(qb_master_push, "repush") as repush:
			qb_issues._retry_push(SimpleNamespace(reference_doctype="Supplier", reference_name="Greenleaf"))
		repush.assert_called_once_with(doc)


def tearDownModule():
	from quickbooks_connector.tests.utils import reset_controllers

	reset_controllers()
