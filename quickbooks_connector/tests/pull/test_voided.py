# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Documents made in ERPNext and voided in QuickBooks (#66): the same setting
as a delete ("Keep and flag" or "Cancel in ERPNext"); Push makes a new
QuickBooks record; the connector's own voids and $0 payments are skipped.
QuickBooks and the database are mocked; nothing is written."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.pull import deleted as qd
from quickbooks_connector.payments import push as pp
from quickbooks_connector.pull import context as pull_context
from quickbooks_connector.pull import run as pull_run
from quickbooks_connector.pull import specs as pull_specs

INVOICE = {"Id": "700", "SyncToken": "3", "TotalAmt": 0, "PrivateNote": "Voided - ERPNext ACC-SINV-1"}


def row(**values):
	data = dict(name="map1", reference_doctype="Sales Invoice", reference_name="ACC-SINV-1", qbo_entity="Invoice",
		qbo_id="700", origin="ERPNext", status="Linked", link_role="Main")
	data.update(values)
	return frappe._dict(data)


def fake_ctx(action=qd.KEEP):
	ctx = mock.MagicMock()
	ctx.settings = frappe._dict({qd.SETTING: action})
	ctx.run_in_savepoint.side_effect = lambda entity, record, fn, operation=None: fn()
	return ctx


class TestIsVoided(unittest.TestCase):
	def test_voided_in_the_app_or_the_api(self):
		self.assertTrue(qd.is_voided("Invoice", INVOICE))
		self.assertTrue(qd.is_voided("SalesReceipt", {"TotalAmt": 0, "PrivateNote": "Voided"}))
		self.assertTrue(qd.is_voided("JournalEntry", {"TotalAmt": 0.0, "PrivateNote": "Voided - rent"}))
		self.assertTrue(qd.is_voided("Transfer", {"Amount": 0, "PrivateNote": "Voided - ERPNext ACC-PAY-1"}))
		# a payment voided through the API: no memo and no lines
		self.assertTrue(qd.is_voided("Payment", {"TotalAmt": 0, "Line": []}))
		self.assertTrue(qd.is_voided("BillPayment", {"TotalAmt": 0}))

	def test_not_voided(self):
		self.assertFalse(qd.is_voided("Invoice", {"TotalAmt": 95.4, "PrivateNote": "Voided - typo"}))
		self.assertFalse(qd.is_voided("Invoice", {"TotalAmt": 0, "PrivateNote": "ERPNext ACC-SINV-1"}))
		self.assertFalse(qd.is_voided("Invoice", {"TotalAmt": 0, "PrivateNote": "ERPNext X: voided by mistake"}))
		self.assertFalse(qd.is_voided("Invoice", dict(INVOICE, status="Deleted")))
		self.assertFalse(qd.is_voided("Customer", {"PrivateNote": "Voided"}))  # no amount at all
		# a $0 payment that links credits always has lines
		self.assertFalse(qd.is_voided("Payment", {"TotalAmt": 0, "Line": [{"Amount": 10}], "PrivateNote": "ERPNext PE-1"}))


class PullBase(unittest.TestCase):
	def setUp(self):
		self.doc = mock.MagicMock()
		patches = {
			"get": mock.patch("quickbooks_connector.core.entity_map.get", return_value=row()),
			"set_status": mock.patch("quickbooks_connector.core.entity_map.set_status"),
			"own_push": mock.patch("quickbooks_connector.core.entity_map.is_own_push", return_value=False),
			"by_push": mock.patch("quickbooks_connector.core.push_registry.deleted_by_push", return_value=None),
			"docstatus": mock.patch.object(frappe.db, "get_value", return_value=1),
			"set_value": mock.patch.object(frappe.db, "set_value"),
			"get_doc": mock.patch.object(frappe, "get_doc", return_value=self.doc),
			"meta": mock.patch.object(frappe, "get_meta", return_value=SimpleNamespace(has_field=lambda f: True)),
			"record_failure": mock.patch("quickbooks_connector.core.issues.record_failure", return_value="QBI-1"),
		}
		self.mocks = {k: p.start() for k, p in patches.items()}
		self.addCleanup(mock.patch.stopall)


class TestKeepAndFlag(PullBase):
	def test_invoice_made_in_erpnext_is_kept_and_flagged(self):
		ctx = fake_ctx()
		self.assertTrue(qd.handle_void(ctx, "Invoice", INVOICE))
		self.mocks["set_status"].assert_called_once_with("Invoice", "700", qd.VOIDED)
		values = self.mocks["set_value"].call_args_list[0].args[2]
		self.assertEqual(values["quickbooks_sync_status"], "Voided in QuickBooks")
		self.doc.cancel.assert_not_called()
		comment = self.doc.add_comment.call_args.args[1]
		self.assertIn("QuickBooks Invoice 700 was voided in QuickBooks", comment)
		self.assertIn("made in ERPNext, so it is kept", comment)
		self.assertIn("as a new QuickBooks record", comment)
		kwargs = self.mocks["record_failure"].call_args.kwargs
		self.assertEqual((kwargs["error_type"], kwargs["operation"], kwargs["status"]), (qd.VOIDED, "Void", "Partial"))
		self.mocks["set_value"].assert_any_call("QuickBooks Sync Issue", "QBI-1", "next_retry_at", None, update_modified=False)
		ctx.cancel_linked.assert_not_called()

	def test_every_kind_of_record(self):
		for entity, doctype, record in (
				("SalesReceipt", "Sales Invoice", {"Id": "1", "TotalAmt": 0, "PrivateNote": "Voided"}),
				("Payment", "Payment Entry", {"Id": "2", "TotalAmt": 0, "Line": []}),
				("BillPayment", "Payment Entry", {"Id": "3", "TotalAmt": 0, "PrivateNote": "Voided - ERPNext PE-2"}),
				("Purchase", "Purchase Invoice", {"Id": "4", "TotalAmt": 0, "PrivateNote": "Voided - ERPNext PINV-1"}),
				("JournalEntry", "Journal Entry", {"Id": "5", "TotalAmt": 0, "PrivateNote": "Voided"}),
				("Transfer", "Payment Entry", {"Id": "6", "Amount": 0, "PrivateNote": "Voided"})):
			self.mocks["get"].return_value = row(qbo_entity=entity, qbo_id=record["Id"], reference_doctype=doctype)
			self.mocks["set_status"].reset_mock()
			self.assertTrue(qd.handle_void(fake_ctx(), entity, record), entity)
			self.mocks["set_status"].assert_called_once_with(entity, record["Id"], qd.VOIDED)

	def test_link_record_is_flagged_without_the_document_status(self):
		self.mocks["get"].return_value = row(reference_doctype="Payment Entry", link_role="Credit Link",
			qbo_entity="Payment", qbo_id="801")
		qd.handle_void(fake_ctx(qd.CANCEL), "Payment", {"Id": "801", "TotalAmt": 0, "PrivateNote": "Voided"})
		self.doc.cancel.assert_not_called()
		self.assertNotIn("quickbooks_sync_status", str(self.mocks["set_value"].call_args_list[0]))
		self.assertIn("$0 payment that links the credit notes", self.doc.add_comment.call_args.args[1])

	def test_without_savepoint_inside_the_pull(self):
		ctx = fake_ctx()
		self.assertTrue(qd.handle_void(ctx, "Invoice", INVOICE, savepoint=False))
		ctx.run_in_savepoint.assert_not_called()
		self.mocks["set_status"].assert_called_once()


class TestNormalPull(PullBase):
	def test_document_made_in_quickbooks_is_left_to_the_normal_pull(self):
		self.mocks["get"].return_value = row(origin="QuickBooks")
		self.assertFalse(qd.handle_void(fake_ctx(), "Invoice", INVOICE))
		self.mocks["set_status"].assert_not_called()

	def test_record_not_voided_is_left_to_the_normal_pull(self):
		self.assertFalse(qd.handle_void(fake_ctx(), "Invoice", {"Id": "700", "TotalAmt": 95.4}))
		self.mocks["get"].assert_not_called()

	def test_unknown_record(self):
		self.mocks["get"].return_value = None
		self.assertFalse(qd.handle_void(fake_ctx(), "Invoice", INVOICE))


class TestOwnVoids(PullBase):
	"""The connector's own cancel voids invoices and sets payments to $0: never flagged."""

	def test_void_registered_by_our_cancel_is_skipped(self):
		self.mocks["by_push"].return_value = ("Payment Entry", "ACC-PAY-1")
		ctx = fake_ctx()
		self.assertTrue(qd.handle_void(ctx, "Payment", {"Id": "800", "TotalAmt": 0, "Line": []}))
		self.mocks["set_status"].assert_not_called()
		self.mocks["record_failure"].assert_not_called()
		self.assertEqual(ctx.note.call_args.args[0], "skipped")

	def test_same_sync_token_as_our_push_is_skipped(self):
		self.mocks["own_push"].return_value = True
		self.assertTrue(qd.handle_void(fake_ctx(), "Payment", {"Id": "800", "TotalAmt": 0, "Line": [], "SyncToken": "5"}))
		self.mocks["record_failure"].assert_not_called()

	def test_after_our_cancel_committed_the_normal_pull_sees_a_cancelled_document(self):
		self.mocks["get"].return_value = row(status="Cancelled")
		self.assertFalse(qd.handle_void(fake_ctx(), "Invoice", INVOICE))
		self.mocks["record_failure"].assert_not_called()

	def test_cancelled_document_only_updates_the_map(self):
		self.mocks["docstatus"].return_value = 2
		self.assertTrue(qd.handle_void(fake_ctx(), "Invoice", INVOICE))
		self.mocks["set_status"].assert_called_once_with("Invoice", "700", qd.VOIDED)
		self.mocks["record_failure"].assert_not_called()

	def test_void_seen_again_keeps_the_flagged_document(self):
		self.mocks["get"].return_value = row(status=qd.VOIDED)
		self.assertTrue(qd.handle_void(fake_ctx(), "Invoice", INVOICE))
		self.mocks["set_status"].assert_not_called()

	def test_invoice_cancel_registers_its_void_first(self):
		from quickbooks_connector.core import cancel as qb_cancel

		doc = frappe._dict(doctype="Sales Invoice", name="ACC-SINV-1", quickbooks_id="700", quickbooks_entity="Invoice")
		order = []
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=SimpleNamespace(is_connected=1)), \
				mock.patch.object(qd, "own_record_gone", return_value=False), \
				mock.patch("quickbooks_connector.core.client.QuickBooksAPI"), mock.patch("quickbooks_connector.core.sync_log.log_action"), \
				mock.patch("quickbooks_connector.core.issues.resolve"), \
				mock.patch("quickbooks_connector.core.push_registry.remember_deleted",
					side_effect=lambda *a: order.append(("register",) + a)), \
				mock.patch("quickbooks_connector.core.cancel.remove_qb_transaction", side_effect=lambda *a, **k: order.append(("void",)) or "void"):
			qb_cancel.on_cancel_remove_from_qb(doc)
		self.assertEqual(order, [("register", "Invoice", "700", "Sales Invoice", "ACC-SINV-1"), ("void",)])

	def test_payment_cancel_registers_each_record_and_skips_a_voided_one(self):
		pe = frappe._dict(name="ACC-PAY-1", quickbooks_payment_id="800", quickbooks_bill_payment_id=None,
			quickbooks_journal_id="997")
		linked = [row(reference_doctype="Payment Entry", qbo_entity="JournalEntry", qbo_id="997", link_role="Deduction")]
		voided = [row(reference_doctype="Payment Entry", qbo_entity="Payment", qbo_id="800", status=qd.VOIDED)]
		with mock.patch("quickbooks_connector.core.push_lock.hold"), \
				mock.patch("quickbooks_connector.core.entity_map.rows_for_document",
					side_effect=lambda d, n, status="Linked", latest=False: linked if status == "Linked" else linked + voided), \
				mock.patch("quickbooks_connector.core.entity_map.set_status"), \
				mock.patch("quickbooks_connector.core.issues.resolve"), \
				mock.patch.object(frappe.db, "set_value"), \
				mock.patch("quickbooks_connector.core.push_registry.remember_deleted") as register, \
				mock.patch.object(pp, "_remove", return_value="deleted") as remove:
			pp.remove_from_quickbooks(pe, api=object())
		remove.assert_called_once_with(mock.ANY, pe, "JournalEntry", "997", "Deduction")
		register.assert_called_once_with("JournalEntry", "997", "Payment Entry", "ACC-PAY-1")


class TestCancelSetting(PullBase):
	def test_invoice_is_cancelled_as_voided(self):
		ctx = fake_ctx(qd.CANCEL)
		qd.handle_void(ctx, "Invoice", INVOICE)
		ctx.cancel_linked.assert_called_once_with(pull_specs.SPECS["Invoice"], "ACC-SINV-1", INVOICE, "Voided")
		self.mocks["record_failure"].assert_not_called()

	def test_payment_is_cancelled_through_the_payment_path(self):
		self.mocks["get"].return_value = row(reference_doctype="Payment Entry", reference_name="ACC-PAY-1",
			qbo_entity="Payment", qbo_id="800")
		with mock.patch("quickbooks_connector.payments.pull.cancel_payment") as cancel_payment:
			qd.handle_void(fake_ctx(qd.CANCEL), "Payment", {"Id": "800", "TotalAmt": 0, "Line": []})
		self.assertEqual((cancel_payment.call_args.args[2], cancel_payment.call_args.args[4]), ("ACC-PAY-1", "Voided"))

	def test_journal_entry_is_cancelled(self):
		self.mocks["get"].return_value = row(reference_doctype="Journal Entry", reference_name="ACC-JV-1",
			qbo_entity="JournalEntry", qbo_id="990")
		qd.handle_void(fake_ctx(qd.CANCEL), "JournalEntry", {"Id": "990", "TotalAmt": 0, "PrivateNote": "Voided"})
		self.doc.cancel.assert_called_once()
		self.assertTrue(self.doc.flags.from_quickbooks)
		self.mocks["set_status"].assert_called_once_with("JournalEntry", "990", "Cancelled")
		self.assertIn("JournalEntry 990 was voided in QuickBooks", self.doc.add_comment.call_args.args[1])


class TestPullRouting(unittest.TestCase):
	def test_query_pull_checks_the_void_first(self):
		ctx = mock.MagicMock()
		with mock.patch.object(qd, "handle_void", return_value=True) as handle, \
				mock.patch("quickbooks_connector.payments.pull.apply_payment") as apply_payment:
			pull_context.PullContext.apply(ctx, "Payment", {"Id": "800"})
		handle.assert_called_once_with(ctx, "Payment", {"Id": "800"}, savepoint=False)
		apply_payment.assert_not_called()

	def test_query_pull_goes_on_when_not_ours(self):
		ctx = mock.MagicMock()
		with mock.patch.object(qd, "handle_void", return_value=False), \
				mock.patch("quickbooks_connector.payments.pull.apply_payment") as apply_payment:
			pull_context.PullContext.apply(ctx, "Payment", {"Id": "800"})
		apply_payment.assert_called_once_with(ctx, "Payment", {"Id": "800"})

	def test_cdc_void_of_an_erpnext_invoice_is_not_cancelled(self):
		ctx = mock.MagicMock()
		ctx.api.make_request.return_value = {"CDCResponse": [{"QueryResponse": [{"Invoice": [INVOICE]}]}]}
		with mock.patch.object(qd, "handle_void", return_value=True) as handle:
			pull_run.pull_deleted_and_voided(ctx, frappe.utils.now_datetime())
		handle.assert_called_once_with(ctx, "Invoice", INVOICE)
		ctx.run_in_savepoint.assert_not_called()


class TestPushAgain(unittest.TestCase):
	def setUp(self):
		patches = {
			"for_document": mock.patch("quickbooks_connector.core.entity_map.for_document", return_value=row(status=qd.VOIDED)),
			"rows": mock.patch("quickbooks_connector.core.entity_map.rows_for_document", return_value=[]),
			"set_status": mock.patch("quickbooks_connector.core.entity_map.set_status"),
			"exists": mock.patch.object(qd, "exists"),
		}
		self.mocks = {k: p.start() for k, p in patches.items()}
		self.addCleanup(mock.patch.stopall)
		self.addCleanup(lambda: setattr(frappe.local, qd._PENDING, {}))

	def test_voided_record_is_made_again_not_reused(self):
		self.assertEqual(qd.resend_check("Sales Invoice", "ACC-SINV-1", object()).qbo_id, "700")
		self.mocks["exists"].assert_not_called()

	def test_comment_and_issue_closed_after_the_new_record(self):
		qd.resend_check("Sales Invoice", "ACC-SINV-1", object())
		doc = mock.MagicMock()
		with mock.patch.object(frappe, "get_doc", return_value=doc), mock.patch.object(qd, "close_issue") as close:
			qd.after_push("Sales Invoice", "ACC-SINV-1", "Invoice", {"Id": "1105"})
		self.assertIn("Invoice 700 was voided in QuickBooks; sent again as Invoice 1105", doc.add_comment.call_args.args[1])
		close.assert_called_once()

	def test_payment_push_creates_a_new_payment(self):
		pe = mock.MagicMock(docstatus=1, company="US Test Co", payment_type="Receive")
		pe.name = "ACC-PAY-1"
		with mock.patch("quickbooks_connector.core.push_lock.hold"), \
				mock.patch("quickbooks_connector.core.settings.get_settings",
					return_value=SimpleNamespace(is_connected=1, company="US Test Co")), \
				mock.patch("quickbooks_connector.payments.checks.check_before_push"), \
				mock.patch("quickbooks_connector.payments.refund_push.is_refund", return_value=False), \
				mock.patch.object(qd, "clear_ids") as clear, \
				mock.patch.object(pp, "main_row", return_value=row(qbo_entity="Payment", status=qd.VOIDED)), \
				mock.patch.object(pp, "create", return_value={"status": "synced"}) as create, \
				mock.patch.object(pp, "update_allocations") as update:
			pp.push(pe, api=object())
		clear.assert_called_once_with(pe)
		create.assert_called_once()
		update.assert_not_called()

	def test_amendment_of_a_voided_payment_does_not_reuse_it(self):
		with mock.patch.object(frappe.db, "get_value", return_value=frappe._dict(qbo_id="800", status=qd.VOIDED)):
			self.assertIsNone(pp.amended_original(frappe._dict(name="ACC-PAY-1-1", amended_from="ACC-PAY-1")))

	def test_amendment_of_a_voided_invoice_gets_a_new_invoice(self):
		from quickbooks_connector.sales import invoice_hooks as qb_invoice_hooks

		doc = frappe._dict(name="ACC-SINV-1-1", amended_from="ACC-SINV-1", is_pos=0, is_return=0)
		with mock.patch.object(frappe.db, "get_value",
				side_effect=lambda dt, filters, field, **kw: qd.VOIDED if field == "status" else "Invoice"):
			self.assertTrue(qb_invoice_hooks._new_record_on_amend(doc))
		with mock.patch.object(frappe.db, "get_value",
				side_effect=lambda dt, filters, field, **kw: "Cancelled" if field == "status" else "Invoice"):
			self.assertFalse(qb_invoice_hooks._new_record_on_amend(doc))  # voided by our cancel: updated as before


class TestCancelInErpnext(unittest.TestCase):
	def test_cancel_closes_the_voided_issue_too(self):
		with mock.patch.object(frappe, "get_all", return_value=["QBI-1"]) as get_all, \
				mock.patch("quickbooks_connector.core.issues._close") as close:
			qd.on_cancel(SimpleNamespace(doctype="Sales Invoice", name="ACC-SINV-1"))
		self.assertEqual(get_all.call_args.kwargs["filters"]["error_type"], ["in", qd.REMOVED])
		close.assert_called_once_with("QBI-1", "Resolved", mock.ANY)

	def test_invoice_cancel_does_not_void_it_again(self):
		from quickbooks_connector.core import cancel as qb_cancel

		doc = frappe._dict(doctype="Sales Invoice", name="ACC-SINV-1", quickbooks_id="700",
			quickbooks_sync_status="Voided in QuickBooks")
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=SimpleNamespace(is_connected=1)), \
				mock.patch("quickbooks_connector.core.entity_map.for_document", return_value=row(status=qd.VOIDED)), \
				mock.patch("quickbooks_connector.core.cancel.remove_qb_transaction") as remove:
			qb_cancel.on_cancel_remove_from_qb(doc)
		remove.assert_not_called()


class TestSetting(unittest.TestCase):
	def test_renamed_setting(self):
		field = frappe.get_meta("Quickbooks Setting").get_field(qd.SETTING)
		self.assertEqual(field.label, "When a document made in ERPNext is deleted or voided in QuickBooks")
		self.assertEqual(field.options.split("\n"), [qd.KEEP, qd.CANCEL])
		self.assertEqual(field.default, qd.KEEP)
		self.assertEqual(qd.action(frappe._dict()), qd.KEEP)

	def test_new_options(self):
		for doctype in ("Sales Invoice", "Purchase Invoice", "Payment Entry", "Journal Entry"):
			options = frappe.get_meta(doctype).get_field("quickbooks_sync_status").options.split("\n")
			self.assertIn("Voided in QuickBooks", options, doctype)
		self.assertIn(qd.VOIDED, frappe.get_meta("QuickBooks Entity Map").get_field("status").options.split("\n"))
		self.assertIn(qd.VOIDED, frappe.get_meta("QuickBooks Sync Issue").get_field("error_type").options.split("\n"))

	def test_patch_copies_the_chosen_value(self):
		from quickbooks_connector.patches import rename_deleted_or_voided_setting as patch

		rows = [frappe._dict(name=patch.DOCTYPE, value=qd.CANCEL), frappe._dict(name="Other", value=None)]
		with mock.patch.object(frappe.db, "has_column", return_value=True), \
				mock.patch.object(frappe.db, "sql", return_value=rows), \
				mock.patch.object(frappe.db, "set_value") as set_value:
			patch.execute()
		set_value.assert_called_once_with(patch.DOCTYPE, patch.DOCTYPE, qd.SETTING, qd.CANCEL,
			update_modified=False)

	def test_patch_does_nothing_on_a_new_site(self):
		from quickbooks_connector.patches import rename_deleted_or_voided_setting as patch

		with mock.patch.object(frappe.db, "has_column", return_value=False), mock.patch.object(frappe.db, "sql") as sql:
			patch.execute()
		sql.assert_not_called()
