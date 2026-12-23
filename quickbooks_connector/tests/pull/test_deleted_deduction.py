# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""G6: a pushed Payment Entry with a deduction, deleted (or voided) in
QuickBooks: the deduction JournalEntry is deleted in QuickBooks too, or a
Sync Issue says to delete it by hand."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.payments import pull as qb_payments

ROWS = [frappe._dict(qbo_entity="Payment", qbo_id="921", link_role="Main"),
	frappe._dict(qbo_entity="JournalEntry", qbo_id="920", link_role="Deduction")]


class TestDeletedDeduction(unittest.TestCase):
	def _cancel(self, api):
		ctx = SimpleNamespace(api=api, note=mock.Mock())
		pe = mock.MagicMock()
		pe.name = "ACC-PAY-1"
		with mock.patch.object(frappe, "get_doc", return_value=pe), \
			mock.patch("quickbooks_connector.core.entity_map.record"), \
			mock.patch("quickbooks_connector.core.entity_map.rows_for_document", return_value=ROWS), \
			mock.patch("quickbooks_connector.core.entity_map.set_status") as status, \
			mock.patch("quickbooks_connector.core.issues.record_failure") as failure:
			getattr(qb_payments, "__cancel_payment_entry")(ctx, qb_payments.PAY_SPECS["Payment"], "ACC-PAY-1",
				{"Id": "921"}, "Deleted")
		pe.cancel.assert_called_once()
		return status, failure

	def test_deduction_journal_deleted_in_quickbooks(self):
		api = mock.Mock()
		api.make_request.side_effect = lambda endpoint, **kw: {"JournalEntry": {"Id": "920", "SyncToken": "2"}} \
			if kw.get("method") != "POST" else {}
		status, failure = self._cancel(api)
		post = [c for c in api.make_request.call_args_list if c.kwargs.get("method") == "POST"][0]
		self.assertEqual(post.kwargs["params"]["operation"], "delete")
		self.assertEqual(post.kwargs["data"], {"Id": "920", "SyncToken": "2"})
		status.assert_called_once_with("JournalEntry", "920", "Cancelled")
		failure.assert_not_called()

	def test_refused_delete_opens_a_sync_issue(self):
		api = mock.Mock()
		api.make_request.side_effect = lambda endpoint, **kw: {"JournalEntry": {"Id": "920", "SyncToken": "2"}} \
			if kw.get("method") != "POST" else (_ for _ in ()).throw(Exception("Business Validation Error"))
		status, failure = self._cancel(api)
		status.assert_not_called()
		self.assertIn("Delete JournalEntry 920 in QuickBooks by hand", failure.call_args[0][1])
		self.assertEqual(failure.call_args.kwargs["reference_name"], "ACC-PAY-1")
