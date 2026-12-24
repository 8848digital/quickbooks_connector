"""Tests for the QuickBooks → ERPNext invoice pull (demo scope). QBO is mocked."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.pull import context as pull_context
from quickbooks_connector.pull import edits as pull_edits
from quickbooks_connector.pull import fetch as pull_fetch
from quickbooks_connector.pull import run as pull_run
from quickbooks_connector.pull import specs as pull_specs
from quickbooks_connector.core.doc_hooks import pull_in_progress


class TestPullGuard(unittest.TestCase):
	def tearDown(self):
		frappe.flags.in_quickbooks_pull = False

	def test_flags(self):
		doc = frappe._dict(flags=frappe._dict())
		self.assertFalse(pull_in_progress(doc))
		doc.flags.from_quickbooks = True
		self.assertTrue(pull_in_progress(doc))
		frappe.flags.in_quickbooks_pull = True
		self.assertTrue(pull_in_progress(frappe._dict(flags=frappe._dict())))

	def test_push_hooks_make_no_quickbooks_call_during_pull(self):
		from quickbooks_connector.sales import invoice_hooks as qb_invoice_hooks
		from quickbooks_connector.purchases import invoice_hooks as qb_purchase_hooks
		from quickbooks_connector.payments import hooks as qb_payment_hooks
		from quickbooks_connector.masters import sync_push as qb_master_sync

		frappe.flags.in_quickbooks_pull = True
		doc = frappe._dict(flags=frappe._dict(), name="X", doctype="Sales Invoice", quickbooks_id="1",
			amended_from="Y", quickbooks_payment_id="9")
		with mock.patch("quickbooks_connector.core.client.QuickBooksAPI") as client, \
			mock.patch("quickbooks_connector.core.client.requests") as req, \
			mock.patch("quickbooks_connector.core.settings.get_settings") as settings:
			for hook in (qb_invoice_hooks.on_sales_invoice_submit, qb_invoice_hooks.on_sales_invoice_cancel,
				qb_purchase_hooks.on_purchase_invoice_submit, qb_purchase_hooks.on_purchase_invoice_cancel,
				qb_payment_hooks.on_payment_entry_cancel, qb_master_sync.on_master_update, qb_master_sync.on_linked_change):
				hook(doc)
		client.assert_not_called()
		self.assertFalse(req.mock_calls)
		settings.assert_not_called()


class TestHelpers(unittest.TestCase):
	def test_voided(self):
		self.assertTrue(pull_fetch.is_voided({"TotalAmt": 0, "PrivateNote": "Voided"}))
		self.assertFalse(pull_fetch.is_voided({"TotalAmt": 0, "PrivateNote": ""}))
		self.assertFalse(pull_fetch.is_voided({"TotalAmt": 10, "PrivateNote": "Voided"}))

	def test_qbo_datetime_has_offset(self):
		value = pull_fetch.qbo_datetime("2026-12-01 10:00:00")
		self.assertRegex(value, r"^2026-12-01T10:00:00[+-]\d\d:\d\d$")

	def test_query_pages(self):
		api = mock.MagicMock()
		page = lambda n: {"QueryResponse": {"Invoice": [{"Id": str(i)} for i in range(n)]}}
		api.make_request.side_effect = [page(pull_specs.PAGE_SIZE), page(3)]
		rows = list(pull_fetch.query_changed_invoices(api, "2026-12-01 10:00:00"))
		self.assertEqual(len(rows), pull_specs.PAGE_SIZE + 3)
		second = api.make_request.call_args_list[1].kwargs["params"]["query"]
		self.assertIn(f"STARTPOSITION {pull_specs.PAGE_SIZE + 1}", second)
		self.assertIn("MetaData.LastUpdatedTime >", second)

	def test_failure_rolls_back_one_invoice_and_continues(self):
		ctx = pull_context.PullContext(mock.MagicMock(), SimpleNamespace(company="C"))
		calls = []

		def apply(inv):
			calls.append(inv["Id"])
			if inv["Id"] == "2":
				frappe.throw("Closed accounting period")

		with mock.patch.object(ctx, "apply", side_effect=lambda entity, inv: apply(inv)), \
			mock.patch.object(frappe, "db", mock.MagicMock()), mock.patch("quickbooks_connector.core.sync_log.log_action") as log, \
			mock.patch("quickbooks_connector.core.issues.ignored_issue", return_value=None):
			for i in ("1", "2", "3"):
				ctx.process("Invoice", {"Id": i, "DocNumber": f"D{i}"})
			rollback = frappe.db.rollback.call_args_list
		self.assertEqual(calls, ["1", "2", "3"])
		self.assertEqual(len(rollback), 1)
		self.assertEqual(rollback[0].kwargs, {"save_point": "qb_pull_record"})
		self.assertEqual(ctx.summary()["failed"], 1)
		self.assertIn("Closed accounting period", ctx.failed[0]["reason"])
		self.assertEqual(log.call_args.kwargs["status"], "Failed")


class TestReusedNumber(unittest.TestCase):
	"""A QuickBooks document whose DocNumber is an ERPNext document's name:
	skipped as our own, unless that ERPNext document is clearly another one."""

	def check(self, erp_qbo_id, erp_party_qbo_id, record):
		spec = pull_specs.SPECS["Invoice"]
		values = frappe._dict(quickbooks_id=erp_qbo_id, customer="Kookies")
		with mock.patch.object(frappe.db, "get_value", side_effect=lambda dt, name, fields, as_dict=False:
				values if dt == "Sales Invoice" else erp_party_qbo_id):
			return pull_fetch.number_reused(spec, "ACC-SINV-2026-00019", record)

	def test_other_record_and_other_party_is_imported(self):
		self.assertTrue(self.check("60", "7", {"Id": "178", "CustomerRef": {"value": "120"}}))

	def test_own_push_without_link_yet_is_skipped(self):
		self.assertFalse(self.check(None, "7", {"Id": "178", "CustomerRef": {"value": "7"}}))

	def test_same_party_is_skipped(self):
		self.assertFalse(self.check("60", "7", {"Id": "178", "CustomerRef": {"value": "7"}}))

	def test_same_record_is_skipped(self):
		self.assertFalse(self.check("178", "7", {"Id": "178", "CustomerRef": {"value": "120"}}))


class TestScheduledPull(unittest.TestCase):
	def _run(self, enabled, invoice_error=None):
		settings = SimpleNamespace(is_connected=1, get=lambda k: enabled if k == "enable_auto_pull" else None)
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=settings), \
			mock.patch("quickbooks_connector.pull.run.run_pull", side_effect=invoice_error) as pull, \
			mock.patch("quickbooks_connector.payments.first_import.sync_payments") as payments, \
			mock.patch("quickbooks_connector.payments.first_import.sync_bill_payments") as bill_payments, \
			mock.patch("quickbooks_connector.core.sync_log.log_action") as log, mock.patch.object(frappe, "db", mock.MagicMock()):
			pull_run.scheduled_pull()
		self.bill_payments = bill_payments
		return pull, payments, log

	def test_off_does_nothing(self):
		pull, payments, _ = self._run(0)
		pull.assert_not_called()
		payments.assert_not_called()

	def test_on_runs_the_pull_which_includes_payments(self):
		pull, payments, _ = self._run(1)
		pull.assert_called_once()
		payments.assert_not_called()  # payments are part of run_pull now
		self.bill_payments.assert_not_called()

	def test_failure_is_logged(self):
		pull, payments, log = self._run(1, invoice_error=Exception("QuickBooks down"))
		self.assertIn("transactions and payments failed", log.call_args[0][0])

	def test_registered_every_5_minutes(self):
		from quickbooks_connector import hooks

		self.assertIn("quickbooks_connector.qb_pull.scheduled_pull", hooks.scheduler_events["cron"]["*/5 * * * *"])


class TestVoidAndDelete(unittest.TestCase):
	def _ctx(self):
		ctx = pull_context.PullContext(mock.MagicMock(), SimpleNamespace(company="C"))
		ctx.cancel_linked = mock.MagicMock()
		ctx.run_in_savepoint = lambda entity, inv, fn, **kw: fn()
		return ctx

	def test_cdc_deleted_and_voided_cancel_linked_submitted(self):
		ctx = self._ctx()
		ctx.api.make_request.return_value = {"CDCResponse": [{"QueryResponse": [{"Invoice": [
			{"Id": "1", "status": "Deleted"},
			{"Id": "2", "TotalAmt": 0, "PrivateNote": "Voided"},
			{"Id": "3", "TotalAmt": 50},
			{"Id": "4", "status": "Deleted"},
		]}]}]}
		linked = {"1": frappe._dict(name="SI-1", docstatus=1), "2": frappe._dict(name="SI-2", docstatus=1),
			"3": frappe._dict(name="SI-3", docstatus=1), "4": frappe._dict(name="SI-4", docstatus=2)}
		with mock.patch("quickbooks_connector.pull.documents.linked_doc", side_effect=lambda spec, i: linked.get(i)), \
			mock.patch("quickbooks_connector.pull.deleted.handle", return_value=False):  # made in QuickBooks
			pull_run.pull_deleted_and_voided(ctx, "2026-12-01 10:00:00")
		calls = [(c.args[1], c.args[3]) for c in ctx.cancel_linked.call_args_list]
		self.assertEqual(calls, [("SI-1", "Deleted"), ("SI-2", "Voided")])
		params = ctx.api.make_request.call_args.kwargs["params"]
		self.assertEqual(params["entities"], "Invoice,CreditMemo,Bill,VendorCredit,Purchase,SalesReceipt,RefundReceipt,JournalEntry,Payment,BillPayment,Deposit,Transfer,CreditCardPayment")

	def test_query_void_on_linked_cancels(self):
		ctx = self._ctx()
		ctx.on_linked(pull_specs.SPECS["Invoice"], {"Id": "2", "TotalAmt": 0, "PrivateNote": "Voided"}, frappe._dict(name="SI-2", docstatus=1))
		ctx.cancel_linked.assert_called_once()

	def test_already_cancelled_is_left_alone(self):
		ctx = self._ctx()
		with mock.patch.object(frappe, "db", mock.MagicMock()):
			ctx.on_linked(pull_specs.SPECS["Invoice"], {"Id": "2", "TotalAmt": 0, "PrivateNote": "Voided"}, frappe._dict(name="SI-2", docstatus=2))
		ctx.cancel_linked.assert_not_called()
		self.assertEqual(ctx.skipped[0]["reason"], "already in ERPNext")


class TestEditDetection(unittest.TestCase):
	def _si(self, qty=2, amount=240, tax=19.8, total=259.8):
		return SimpleNamespace(items=[SimpleNamespace(item_code="KIT", qty=qty, amount=amount)], total_taxes_and_charges=tax,
			grand_total=total, currency="USD", posting_date="2026-12-01", customer="Bay", name="SI-1",
			outstanding_amount=total)

	def _qbo(self, qty=2, amount=240, tax=19.8, total=259.8, **extra):
		inv = {"Line": [{"DetailType": "SalesItemLineDetail", "Amount": amount,
			"SalesItemLineDetail": {"ItemRef": {"value": "42"}, "Qty": qty}},
			{"DetailType": "SubTotalLineDetail", "Amount": amount}],
			"TxnTaxDetail": {"TotalTax": tax}, "TotalAmt": total, "CurrencyRef": {"value": "USD"},
			"TxnDate": "2026-12-01", "CustomerRef": {"value": "66"}, "SyncToken": "5"}
		inv.update(extra)
		return inv

	def _changes(self, si, qbo):
		ids = {("Item", "KIT"): "42", ("Customer", "Bay"): "66"}
		with mock.patch.object(frappe, "db", mock.MagicMock()):
			frappe.db.get_value.side_effect = lambda dt, name, field: ids[(dt, name)]
			return pull_edits.financial_changes(si, qbo)

	def test_memo_only_is_not_financial(self):
		self.assertEqual(self._changes(self._si(), self._qbo(CustomerMemo={"value": "x"}, PrivateNote="y")), [])

	def test_qty_change(self):
		self.assertEqual(self._changes(self._si(), self._qbo(qty=3, amount=360, tax=29.7, total=389.7)), ["lines", "tax", "total"])

	def test_date_and_customer(self):
		qbo = self._qbo(TxnDate="2026-12-02", CustomerRef={"value": "99"})
		self.assertEqual(self._changes(self._si(), qbo), ["date", "customer"])

	def _route(self, stored_token, changes, paid=False, only_payment_entries=False, awaiting=False):
		ctx = pull_context.PullContext(mock.MagicMock(), SimpleNamespace(company="C"))
		si = mock.MagicMock(name="si")
		si.name = "SI-1"
		ctx.amend_from_qbo = mock.MagicMock()
		ctx.amend_with_payments = mock.MagicMock()
		ctx._only_paid_by_payment_entries = mock.MagicMock(return_value=only_payment_entries)
		ctx.partial = mock.MagicMock()
		with mock.patch.object(frappe, "db", mock.MagicMock()), mock.patch.object(frappe, "get_doc", return_value=si), \
			mock.patch("quickbooks_connector.pull.edits.financial_changes", return_value=changes), \
			mock.patch("quickbooks_connector.pull.documents.has_payments", return_value=paid):
			frappe.db.get_value.return_value = stored_token
			frappe.db.exists.return_value = awaiting  # "needs manual amend" comment
			ctx.on_linked(pull_specs.SPECS["Invoice"], self._qbo(), frappe._dict(name="SI-1", docstatus=1))
		return ctx, si

	def test_same_token_skipped(self):
		ctx, si = self._route("5", ["lines"])
		self.assertEqual(ctx.skipped[0]["reason"], "already in ERPNext")
		ctx.amend_from_qbo.assert_not_called()

	def test_non_financial_updates_token_only(self):
		ctx, si = self._route("4", [])
		ctx.amend_from_qbo.assert_not_called()
		self.assertEqual(si.db_set.call_args[0][0]["quickbooks_sync_token"], "5")

	def test_financial_without_payments_amends(self):
		ctx, si = self._route("4", ["lines"])
		ctx.amend_from_qbo.assert_called_once()

	def test_financial_with_other_allocations_comments(self):
		ctx, si = self._route("4", ["lines"], paid=True)
		ctx.amend_from_qbo.assert_not_called()
		ctx.amend_with_payments.assert_not_called()
		self.assertIn("needs manual amend", si.add_comment.call_args[0][1])

	def test_same_token_but_awaiting_manual_amend_is_handled_now(self):
		# SINV-00040: an older version stored the edit's token and only asked
		# for a manual amend; a re-pull must amend it (payments moved)
		ctx, si = self._route("5", ["lines", "tax", "total"], paid=True, only_payment_entries=True, awaiting=True)
		ctx.amend_with_payments.assert_called_once()
		self.assertEqual(ctx.skipped, [])

	def test_manual_amend_comment_not_repeated(self):
		ctx, si = self._route("4", ["lines"], paid=True, awaiting=True)
		si.add_comment.assert_not_called()
		ctx.partial.assert_called_once()

	def test_financial_with_payment_entries_amends_with_payments(self):
		ctx, si = self._route("4", ["lines"], paid=True, only_payment_entries=True)
		ctx.amend_with_payments.assert_called_once()
		ctx.amend_from_qbo.assert_not_called()


class TestPurchaseAndReliability(unittest.TestCase):
	def test_cursor_stays_before_failed_record(self):
		ctx = pull_context.PullContext(mock.MagicMock(), SimpleNamespace(company="C"))
		started = frappe.utils.get_datetime("2026-12-01 18:00:00")
		self.assertEqual(ctx.next_cursor(started), started)
		failed_at = "2026-12-01T03:30:00-08:00"  # 17:00 IST
		ctx.note("failed", "Bill", {"Id": "9", "MetaData": {"LastUpdatedTime": failed_at}}, "timeout")
		cursor = ctx.next_cursor(started)
		self.assertLess(cursor, pull_fetch.from_qbo_datetime(failed_at))
		self.assertLess(cursor, started)

	def test_missing_token_records_baseline_without_comparing(self):
		ctx = pull_context.PullContext(mock.MagicMock(), SimpleNamespace(company="C"))
		ctx.on_edit = mock.MagicMock()
		with mock.patch.object(frappe, "db", mock.MagicMock()):
			frappe.db.get_value.return_value = None  # no stored SyncToken (pushed before tokens existed)
			ctx.on_linked(pull_specs.SPECS["Bill"], {"Id": "180", "SyncToken": "3"}, frappe._dict(name="PINV-1", docstatus=1))
			stored = frappe.db.set_value.call_args[0]
		ctx.on_edit.assert_not_called()
		self.assertEqual(stored, ("Purchase Invoice", "PINV-1", "quickbooks_sync_token", "3"))

	def test_us_bill_tax_line_pushed_from_erpnext_is_not_an_edit(self):
		# #22: the push sends the ERPNext tax of a US bill as one "Sales tax" expense line; a payment
		# applied to the bill later changes its SyncToken and must not look like an edit of lines and tax
		doc = SimpleNamespace(items=[SimpleNamespace(item_code="D2-ITEM", qty=1, amount=100)], total_taxes_and_charges=6.25,
			grand_total=106.25, currency="USD", posting_date="2026-12-17", supplier="V")
		record = {"Line": [
			{"DetailType": "ItemBasedExpenseLineDetail", "Amount": 100, "ItemBasedExpenseLineDetail": {"ItemRef": {"value": "73"}, "Qty": 1}},
			{"DetailType": "AccountBasedExpenseLineDetail", "Amount": 6.25, "Description": "Sales tax",
				"AccountBasedExpenseLineDetail": {"AccountRef": {"value": "80"}}}],
			"TotalAmt": 106.25, "TxnDate": "2026-12-17", "VendorRef": {"value": "77"}, "CurrencyRef": {"value": "USD"}}
		ids = {("Item", "D2-ITEM"): "73", ("Supplier", "V"): "77"}
		with mock.patch.object(frappe, "db", mock.MagicMock()):
			frappe.db.get_value.side_effect = lambda dt, name, field: ids[(dt, name)]
			self.assertEqual(pull_edits.financial_changes(doc, record, pull_specs.SPECS["Bill"]), [])
			record["Line"][1]["Amount"], record["TotalAmt"] = 7, 107  # the tax really changed in QuickBooks
			self.assertEqual(pull_edits.financial_changes(doc, record, pull_specs.SPECS["Bill"]), ["tax", "total"])

	def test_us_bill_tax_lines_per_tax_row_are_the_tax(self):
		# #87: one "Sales tax" line per tax row, each on the tax row's account
		doc = SimpleNamespace(items=[SimpleNamespace(item_code="D2-ITEM", qty=1, amount=100)], total_taxes_and_charges=10,
			grand_total=110, currency="USD", posting_date="2026-12-17", supplier="V")
		record = {"Line": [
			{"DetailType": "ItemBasedExpenseLineDetail", "Amount": 100, "ItemBasedExpenseLineDetail": {"ItemRef": {"value": "73"}, "Qty": 1}},
			{"DetailType": "AccountBasedExpenseLineDetail", "Amount": 6, "Description": "Sales tax",
				"AccountBasedExpenseLineDetail": {"AccountRef": {"value": "120"}}},
			{"DetailType": "AccountBasedExpenseLineDetail", "Amount": 4, "Description": "Sales tax",
				"AccountBasedExpenseLineDetail": {"AccountRef": {"value": "121"}}}],
			"TotalAmt": 110, "TxnDate": "2026-12-17", "VendorRef": {"value": "77"}, "CurrencyRef": {"value": "USD"}}
		ids = {("Item", "D2-ITEM"): "73", ("Supplier", "V"): "77"}
		with mock.patch.object(frappe, "db", mock.MagicMock()):
			frappe.db.get_value.side_effect = lambda dt, name, field: ids[(dt, name)]
			self.assertEqual(pull_edits.financial_changes(doc, record, pull_specs.SPECS["Bill"]), [])
			record["Line"][2]["Amount"], record["TotalAmt"] = 5, 111
			self.assertEqual(pull_edits.financial_changes(doc, record, pull_specs.SPECS["Bill"]), ["tax", "total"])

	def test_tax_line_on_an_untaxed_bill_is_a_line(self):
		doc = SimpleNamespace(items=[SimpleNamespace(item_code="D2-ITEM", qty=1, amount=100)], total_taxes_and_charges=0,
			grand_total=100, currency="USD", posting_date="2026-12-17", supplier="V")
		record = {"Line": [
			{"DetailType": "ItemBasedExpenseLineDetail", "Amount": 100, "ItemBasedExpenseLineDetail": {"ItemRef": {"value": "73"}, "Qty": 1}},
			{"DetailType": "AccountBasedExpenseLineDetail", "Amount": 6.25, "Description": "Sales tax",
				"AccountBasedExpenseLineDetail": {"AccountRef": {"value": "80"}}}],
			"TotalAmt": 106.25, "TxnDate": "2026-12-17", "VendorRef": {"value": "77"}, "CurrencyRef": {"value": "USD"}}
		ids = {("Item", "D2-ITEM"): "73", ("Supplier", "V"): "77"}
		with mock.patch.object(frappe, "db", mock.MagicMock()):
			frappe.db.get_value.side_effect = lambda dt, name, field: ids[(dt, name)]
			self.assertEqual(pull_edits.financial_changes(doc, record, pull_specs.SPECS["Bill"]), ["lines", "total"])

	def test_purchase_lines_compare_account_and_item_lines(self):
		doc = SimpleNamespace(items=[SimpleNamespace(item_code="QuickBooks Expense", qty=1, amount=150),
			SimpleNamespace(item_code="W", qty=3, amount=60)], total_taxes_and_charges=0, grand_total=210,
			currency="USD", posting_date="2026-12-01", supplier="V")
		record = {"Line": [
			{"DetailType": "AccountBasedExpenseLineDetail", "Amount": 150, "AccountBasedExpenseLineDetail": {"AccountRef": {"value": "66"}}},
			{"DetailType": "ItemBasedExpenseLineDetail", "Amount": 60, "ItemBasedExpenseLineDetail": {"ItemRef": {"value": "21"}, "Qty": 3}}],
			"TotalAmt": 210, "TxnDate": "2026-12-01", "VendorRef": {"value": "77"}, "CurrencyRef": {"value": "USD"}}
		ids = {("Item", "QuickBooks Expense"): None, ("Item", "W"): "21", ("Supplier", "V"): "77"}
		with mock.patch.object(frappe, "db", mock.MagicMock()):
			frappe.db.get_value.side_effect = lambda dt, name, field: ids[(dt, name)]
			self.assertEqual(pull_edits.financial_changes(doc, record, pull_specs.SPECS["Bill"]), [])
			record["Line"][0]["Amount"] = 175
			record["TotalAmt"] = 235
			self.assertEqual(pull_edits.financial_changes(doc, record, pull_specs.SPECS["Bill"]), ["lines", "total"])

	def test_returns_compare_without_sign(self):
		doc = SimpleNamespace(items=[SimpleNamespace(item_code="KIT", qty=-1, amount=-120)], total_taxes_and_charges=-12.9,
			grand_total=-132.9, currency="USD", posting_date="2026-12-01", customer="Bay")
		record = {"Line": [{"DetailType": "SalesItemLineDetail", "Amount": 120, "SalesItemLineDetail": {"ItemRef": {"value": "42"}, "Qty": 1}}],
			"TxnTaxDetail": {"TotalTax": 12.9}, "TotalAmt": 132.9, "TxnDate": "2026-12-01", "CustomerRef": {"value": "66"}}
		ids = {("Item", "KIT"): "42", ("Customer", "Bay"): "66"}
		with mock.patch.object(frappe, "db", mock.MagicMock()):
			frappe.db.get_value.side_effect = lambda dt, name, field: ids[(dt, name)]
			self.assertEqual(pull_edits.financial_changes(doc, record, pull_specs.SPECS["CreditMemo"]), [])

	def test_specs(self):
		self.assertEqual(pull_specs.PULL_ORDER, ("Invoice", "CreditMemo", "Bill", "VendorCredit", "Purchase", "SalesReceipt", "RefundReceipt", "JournalEntry", "Payment", "BillPayment", "Deposit",
			"Transfer", "CreditCardPayment"))
		self.assertEqual((pull_specs.SPECS["VendorCredit"].doctype, pull_specs.SPECS["VendorCredit"].is_return), ("Purchase Invoice", 1))
		self.assertEqual(pull_specs.SPECS["Bill"].party_ref, "VendorRef")


class TestApiReliability(unittest.TestCase):
	def _client(self):
		from quickbooks_connector.core import client as core_client
		from quickbooks_connector.tests.utils import make_settings

		client = core_client.QuickBooksAPI.__new__(core_client.QuickBooksAPI)
		client.settings = make_settings(environment="Sandbox", api_endpoint_sandbox=None)
		client.max_retries, client.timeout = 3, 1
		return client

	def test_timeout_retried_then_succeeds(self):
		import requests

		from quickbooks_connector import api

		ok = requests.Response()
		ok.status_code, ok._content = 200, b'{"Invoice": {"Id": "1"}}'
		with mock.patch("quickbooks_connector.core.oauth.get_valid_access_token", return_value="t"), \
			mock.patch.object(api.requests, "request", side_effect=[requests.exceptions.ReadTimeout("slow"), ok]) as req, \
			mock.patch("time.sleep"):
			self.assertEqual(self._client().make_request("invoice/1"), {"Invoice": {"Id": "1"}})
		self.assertEqual(req.call_count, 2)

	def test_timeout_gives_up_after_two_retries(self):
		import requests

		from quickbooks_connector import api

		with mock.patch("quickbooks_connector.core.oauth.get_valid_access_token", return_value="t"), \
			mock.patch.object(api.requests, "request", side_effect=requests.exceptions.ReadTimeout("slow")) as req, \
			mock.patch("time.sleep"), mock.patch.object(frappe, "log_error"):
			with self.assertRaises(frappe.ValidationError) as ctx:
				self._client().make_request("invoice/1")
		self.assertEqual(req.call_count, 3)
		self.assertIn("Network error while calling QuickBooks", str(ctx.exception))

	def test_log_details_are_stored(self):
		from quickbooks_connector.core.sync_log import log_action

		log_action("Pull test details", {"qb_id": "249", "error": "boom"}, status="Failed")
		stored = frappe.db.get_value("Quickbooks Sync Log", {"action": "Pull test details"}, "long_text")
		frappe.db.rollback()
		frappe.db.delete("Quickbooks Sync Log", {"action": "Pull test details"})
		frappe.db.commit()
		self.assertIn('"qb_id": "249"', stored)


def tearDownModule():
	from quickbooks_connector.tests.utils import reset_controllers

	reset_controllers()
