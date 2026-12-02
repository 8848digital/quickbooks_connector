"""Sandbox-complete phases: token lock, requestid, paid-document edits and
voids, purchase expenses, multi-currency, hardening. QuickBooks is mocked."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe
import requests
from frappe.utils import add_to_date, now_datetime

from quickbooks_connector import api


def _ok(body):
	r = requests.Response()
	r.status_code = 200
	r._content = frappe.as_json(body).encode()
	return r


def _client():
	from quickbooks_connector.tests.utils import make_settings

	c = api.QuickBooksAPI.__new__(api.QuickBooksAPI)
	c.settings = make_settings(environment="Sandbox", api_endpoint_sandbox=None)
	c.max_retries, c.timeout = 3, 1
	return c


class TestRequestId(unittest.TestCase):
	def test_write_has_requestid_reused_on_retry(self):
		with mock.patch.object(api, "get_valid_access_token", return_value="t"), \
			mock.patch.object(api.requests, "request", side_effect=[requests.exceptions.ReadTimeout("slow"), _ok({"Invoice": {"Id": "1"}})]) as req, \
			mock.patch("time.sleep"):
			_client().make_request("invoice", method="POST", data={}, params={"minorversion": 75})
		ids = [c.kwargs["params"]["requestid"] for c in req.call_args_list]
		self.assertEqual(len(ids), 2)
		self.assertEqual(ids[0], ids[1])
		self.assertEqual(len(ids[0]), 32)

	def test_reads_have_no_requestid(self):
		with mock.patch.object(api, "get_valid_access_token", return_value="t"), \
			mock.patch.object(api.requests, "request", return_value=_ok({"Invoice": {}})) as req:
			_client().make_request("invoice/1", params={"minorversion": 75})
		self.assertNotIn("requestid", req.call_args.kwargs["params"])

	def test_each_write_gets_its_own_id(self):
		with mock.patch.object(api, "get_valid_access_token", return_value="t"), \
			mock.patch.object(api.requests, "request", return_value=_ok({"Invoice": {}})) as req:
			c = _client()
			c.make_request("invoice", method="POST", data={})
			c.make_request("invoice", method="POST", data={})
		a, b = [x.kwargs["params"]["requestid"] for x in req.call_args_list]
		self.assertNotEqual(a, b)

	def test_direct_post_helper(self):
		with mock.patch.object(api.requests, "post") as post:
			api.qbo_post("https://x/invoice?minorversion=75", json={})
		self.assertIn("requestid", post.call_args.kwargs["params"])


class TestTokenRefreshLock(unittest.TestCase):
	def _settings(self):
		return SimpleNamespace(name="QS", client_id="c", token_endpoint="https://oauth/x", access_token="***",
			get_password=lambda f: "secret")

	def test_skips_when_another_process_already_refreshed(self):
		fresh = frappe._dict(expiry=add_to_date(now_datetime(), minutes=50), access_token="new", refresh_token="r")
		with mock.patch.object(api, "get_settings", return_value=self._settings()), \
			mock.patch.object(api, "_latest_tokens", return_value=fresh), \
			mock.patch.object(api, "_cache_token") as cache, mock.patch.object(api.requests, "post") as post:
			result = api.refresh_tokens(force=False)
		post.assert_not_called()
		self.assertFalse(result["refreshed"])
		cache.assert_called_once()

	def test_refreshes_when_expired_and_stores_directly(self):
		old = frappe._dict(expiry=add_to_date(now_datetime(), minutes=-1), access_token="old", refresh_token="r1")
		with mock.patch.object(api, "get_settings", return_value=self._settings()), \
			mock.patch.object(api, "_latest_tokens", return_value=old), \
			mock.patch.object(api.requests, "post", return_value=_ok({"access_token": "a2", "refresh_token": "r2", "expires_in": 3600})) as post, \
			mock.patch.object(api, "_store_tokens") as store, mock.patch.object(api, "log_action"):
			result = api.refresh_tokens(force=False)
		self.assertTrue(result["refreshed"])
		self.assertEqual(post.call_args.kwargs["data"]["refresh_token"], "r1")
		store.assert_called_once()

	def test_lock_not_acquired(self):
		lock = mock.MagicMock()
		lock.acquire.return_value = False
		with mock.patch.object(frappe, "cache") as cache:
			cache.return_value.lock.return_value = lock
			result = api.refresh_tokens()
		self.assertFalse(result["success"])

	def test_cached_token_used_first(self):
		with mock.patch.object(api, "_cached_token", return_value="cached"), mock.patch.object(api, "get_settings") as gs:
			self.assertEqual(api.get_valid_access_token(), "cached")
		gs.assert_not_called()


class TestPaymentAllocations(unittest.TestCase):
	def _alloc(self, lines, total, names):
		from quickbooks_connector import qb_payments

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
		from quickbooks_connector import qb_payments

		self.assertTrue(qb_payments.is_voided_payment({"TotalAmt": 0, "PrivateNote": "Voided"}))
		self.assertFalse(qb_payments.is_voided_payment({"TotalAmt": 0}))


class TestPaidDocumentEditAndVoid(unittest.TestCase):
	"""Real ERPNext documents (rolled back afterwards): a paid Sales Invoice
	edited and voided in QuickBooks. Every QuickBooks path raises, so the
	test also proves nothing is sent to QuickBooks."""

	@classmethod
	def setUpClass(cls):
		cls.company = "US Test Co"
		cls.customer = frappe.db.get_value("Customer", {"quickbooks_id": ["is", "set"], "disabled": 0,
			"customer_name": ["like", "Bay Garden Supply%"]}, ["name", "quickbooks_id"], as_dict=True)
		cls.item = frappe.db.get_value("Item", {"quickbooks_id": ["is", "set"], "is_stock_item": 0, "disabled": 0,
			"is_sales_item": 1, "item_code": ["like", "Drip Irrigation Kit%"]}, ["name", "quickbooks_id"], as_dict=True)
		if not (frappe.db.exists("Company", cls.company) and cls.customer and cls.item):
			raise unittest.SkipTest("needs the US sandbox demo data")

	def setUp(self):
		frappe.db.rollback()
		self.blocked = []
		boom = lambda *a, **k: self.blocked.append((a, k)) or (_ for _ in ()).throw(AssertionError("QuickBooks called"))
		self.patches = [mock.patch.object(api.QuickBooksAPI, "make_request", side_effect=boom),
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

		settings = SimpleNamespace(company=self.company, get=lambda k, d=None: None)
		return qb_pull, qb_pull.PullContext(mock.MagicMock(), settings)

	def test_edit_moves_payment_and_calls_nothing(self):
		si, pe = self._paid_invoice()
		qb_pull, ctx = self._ctx()
		with mock.patch("quickbooks_connector.api.log_action"):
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
		with mock.patch("quickbooks_connector.api.log_action"):
			ctx.cancel_linked(qb_pull.SPECS["Invoice"], si.name, {"Id": "TEST-9001"}, "Voided")
		self.assertEqual(frappe.db.get_value("Sales Invoice", si.name, "docstatus"), 2)
		advance = frappe.db.get_value("Payment Entry", {"amended_from": pe.name}, ["name", "docstatus", "unallocated_amount"], as_dict=True)
		self.assertEqual((advance.docstatus, advance.unallocated_amount), (1, 60))
		self.assertEqual(frappe.get_all("Payment Entry Reference", filters={"parent": advance.name}), [])
		self.assertEqual(self.blocked, [])
