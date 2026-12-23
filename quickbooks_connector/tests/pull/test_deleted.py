# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Documents made in ERPNext whose QuickBooks record is deleted in QuickBooks (#20):
the pull keeps and flags them (or cancels them, by setting); a push sends them again."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.pull import deleted as qd
from quickbooks_connector.payments import push as pp
from quickbooks_connector.pull import run as pull_run
from quickbooks_connector.pull import specs as pull_specs


def row(**values):
	data = dict(name="map1", reference_doctype="Payment Entry", reference_name="ACC-PAY-2026-00180",
		qbo_entity="JournalEntry", qbo_id="996", origin="ERPNext", status="Linked", link_role="Main")
	data.update(values)
	return frappe._dict(data)


def fake_ctx(action=qd.KEEP):
	ctx = mock.MagicMock()
	ctx.settings = frappe._dict({qd.SETTING: action})
	ctx.run_in_savepoint.side_effect = lambda entity, record, fn, operation=None: fn()
	return ctx


RECORD = {"Id": "996", "status": "Deleted"}


class PullBase(unittest.TestCase):
	def setUp(self):
		self.doc = mock.MagicMock()
		patches = {
			"get": mock.patch("quickbooks_connector.core.entity_map.get"),
			"set_status": mock.patch("quickbooks_connector.core.entity_map.set_status"),
			"by_push": mock.patch("quickbooks_connector.core.push_registry.deleted_by_push", return_value=None),
			"docstatus": mock.patch.object(frappe.db, "get_value", return_value=1),
			"set_value": mock.patch.object(frappe.db, "set_value"),
			"get_doc": mock.patch.object(frappe, "get_doc", return_value=self.doc),
			"meta": mock.patch.object(frappe, "get_meta", return_value=SimpleNamespace(has_field=lambda f: True)),
			"record_failure": mock.patch("quickbooks_connector.core.issues.record_failure", return_value="QBI-1"),
		}
		self.mocks = {k: p.start() for k, p in patches.items()}
		self.addCleanup(mock.patch.stopall)


class TestPullKeepAndFlag(PullBase):
	def test_document_made_in_quickbooks_goes_to_the_normal_pull(self):
		self.mocks["get"].return_value = row(origin="QuickBooks")
		self.assertFalse(qd.handle(fake_ctx(), "JournalEntry", RECORD))
		self.mocks["set_status"].assert_not_called()

	def test_unknown_record_goes_to_the_normal_pull(self):
		self.mocks["get"].return_value = None
		self.assertFalse(qd.handle(fake_ctx(), "JournalEntry", RECORD))

	def test_supplier_advance_journal_deleted_keeps_the_payment_and_flags_it(self):
		self.mocks["get"].return_value = row()
		ctx = fake_ctx()
		self.assertTrue(qd.handle(ctx, "JournalEntry", RECORD))
		self.mocks["set_status"].assert_called_once_with("JournalEntry", "996", qd.GONE)
		values = self.mocks["set_value"].call_args_list[0].args[2]
		self.assertEqual(values["quickbooks_sync_status"], "Deleted")
		self.doc.cancel.assert_not_called()
		comment = self.doc.add_comment.call_args.args[1]
		self.assertIn("JournalEntry 996 was deleted in QuickBooks", comment)
		self.assertIn("made in ERPNext, so it is kept", comment)
		kwargs = self.mocks["record_failure"].call_args.kwargs
		self.assertEqual((kwargs["error_type"], kwargs["status"], kwargs["reference_name"]),
			(qd.GONE, "Partial", "ACC-PAY-2026-00180"))
		# no automatic retry: that would send the document again without a person deciding
		self.mocks["set_value"].assert_any_call("QuickBooks Sync Issue", "QBI-1", "next_retry_at", None, update_modified=False)

	def test_deduction_journal_deleted_flags_without_status_deleted(self):
		self.mocks["get"].return_value = row(link_role="Deduction", qbo_id="997")
		self.assertTrue(qd.handle(fake_ctx(), "JournalEntry", {"Id": "997", "status": "Deleted"}))
		self.mocks["set_status"].assert_called_once_with("JournalEntry", "997", qd.GONE)
		self.assertNotIn("quickbooks_sync_status", str(self.mocks["set_value"].call_args_list[0]))
		self.assertIn("deduction journal", self.doc.add_comment.call_args.args[1])
		self.mocks["record_failure"].assert_called_once()

	def test_record_removed_by_our_own_push_is_skipped(self):
		self.mocks["get"].return_value = row()
		self.mocks["by_push"].return_value = ("Payment Entry", "ACC-PAY-2026-00180")
		ctx = fake_ctx()
		self.assertTrue(qd.handle(ctx, "JournalEntry", RECORD))
		self.mocks["set_status"].assert_not_called()
		self.assertEqual(ctx.note.call_args.args[0], "skipped")

	def test_cancelled_document_only_updates_the_map(self):
		self.mocks["get"].return_value = row()
		self.mocks["docstatus"].return_value = 2
		self.assertTrue(qd.handle(fake_ctx(), "JournalEntry", RECORD))
		self.mocks["set_status"].assert_called_once_with("JournalEntry", "996", qd.GONE)
		self.mocks["record_failure"].assert_not_called()

	def test_delete_seen_again_keeps_the_flagged_document(self):
		# the pull windows overlap: the same delete comes back; the normal pull must not cancel the document
		self.mocks["get"].return_value = row(status=qd.GONE)
		self.assertTrue(qd.handle(fake_ctx(), "JournalEntry", RECORD))
		self.mocks["set_status"].assert_not_called()
		self.mocks["record_failure"].assert_not_called()

	def test_delete_of_a_cancelled_document_goes_to_the_normal_pull(self):
		self.mocks["get"].return_value = row(status=qd.GONE)
		self.mocks["docstatus"].return_value = 2
		self.assertFalse(qd.handle(fake_ctx(), "JournalEntry", RECORD))


class TestPullCancelSetting(PullBase):
	def test_invoice_is_cancelled_through_the_normal_pull_path(self):
		self.mocks["get"].return_value = row(reference_doctype="Sales Invoice", reference_name="ACC-SINV-1",
			qbo_entity="Invoice", qbo_id="700")
		ctx = fake_ctx(qd.CANCEL)
		qd.handle(ctx, "Invoice", {"Id": "700", "status": "Deleted"})
		ctx.cancel_linked.assert_called_once_with(pull_specs.SPECS["Invoice"], "ACC-SINV-1", mock.ANY, "Deleted")
		self.mocks["record_failure"].assert_not_called()

	def test_customer_payment_is_cancelled_through_the_payment_path(self):
		self.mocks["get"].return_value = row(qbo_entity="Payment", qbo_id="800")
		with mock.patch("quickbooks_connector.payments.pull.cancel_payment") as cancel_payment:
			qd.handle(fake_ctx(qd.CANCEL), "Payment", {"Id": "800", "status": "Deleted"})
		self.assertEqual(cancel_payment.call_args.args[2], "ACC-PAY-2026-00180")

	def test_supplier_advance_journal_cancels_the_payment_entry(self):
		self.mocks["get"].return_value = row()
		qd.handle(fake_ctx(qd.CANCEL), "JournalEntry", RECORD)
		self.doc.cancel.assert_called_once()
		self.assertTrue(self.doc.flags.from_quickbooks)
		self.assertIn("Cancelled because QuickBooks JournalEntry 996", self.doc.add_comment.call_args.args[1])

	def test_link_record_is_flagged_not_cancelled(self):
		self.mocks["get"].return_value = row(link_role="Advance Link", qbo_entity="BillPayment", qbo_id="998")
		qd.handle(fake_ctx(qd.CANCEL), "BillPayment", {"Id": "998", "status": "Deleted"})
		self.doc.cancel.assert_not_called()
		self.mocks["record_failure"].assert_called_once()


class TestPullRouting(unittest.TestCase):
	def test_deleted_journal_of_a_payment_entry_does_not_reach_the_journal_pull(self):
		ctx = mock.MagicMock()
		ctx.api.make_request.return_value = {"CDCResponse": [{"QueryResponse": [{"JournalEntry": [RECORD]}]}]}
		with mock.patch.object(qd, "handle", return_value=True) as handle, \
			mock.patch("quickbooks_connector.journals.pull.cancel_deleted") as journal_cancel:
			pull_run.pull_deleted_and_voided(ctx, frappe.utils.now_datetime())
		handle.assert_called_once_with(ctx, "JournalEntry", RECORD)
		ctx.run_in_savepoint.assert_not_called()
		journal_cancel.assert_not_called()


class TestResendCheck(unittest.TestCase):
	def setUp(self):
		patches = {
			"for_document": mock.patch("quickbooks_connector.core.entity_map.for_document"),
			"rows": mock.patch("quickbooks_connector.core.entity_map.rows_for_document", return_value=[]),
			"set_status": mock.patch("quickbooks_connector.core.entity_map.set_status"),
			"exists": mock.patch.object(qd, "exists"),
			"delete": mock.patch.object(qd, "_delete_quietly"),
		}
		self.mocks = {k: p.start() for k, p in patches.items()}
		self.addCleanup(mock.patch.stopall)
		self.addCleanup(lambda: setattr(frappe.local, qd._PENDING, {}))

	def test_never_pushed(self):
		self.mocks["for_document"].return_value = None
		self.assertIsNone(qd.resend_check("Payment Entry", "PE-1", object()))

	def test_live_record_is_kept(self):
		self.mocks["for_document"].return_value = row()
		self.mocks["exists"].return_value = True
		self.assertIsNone(qd.resend_check("Payment Entry", "PE-1", object()))
		self.mocks["set_status"].assert_not_called()

	def test_deleted_main_record_is_marked_and_its_links_removed(self):
		self.mocks["for_document"].return_value = row()
		self.mocks["rows"].return_value = [row(), row(link_role="Advance Link", qbo_entity="BillPayment", qbo_id="998")]
		self.mocks["exists"].side_effect = lambda api, entity, qbo_id: entity == "BillPayment"
		gone = qd.resend_check("Payment Entry", "PE-1", object())
		self.assertEqual(gone.qbo_id, "996")
		self.mocks["delete"].assert_called_once_with(mock.ANY, "BillPayment", "998")
		self.mocks["set_status"].assert_has_calls([mock.call("JournalEntry", "996", qd.GONE),
			mock.call("BillPayment", "998", qd.GONE)])

	def test_main_marked_by_the_pull_needs_no_read(self):
		self.mocks["for_document"].return_value = row(status=qd.GONE)
		self.assertEqual(qd.resend_check("Payment Entry", "PE-1", object()).qbo_id, "996")
		self.mocks["exists"].assert_not_called()

	def test_only_a_link_record_deleted(self):
		self.mocks["for_document"].return_value = row(qbo_entity="Payment", qbo_id="800")
		self.mocks["rows"].return_value = [row(link_role="Deduction", qbo_id="997")]
		self.mocks["exists"].side_effect = lambda api, entity, qbo_id: qbo_id == "800"
		self.assertIsNone(qd.resend_check("Payment Entry", "PE-1", object()))
		self.mocks["set_status"].assert_called_once_with("JournalEntry", "997", qd.GONE)
		self.mocks["delete"].assert_not_called()


class TestAfterPush(unittest.TestCase):
	def tearDown(self):
		setattr(frappe.local, qd._PENDING, {})

	def test_comment_and_issue_closed_after_a_resend(self):
		setattr(frappe.local, qd._PENDING, {("Payment Entry", "PE-1"): row()})
		doc = mock.MagicMock()
		with mock.patch.object(frappe, "get_doc", return_value=doc), mock.patch.object(qd, "close_issue") as close:
			qd.after_push("Payment Entry", "PE-1", "JournalEntry", {"Id": "1001"})
		self.assertIn("JournalEntry 996 was deleted in QuickBooks; sent again as JournalEntry 1001",
			doc.add_comment.call_args.args[1])
		close.assert_called_once()

	def test_normal_push_adds_nothing(self):
		with mock.patch.object(frappe, "get_doc") as get_doc:
			qd.after_push("Payment Entry", "PE-1", "Payment", {"Id": "1"})
		get_doc.assert_not_called()


class TestPrepareResend(unittest.TestCase):
	def test_invoice_whose_record_is_gone_loses_its_id(self):
		doc = mock.MagicMock(doctype="Sales Invoice", quickbooks_id="700")
		doc.name = "ACC-SINV-1"
		doc.meta.has_field.side_effect = lambda f: f in ("quickbooks_id", "quickbooks_sync_token")
		with mock.patch.object(qd, "resend_check", return_value=row()), mock.patch.object(frappe.db, "set_value") as sv:
			self.assertTrue(qd.prepare_resend(doc, api=object()))
		sv.assert_called_once_with("Sales Invoice", "ACC-SINV-1", {"quickbooks_id": None, "quickbooks_sync_token": None},
			update_modified=False)

	def test_never_pushed_invoice_reads_nothing(self):
		with mock.patch.object(qd, "resend_check") as check:
			self.assertIsNone(qd.prepare_resend(SimpleNamespace(quickbooks_id=None)))
		check.assert_not_called()


class TestPaymentPushResends(unittest.TestCase):
	def setUp(self):
		self.pe = mock.MagicMock(docstatus=1, company="US Test Co", payment_type="Pay")
		self.pe.name = "ACC-PAY-2026-00180"
		settings = SimpleNamespace(is_connected=1, company="US Test Co")
		patches = [
			mock.patch("quickbooks_connector.core.push_lock.hold"),
			mock.patch("quickbooks_connector.core.settings.get_settings", return_value=settings),
			mock.patch("quickbooks_connector.payments.refund_push.is_refund", return_value=False),
		]
		for p in patches:
			p.start()
		self.addCleanup(mock.patch.stopall)

	def test_deleted_supplier_advance_is_created_again(self):
		with mock.patch.object(qd, "resend_check", return_value=row()) as check, mock.patch.object(qd, "clear_ids") as clear, \
			mock.patch.object(pp, "main_row", return_value=row(status=qd.GONE)), \
			mock.patch.object(pp, "create", return_value={"status": "synced"}) as create, \
			mock.patch.object(pp, "update_allocations") as update:
			pp.push(self.pe, api=object())
		check.assert_called_once()
		clear.assert_called_once_with(self.pe)
		create.assert_called_once()
		update.assert_not_called()

	def test_live_payment_updates_allocations(self):
		with mock.patch.object(qd, "resend_check", return_value=None), \
			mock.patch.object(pp, "main_row", return_value=row(qbo_entity="BillPayment")), \
			mock.patch.object(pp, "_resend_deduction") as deduction, \
			mock.patch.object(pp, "create") as create, \
			mock.patch.object(pp, "update_allocations", return_value={"status": "synced"}) as update:
			pp.push(self.pe, api=object())
		deduction.assert_called_once()
		update.assert_called_once()
		create.assert_not_called()


class TestCancelInErpnext(unittest.TestCase):
	def test_cancel_closes_the_deleted_issue(self):
		with mock.patch.object(frappe, "get_all", return_value=["QBI-1"]), \
			mock.patch("quickbooks_connector.core.issues._close") as close:
			qd.on_cancel(SimpleNamespace(doctype="Payment Entry", name="PE-1"))
		close.assert_called_once_with("QBI-1", "Resolved", mock.ANY)

	def test_invoice_cancel_removes_nothing_when_the_record_is_gone(self):
		from quickbooks_connector.core import cancel as qb_cancel

		doc = frappe._dict(doctype="Sales Invoice", name="ACC-SINV-1", quickbooks_id="700", quickbooks_sync_status="Deleted")
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=SimpleNamespace(is_connected=1)), \
			mock.patch("quickbooks_connector.core.entity_map.for_document", return_value=row(status=qd.GONE)), \
			mock.patch("quickbooks_connector.core.cancel.remove_qb_transaction") as remove:
			qb_cancel.on_cancel_remove_from_qb(doc)
		remove.assert_not_called()

	def test_setting_defaults_to_keep(self):
		self.assertEqual(qd.action(frappe._dict()), qd.KEEP)
		self.assertEqual(qd.action(frappe._dict({qd.SETTING: qd.CANCEL})), qd.CANCEL)
