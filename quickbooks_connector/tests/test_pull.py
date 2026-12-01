"""Tests for the QuickBooks → ERPNext invoice pull (demo scope). QBO is mocked."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector import qb_pull
from quickbooks_connector.qb_doc_hooks import pull_in_progress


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
		from quickbooks_connector import qb_customer_hooks, qb_invoice_hooks, qb_payment_hooks, qb_purchase_hooks

		frappe.flags.in_quickbooks_pull = True
		doc = frappe._dict(flags=frappe._dict(), name="X", doctype="Sales Invoice", quickbooks_id="1",
			amended_from="Y", quickbooks_payment_id="9")
		with mock.patch("quickbooks_connector.api.QuickBooksAPI") as client, \
			mock.patch("quickbooks_connector.api.requests") as req, \
			mock.patch("quickbooks_connector.api.get_settings") as settings:
			for hook in (qb_invoice_hooks.on_sales_invoice_submit, qb_invoice_hooks.on_sales_invoice_cancel,
				qb_purchase_hooks.on_purchase_invoice_submit, qb_purchase_hooks.on_purchase_invoice_cancel,
				qb_payment_hooks.on_payment_entry_cancel, qb_customer_hooks.on_customer_update):
				hook(doc)
		client.assert_not_called()
		self.assertFalse(req.mock_calls)
		settings.assert_not_called()


class TestHelpers(unittest.TestCase):
	def test_voided(self):
		self.assertTrue(qb_pull.is_voided({"TotalAmt": 0, "PrivateNote": "Voided"}))
		self.assertFalse(qb_pull.is_voided({"TotalAmt": 0, "PrivateNote": ""}))
		self.assertFalse(qb_pull.is_voided({"TotalAmt": 10, "PrivateNote": "Voided"}))

	def test_qbo_datetime_has_offset(self):
		value = qb_pull.qbo_datetime("2026-12-01 10:00:00")
		self.assertRegex(value, r"^2026-12-01T10:00:00[+-]\d\d:\d\d$")

	def test_query_pages(self):
		api = mock.MagicMock()
		page = lambda n: {"QueryResponse": {"Invoice": [{"Id": str(i)} for i in range(n)]}}
		api.make_request.side_effect = [page(qb_pull.PAGE_SIZE), page(3)]
		rows = list(qb_pull.query_changed_invoices(api, "2026-12-01 10:00:00"))
		self.assertEqual(len(rows), qb_pull.PAGE_SIZE + 3)
		second = api.make_request.call_args_list[1].kwargs["params"]["query"]
		self.assertIn(f"STARTPOSITION {qb_pull.PAGE_SIZE + 1}", second)
		self.assertIn("MetaData.LastUpdatedTime >", second)

	def test_failure_rolls_back_one_invoice_and_continues(self):
		ctx = qb_pull.PullContext(mock.MagicMock(), SimpleNamespace(company="C"))
		calls = []

		def apply(inv):
			calls.append(inv["Id"])
			if inv["Id"] == "2":
				frappe.throw("Closed accounting period")

		with mock.patch.object(ctx, "apply", side_effect=apply), \
			mock.patch.object(frappe, "db", mock.MagicMock()), mock.patch("quickbooks_connector.api.log_action") as log:
			for i in ("1", "2", "3"):
				ctx.process({"Id": i, "DocNumber": f"D{i}"})
			rollback = frappe.db.rollback.call_args_list
		self.assertEqual(calls, ["1", "2", "3"])
		self.assertEqual(len(rollback), 1)
		self.assertEqual(rollback[0].kwargs, {"save_point": "qb_pull_invoice"})
		self.assertEqual(ctx.summary()["failed"], 1)
		self.assertIn("Closed accounting period", ctx.failed[0]["reason"])
		self.assertEqual(log.call_args.kwargs["status"], "Failed")


class TestScheduledPull(unittest.TestCase):
	def _run(self, enabled, invoice_error=None):
		settings = SimpleNamespace(is_connected=1, get=lambda k: enabled if k == "enable_auto_pull" else None)
		with mock.patch("quickbooks_connector.api.get_settings", return_value=settings), \
			mock.patch.object(qb_pull, "run_pull", side_effect=invoice_error) as pull, \
			mock.patch("quickbooks_connector.api.sync_payments") as payments, \
			mock.patch("quickbooks_connector.api.log_action") as log, mock.patch.object(frappe, "db", mock.MagicMock()):
			qb_pull.scheduled_pull()
		return pull, payments, log

	def test_off_does_nothing(self):
		pull, payments, _ = self._run(0)
		pull.assert_not_called()
		payments.assert_not_called()

	def test_on_runs_invoices_then_payments(self):
		pull, payments, _ = self._run(1)
		pull.assert_called_once()
		payments.assert_called_once()

	def test_invoice_failure_still_pulls_payments(self):
		pull, payments, log = self._run(1, invoice_error=Exception("QuickBooks down"))
		payments.assert_called_once()
		self.assertIn("invoices failed", log.call_args[0][0])

	def test_registered_every_5_minutes(self):
		from quickbooks_connector import hooks

		self.assertIn("quickbooks_connector.qb_pull.scheduled_pull", hooks.scheduler_events["cron"]["*/5 * * * *"])


class TestVoidAndDelete(unittest.TestCase):
	def _ctx(self):
		ctx = qb_pull.PullContext(mock.MagicMock(), SimpleNamespace(company="C"))
		ctx.cancel_linked = mock.MagicMock()
		ctx.run_in_savepoint = lambda inv, fn: fn()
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
		with mock.patch.object(qb_pull, "linked_sales_invoice", side_effect=lambda i: linked.get(i)):
			qb_pull.pull_deleted_and_voided(ctx, "2026-12-01 10:00:00")
		calls = [(c.args[0], c.args[2]) for c in ctx.cancel_linked.call_args_list]
		self.assertEqual(calls, [("SI-1", "Deleted"), ("SI-2", "Voided")])
		params = ctx.api.make_request.call_args.kwargs["params"]
		self.assertEqual(params["entities"], "Invoice")

	def test_query_void_on_linked_cancels(self):
		ctx = self._ctx()
		ctx.on_linked({"Id": "2", "TotalAmt": 0, "PrivateNote": "Voided"}, frappe._dict(name="SI-2", docstatus=1))
		ctx.cancel_linked.assert_called_once()

	def test_already_cancelled_is_left_alone(self):
		ctx = self._ctx()
		ctx.on_linked({"Id": "2", "TotalAmt": 0, "PrivateNote": "Voided"}, frappe._dict(name="SI-2", docstatus=2))
		ctx.cancel_linked.assert_not_called()
		self.assertEqual(ctx.skipped[0]["reason"], "already in ERPNext")
