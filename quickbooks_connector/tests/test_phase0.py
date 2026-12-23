"""Phase 0 bug-fix tests (docs/TWO_WAY_SYNC_PLAN.md §1.5). QuickBooks is mocked."""

import pathlib
import re
import unittest

from quickbooks_connector.core.constants import MINOR_VERSION

PACKAGE = pathlib.Path(__file__).resolve().parents[1]


class TestMinorVersion(unittest.TestCase):
	def test_constant_is_75(self):
		self.assertEqual(MINOR_VERSION, 75)

	def test_no_hard_coded_minorversion(self):
		pattern = re.compile(r"""minorversion["']?\s*[:=]\s*["']?\d""")
		offenders = []
		for path in PACKAGE.glob("*.py"):
			for no, line in enumerate(path.read_text().splitlines(), 1):
				if pattern.search(line):
					offenders.append(f"{path.name}:{no}: {line.strip()}")
		self.assertEqual(offenders, [], "use qb_constants.MINOR_VERSION")


class TestLogActionDoesNotCommit(unittest.TestCase):
	"""P0-2: log_action() must not commit the caller's transaction, and its
	entries must survive a rollback of that transaction."""

	ACTION = "Phase0 log test"

	def tearDown(self):
		import frappe

		frappe.db.delete("Quickbooks Sync Log", {"action": ["like", f"{self.ACTION}%"]})
		frappe.db.commit()

	def test_no_commit(self):
		from unittest import mock

		import frappe

		from quickbooks_connector.core.sync_log import log_action

		with mock.patch.object(frappe.db, "commit") as commit:
			log_action(f"{self.ACTION} no commit", {"x": 1})
		commit.assert_not_called()
		frappe.db.rollback()

	def test_kept_on_commit_once(self):
		import frappe

		from quickbooks_connector.core.sync_log import log_action

		log_action(f"{self.ACTION} commit", {"x": 1})
		frappe.db.commit()
		frappe.db.rollback()  # a later rollback must not write it a second time
		self.assertEqual(frappe.db.count("Quickbooks Sync Log", {"action": f"{self.ACTION} commit"}), 1)

	def test_survives_rollback_but_caller_work_does_not(self):
		import frappe

		from quickbooks_connector.core.sync_log import log_action

		frappe.db.commit()
		# caller work in the same transaction
		frappe.get_doc({"doctype": "Quickbooks Sync Log", "action": f"{self.ACTION} caller work"}).insert(
			ignore_permissions=True
		)
		log_action(f"{self.ACTION} failed", {"x": 1}, status="Failed")
		log_action(f"{self.ACTION} second", {"x": 2})
		frappe.db.rollback()

		self.assertEqual(frappe.db.count("Quickbooks Sync Log", {"action": f"{self.ACTION} failed"}), 1)
		self.assertEqual(frappe.db.count("Quickbooks Sync Log", {"action": f"{self.ACTION} second"}), 1)
		self.assertEqual(frappe.db.count("Quickbooks Sync Log", {"action": f"{self.ACTION} caller work"}), 0)


class TestAmendSyncOnSubmit(unittest.TestCase):
	"""P0-3: an amended invoice syncs on submit. The old after_insert hook
	never ran because an amended document is a draft when inserted."""

	def _run(self, hooks_module, handler, doc, original_qb_id, auto=0):
		from types import SimpleNamespace
		from unittest import mock

		import frappe

		calls = {}

		def recorder(name):
			def fn(*args, **kwargs):
				calls.setdefault(name, []).append(args)
				return {"success": True}

			return fn

		settings = SimpleNamespace(auto_sync_sales_invoice=auto, auto_sync_purchase_invoice=auto)
		with mock.patch.object(frappe, "db", mock.MagicMock()), \
			mock.patch(f"{hooks_module}.get_settings", return_value=settings), \
			mock.patch(f"{hooks_module}.create_qb_invoice_from_sales_invoice", recorder("create_invoice"), create=True), \
			mock.patch(f"{hooks_module}.create_qb_bill_from_purchase_invoice", recorder("create_bill"), create=True), \
			mock.patch("quickbooks_connector.sales.manual.manual_amend_invoice", recorder("amend_invoice")), \
			mock.patch("quickbooks_connector.sales.manual.manual_create_credit_memo", recorder("credit_memo")), \
			mock.patch("quickbooks_connector.purchases.manual.manual_amend_bill", recorder("amend_bill")), \
			mock.patch("quickbooks_connector.purchases.manual.manual_create_vendor_credit", recorder("vendor_credit")):
			frappe.db.get_value.return_value = original_qb_id
			handler(doc)
			set_value = frappe.db.set_value
		return calls, set_value

	def _si(self, **kw):
		import frappe

		return frappe._dict(name="SINV-1-1", amended_from="SINV-1", is_return=0, quickbooks_id=None, **kw)

	def test_amended_invoice_updates_quickbooks_even_with_auto_off(self):
		from quickbooks_connector.sales import invoice_hooks as h

		calls, _ = self._run(h.__name__, h.on_sales_invoice_submit, self._si(), "146", auto=0)
		self.assertEqual(list(calls), ["amend_invoice"])

	def test_amended_return_creates_new_credit_memo(self):
		from quickbooks_connector.sales import invoice_hooks as h

		doc = self._si()
		doc.is_return = 1
		calls, _ = self._run(h.__name__, h.on_sales_invoice_submit, doc, "147")
		self.assertEqual(list(calls), ["credit_memo"])

	def test_amendment_of_unsynced_invoice_follows_auto_setting(self):
		from quickbooks_connector.sales import invoice_hooks as h

		calls, _ = self._run(h.__name__, h.on_sales_invoice_submit, self._si(), None, auto=0)
		self.assertEqual(calls, {})
		calls, _ = self._run(h.__name__, h.on_sales_invoice_submit, self._si(), None, auto=1)
		self.assertEqual(list(calls), ["create_invoice"])

	def test_failed_amend_marks_error(self):
		from unittest import mock

		import frappe

		from quickbooks_connector.sales import invoice_hooks as h

		with mock.patch("quickbooks_connector.sales.manual.manual_amend_invoice", return_value={"success": False, "error": "boom"}), \
			mock.patch.object(frappe, "db", mock.MagicMock()), mock.patch.object(frappe, "log_error"):
			frappe.db.get_value.return_value = "146"
			h.on_sales_invoice_submit(self._si())
			args = frappe.db.set_value.call_args[0]
		self.assertEqual(args[2], {"quickbooks_sync_status": "Error", "quickbooks_sync_error": "boom"})

	def test_amended_bill_and_debit_note(self):
		import frappe

		from quickbooks_connector.purchases import invoice_hooks as h

		bill = frappe._dict(name="PINV-1-1", amended_from="PINV-1", is_return=0)
		calls, _ = self._run(h.__name__, h.on_purchase_invoice_submit, bill, "148")
		self.assertEqual(list(calls), ["amend_bill"])
		bill.is_return = 1
		calls, _ = self._run(h.__name__, h.on_purchase_invoice_submit, bill, "149")
		self.assertEqual(list(calls), ["vendor_credit"])

	def test_after_insert_amend_hooks_removed(self):
		from quickbooks_connector import hooks

		for doctype in ("Sales Invoice", "Purchase Invoice"):
			self.assertNotIn("after_insert", hooks.doc_events[doctype])


class FakeRemoveAPI:
	"""Records QuickBooks calls made while removing a transaction."""

	def __init__(self, fail_get=False):
		self.calls = []
		self.fail_get = fail_get

	def make_request(self, endpoint, method="GET", data=None, params=None, **kwargs):
		self.calls.append((method, endpoint, data, dict(params or {})))
		if method == "GET":
			if self.fail_get:
				import frappe

				frappe.throw("QuickBooks error 610: Object Not Found")
			entity = endpoint.split("/")[0]
			name = {"invoice": "Invoice", "creditmemo": "CreditMemo", "bill": "Bill", "vendorcredit": "VendorCredit"}[entity]
			return {name: {"Id": endpoint.split("/")[1], "SyncToken": "3", "DocNumber": "ACC-1",
				"TotalAmt": 10.0, "CurrencyRef": {"value": "USD"}, "TxnDate": "2026-12-01"}}
		return {}


class TestCancelRemovesRightEntity(unittest.TestCase):
	"""P0-4: cancelling a credit note / debit note removes the CreditMemo /
	VendorCredit (it used to GET invoice/<id> or bill/<id> and do nothing)."""

	def _cancel(self, doc, fake=None):
		from types import SimpleNamespace
		from unittest import mock

		import frappe

		from quickbooks_connector import api
		from quickbooks_connector.core import cancel as qb_cancel

		fake = fake or FakeRemoveAPI()
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=SimpleNamespace(is_connected=1)), \
			mock.patch("quickbooks_connector.core.client.QuickBooksAPI", return_value=fake), \
			mock.patch("quickbooks_connector.core.sync_log.log_action") as log, mock.patch.object(api.qb_entity_map, "set_status"), \
			mock.patch.object(api.qb_issues, "record_failure"), mock.patch.object(api.qb_issues, "resolve"), \
			mock.patch.object(frappe, "db", mock.MagicMock()), mock.patch.object(frappe, "log_error"):
			qb_cancel.on_cancel_remove_from_qb(doc)
			set_value = frappe.db.set_value.call_args
		self.log_calls = log.call_args_list
		return fake.calls, set_value

	def _doc(self, doctype, is_return=0, entity=None):
		return _CommentDoc(doctype=doctype, name="DOC-1", quickbooks_id="147", is_return=is_return, quickbooks_entity=entity)

	def test_credit_note_deletes_credit_memo(self):
		calls, set_value = self._cancel(self._doc("Sales Invoice", is_return=1, entity="CreditMemo"))
		self.assertEqual(calls[0][:2], ("GET", "creditmemo/147"))
		self.assertEqual(calls[1][:2], ("POST", "creditmemo"))
		self.assertEqual(calls[1][3]["operation"], "delete")
		self.assertEqual(calls[1][2], {"Id": "147", "SyncToken": "3"})
		self.assertEqual(set_value[0][2]["quickbooks_sync_status"], "Deleted")

	def test_debit_note_deletes_vendor_credit(self):
		calls, _ = self._cancel(self._doc("Purchase Invoice", is_return=1, entity="VendorCredit"))
		self.assertEqual([c[1] for c in calls], ["vendorcredit/147", "vendorcredit"])
		self.assertEqual(calls[1][3]["operation"], "delete")

	def test_invoice_is_voided(self):
		calls, set_value = self._cancel(self._doc("Sales Invoice", entity="Invoice"))
		self.assertEqual([c[1] for c in calls], ["invoice/147", "invoice"])
		self.assertEqual(calls[1][3]["operation"], "void")
		self.assertTrue(calls[1][2]["sparse"])
		self.assertEqual(set_value[0][2]["quickbooks_sync_status"], "Voided")

	def test_entity_falls_back_to_document_type(self):
		from quickbooks_connector.core.cancel import qb_entity_of

		self.assertEqual(qb_entity_of(self._doc("Sales Invoice", is_return=1)), "CreditMemo")
		self.assertEqual(qb_entity_of(self._doc("Sales Invoice")), "Invoice")
		self.assertEqual(qb_entity_of(self._doc("Purchase Invoice", is_return=1)), "VendorCredit")
		self.assertEqual(qb_entity_of(self._doc("Purchase Invoice")), "Bill")

	def test_failure_never_blocks_cancel(self):
		calls, set_value = self._cancel(self._doc("Sales Invoice", is_return=1), FakeRemoveAPI(fail_get=True))
		self.assertEqual(len(calls), 1)
		self.assertEqual(set_value[0][2], "quickbooks_sync_error")
		self.assertIn("610", set_value[0][3])

	def test_not_synced_makes_no_call(self):
		doc = self._doc("Sales Invoice")
		doc["quickbooks_id"] = None
		calls, _ = self._cancel(doc)
		self.assertEqual(calls, [])

	def test_push_records_entity(self):
		from quickbooks_connector.purchases import manual as purchase_manual
		from quickbooks_connector.sales import manual as sales_manual
		from quickbooks_connector.tests.utils import Capture, make_pi, make_return, make_si

		si = make_return(make_si())
		cap = Capture()
		cap.docs[("Sales Invoice", si.name)] = si
		with cap:
			sales_manual.manual_create_credit_memo(si.name)
			self.assertEqual(cap.set_values("Sales Invoice", si.name).get("quickbooks_entity"), "CreditMemo")
		pi = make_return(make_pi())
		cap = Capture()
		cap.docs[("Purchase Invoice", pi.name)] = pi
		with cap:
			purchase_manual.manual_create_vendor_credit(pi.name)
			self.assertEqual(cap.set_values("Purchase Invoice", pi.name).get("quickbooks_entity"), "VendorCredit")


class TestCategoryItemsSkipped(unittest.TestCase):
	"""P0-5: QuickBooks Category items are not imported as ERPNext Items."""

	def test_category_skipped_without_db_writes(self):
		from unittest import mock

		import frappe

		from quickbooks_connector.masters import item_pull as item_pull

		with mock.patch("quickbooks_connector.core.settings.get_settings") as settings, \
			mock.patch.object(frappe, "get_doc") as get_doc, mock.patch.object(frappe, "db", mock.MagicMock()):
			result = item_pull.create_or_update_item({"Id": "30", "Name": "Garden Supplies", "Type": "Category"})
		self.assertEqual(result, "skipped")
		get_doc.assert_not_called()
		settings.assert_not_called()

	def test_service_item_still_processed(self):
		from unittest import mock

		import frappe

		from quickbooks_connector.masters import item_pull as item_pull

		with mock.patch("quickbooks_connector.core.settings.get_settings"), mock.patch.object(frappe, "get_doc") as get_doc, \
			mock.patch.object(frappe, "db", mock.MagicMock()), \
			mock.patch("quickbooks_connector.masters.ensure.find_unlinked", return_value=None):
			frappe.db.get_value.return_value = None
			item_pull.create_or_update_item({"Id": "31", "Name": "Pruning", "Type": "Service"})
		self.assertTrue(get_doc.called)


def _response(status, body):
	import json as _json

	import requests

	r = requests.Response()
	r.status_code = status
	r._content = _json.dumps(body).encode()
	return r


class TestBillRemovalAndFaultIn200(unittest.TestCase):
	"""P0-6: QuickBooks rejects "void" on a Bill with a Fault inside an HTTP
	200, so cancelled bills were marked Voided but stayed active."""

	BILL_VOID_FAULT = {"Fault": {"Error": [{
		"Message": "An application error has occurred while processing your request",
		"Detail": "System Failure Error: java.lang.UnsupportedOperationException",
		"code": "10000"}], "type": "SystemFault"}}

	def _client(self):
		from quickbooks_connector.core import client as core_client
		from quickbooks_connector.tests.utils import make_settings

		client = core_client.QuickBooksAPI.__new__(core_client.QuickBooksAPI)
		client.settings = make_settings(environment="Sandbox", api_endpoint_sandbox=None)
		client.max_retries, client.timeout = 0, 1
		return client

	def test_fault_in_http_200_raises(self):
		from unittest import mock

		import frappe

		from quickbooks_connector import api

		with mock.patch("quickbooks_connector.core.oauth.get_valid_access_token", return_value="t"), \
			mock.patch.object(api.requests, "request", return_value=_response(200, self.BILL_VOID_FAULT)), \
			mock.patch.object(frappe, "log_error"):
			with self.assertRaises(frappe.ValidationError) as ctx:
				self._client().make_request("bill", method="POST", data={}, params={"operation": "void"})
		self.assertTrue(str(ctx.exception).startswith("QuickBooks error 10000"))

	def test_normal_200_still_returned(self):
		from unittest import mock

		from quickbooks_connector import api

		with mock.patch("quickbooks_connector.core.oauth.get_valid_access_token", return_value="t"), \
			mock.patch.object(api.requests, "request", return_value=_response(200, {"Bill": {"Id": "1"}})):
			self.assertEqual(self._client().make_request("bill/1"), {"Bill": {"Id": "1"}})

	def test_bill_cancel_deletes(self):
		calls, set_value = TestCancelRemovesRightEntity()._cancel(
			TestCancelRemovesRightEntity()._doc("Purchase Invoice", entity="Bill")
		)
		self.assertEqual([c[1] for c in calls], ["bill/147", "bill"])
		self.assertEqual(calls[1][3]["operation"], "delete")
		self.assertNotIn("sparse", calls[1][2])
		self.assertEqual(set_value[0][2]["quickbooks_sync_status"], "Deleted")

	def test_amend_of_deleted_bill_creates_new_bill(self):
		from unittest import mock

		import frappe

		from quickbooks_connector import api
		from quickbooks_connector.purchases import manual as purchase_manual
		from quickbooks_connector.tests.utils import make_pi

		pi = make_pi(name="PINV-1-1", amended_from="PINV-1")
		not_found = _response(400, {"Fault": {"Error": [{"Message": "Object Not Found", "code": "610"}]}})
		with mock.patch("quickbooks_connector.core.settings.get_settings"), mock.patch("quickbooks_connector.core.oauth.get_valid_access_token"), \
			mock.patch("quickbooks_connector.core.client.QuickBooksAPI", return_value=self._client()), \
			mock.patch.object(api.requests, "request", return_value=not_found), mock.patch.object(frappe, "log_error") as log, \
			mock.patch("quickbooks_connector.purchases.bill_push.create_qb_bill_from_purchase_invoice", return_value={"qb_bill_id": "180"}) as create, \
			mock.patch.object(frappe, "get_doc", return_value=pi), mock.patch.object(frappe, "db", mock.MagicMock()):
			frappe.db.get_value.return_value = "148"
			result = purchase_manual.manual_amend_bill(pi.name)
		create.assert_called_once_with(pi)
		# a deleted bill is expected, not an error
		self.assertNotIn("QuickBooks HTTP Error", [c.args[0] for c in log.call_args_list])
		self.assertTrue(result["success"])
		self.assertEqual(result["qb_bill_id"], "180")

	def test_amend_with_other_error_does_not_create(self):
		from unittest import mock

		import frappe

		from quickbooks_connector import api
		from quickbooks_connector.purchases import manual as purchase_manual
		from quickbooks_connector.tests.utils import make_pi

		pi = make_pi(name="PINV-1-1", amended_from="PINV-1")
		auth = _response(401, {"Fault": {"Error": [{"Message": "AuthenticationFailed", "code": "3200"}]}})
		with mock.patch("quickbooks_connector.core.settings.get_settings"), mock.patch("quickbooks_connector.core.oauth.get_valid_access_token"), \
			mock.patch("quickbooks_connector.core.client.QuickBooksAPI", return_value=self._client()), \
			mock.patch.object(api.requests, "request", return_value=auth), mock.patch.object(frappe, "log_error"), \
			mock.patch("quickbooks_connector.purchases.bill_push.create_qb_bill_from_purchase_invoice") as create, \
			mock.patch.object(frappe, "get_doc", return_value=pi), mock.patch.object(frappe, "db", mock.MagicMock()):
			frappe.db.get_value.return_value = "148"
			result = purchase_manual.manual_amend_bill(pi.name)
		create.assert_not_called()
		self.assertFalse(result["success"])
		self.assertIn("3200", result["error"])


class _Doc(dict):
	"""Minimal Document stand-in: attribute access, get() and set()."""

	__getattr__ = dict.get

	def set(self, key, value):
		self[key] = value


class TestAmendmentClearsCopiedFields(unittest.TestCase):
	"""A server-side frappe.copy_doc() copies no_copy fields; the amendment
	must not reuse the original's QuickBooks id (sandbox E5 finding)."""

	def test_copied_bill_id_cleared_before_sync(self):
		from unittest import mock

		import frappe

		from quickbooks_connector.purchases import invoice_hooks as h

		doc = _Doc(doctype="Purchase Invoice", name="PINV-1-1", amended_from="PINV-1", is_return=0,
			quickbooks_id="180", quickbooks_entity="Bill", quickbooks_sync_status="Deleted")
		seen = {}

		def amend(name):
			seen["id_at_amend"] = doc.quickbooks_id
			return {"success": True}

		with mock.patch.object(frappe, "db", mock.MagicMock()), \
			mock.patch("quickbooks_connector.purchases.manual.manual_amend_bill", side_effect=amend):
			frappe.db.get_value.return_value = "180"
			h.on_purchase_invoice_submit(doc)
			cleared = frappe.db.set_value.call_args_list[0][0]
		self.assertIsNone(seen["id_at_amend"])
		self.assertEqual(cleared[0:2], ("Purchase Invoice", "PINV-1-1"))
		self.assertIsNone(cleared[2]["quickbooks_id"])

	def test_clean_amendment_writes_nothing_extra(self):
		from unittest import mock

		import frappe

		from quickbooks_connector.sales import invoice_hooks as h

		doc = _Doc(doctype="Sales Invoice", name="SINV-1-1", amended_from="SINV-1", is_return=0)
		with mock.patch.object(frappe, "db", mock.MagicMock()), \
			mock.patch("quickbooks_connector.sales.manual.manual_amend_invoice", return_value={"success": True}):
			frappe.db.get_value.return_value = "177"
			h.on_sales_invoice_submit(doc)
			frappe.db.set_value.assert_not_called()



class _CommentDoc(dict):
	"""Document stand-in that records add_comment() calls."""

	__getattr__ = dict.get

	def add_comment(self, comment_type, text):
		self.setdefault("comments", []).append((comment_type, text))


class TestDeleteKeepsARecord(unittest.TestCase):
	"""Before a CreditMemo / VendorCredit / Bill is deleted in QuickBooks, a
	Comment on the ERPNext document and a Sync Log entry keep its id,
	DocNumber and amount."""

	def _run(self, doctype, entity, is_return):
		case = TestCancelRemovesRightEntity()
		doc = case._doc(doctype, is_return=is_return, entity=entity)
		calls, _ = case._cancel(doc)
		return doc, case.log_calls, calls

	def test_credit_memo_comment_and_log(self):
		doc, logs, calls = self._run("Sales Invoice", "CreditMemo", 1)
		self.assertEqual(len(doc.comments), 1)
		kind, text = doc.comments[0]
		self.assertEqual(kind, "Comment")
		for part in ("CreditMemo 147", "DocNumber ACC-1", "10.0 USD"):
			self.assertIn(part, text)
		first = logs[0]
		self.assertEqual(first[0][0], "QuickBooks CreditMemo deleted (ERPNext Sales Invoice cancelled)")
		self.assertEqual(first[0][1]["qb_id"], "147")
		self.assertEqual(first[0][1]["doc_number"], "ACC-1")
		self.assertEqual(first[0][1]["amount"], 10.0)

	def test_recorded_before_the_delete_call(self):
		order = []
		case = TestCancelRemovesRightEntity()
		doc = case._doc("Purchase Invoice", entity="Bill")
		doc.add_comment = lambda *a: order.append("comment")
		fake = FakeRemoveAPI()
		original = fake.make_request

		def make_request(endpoint, method="GET", **kw):
			if method == "POST":
				order.append("delete")
			return original(endpoint, method, **kw)

		fake.make_request = make_request
		case._cancel(doc, fake)
		self.assertEqual(order, ["comment", "delete"])

	def test_void_adds_no_delete_comment(self):
		doc, logs, _ = self._run("Sales Invoice", "Invoice", 0)
		self.assertFalse(doc.get("comments"))
		self.assertNotIn("deleted", logs[0][0][0])


class TestCheckCancelledBills(unittest.TestCase):
	"""bench execute quickbooks_connector.patches.check_cancelled_bills.run"""

	def test_reports_active_and_removed_without_writes(self):
		from unittest import mock

		import frappe

		from quickbooks_connector.patches import check_cancelled_bills as check

		docs = [
			frappe._dict(name="PINV-1", quickbooks_id="148", entity="Bill", quickbooks_sync_status="Voided"),
			frappe._dict(name="SINV-RET-1", quickbooks_id="147", entity="CreditMemo", quickbooks_sync_status="Synced"),
		]
		responses = {
			"148": _response(200, {"Bill": {"Id": "148", "DocNumber": "PINV-1", "TotalAmt": 106.25, "Balance": 106.25}}),
			"147": _response(400, {"Fault": {"Error": [{"code": "610", "Message": "Object Not Found"}]}}),
		}
		from quickbooks_connector import api

		client = TestBillRemovalAndFaultIn200()._client()
		with mock.patch.object(check, "candidates", return_value=docs), \
			mock.patch.object(check, "QuickBooksAPI", return_value=client), mock.patch("quickbooks_connector.core.oauth.get_valid_access_token"), \
			mock.patch.object(api.requests, "request", side_effect=lambda method, url, **k: responses[url.split("/")[-1]]) as get, \
			mock.patch.object(frappe, "db", mock.MagicMock()) as db, mock.patch("builtins.print"):
			result = check.run()
		self.assertEqual(result, {"checked": 2, "still_active": 1, "removed": 1, "errors": 0})
		self.assertEqual(get.call_count, 2)
		db.set_value.assert_not_called()
		db.commit.assert_not_called()


class TestDuplicateAndAmendLeaveQuickBooksFieldsEmpty(unittest.TestCase):
	"""Duplicate respects no_copy. Amend copies no_copy fields in Frappe
	(create_new.js), so before_insert clears them on amendments."""

	VALUES = {
		"Sales Invoice": {"quickbooks_id": "177", "quickbooks_entity": "Invoice", "quickbooks_sync_token": "3", "quickbooks_doc_number": "SINV-1",
			"quickbooks_sync_status": "Synced", "quickbooks_sync_error": "x", "quickbooks_last_sync": "2026-12-01 10:00:00"},
		"Purchase Invoice": {"quickbooks_id": "180", "quickbooks_entity": "Bill", "quickbooks_sync_token": "2", "quickbooks_doc_number": "PINV-1",
			"quickbooks_sync_status": "Deleted", "quickbooks_sync_error": "x", "quickbooks_last_sync": "2026-12-01 10:00:00"},
		"Payment Entry": {"quickbooks_payment_id": "150", "quickbooks_bill_payment_id": "152",
			"quickbooks_sync_status": "Synced", "quickbooks_sync_timestamp": "2026-12-01 10:00:00",
			"quickbooks_section": None, "quickbooks_entity": "Payment", "quickbooks_journal_id": "151",
			"quickbooks_doc_number": "PAY-1", "quickbooks_sync_token": "4", "quickbooks_sync_error": "x",
			"quickbooks_id": "153"},
	}

	def _synced(self, doctype):
		import frappe

		doc = frappe.new_doc(doctype)
		doc.update(self.VALUES[doctype])
		doc.docstatus = 2
		doc.name = f"TEST-{doctype}"
		return doc

	def test_every_quickbooks_field_is_no_copy(self):
		import frappe

		from quickbooks_connector.core.doc_hooks import quickbooks_fields

		for doctype, values in self.VALUES.items():
			meta = frappe.get_meta(doctype)
			fields = quickbooks_fields(frappe.new_doc(doctype))
			self.assertEqual(set(fields), set(values), doctype)
			for f in fields:
				self.assertEqual(meta.get_field(f).no_copy, 1, f"{doctype}.{f}")

	def test_duplicate(self):
		import frappe

		for doctype in self.VALUES:
			copy = frappe.copy_doc(self._synced(doctype), ignore_no_copy=False)
			for f in self.VALUES[doctype]:
				self.assertFalse(copy.get(f), f"{doctype}.{f}")

	def test_amend(self):
		import frappe

		for doctype in self.VALUES:
			original = self._synced(doctype)
			# what the Amend button does: copy everything, set amended_from
			amended = frappe.copy_doc(original, ignore_no_copy=True)
			amended.amended_from = original.name
			self.assertEqual(amended.get(next(iter(self.VALUES[doctype]))), next(iter(self.VALUES[doctype].values())))
			amended.run_method("before_insert")
			for f in self.VALUES[doctype]:
				self.assertFalse(amended.get(f), f"{doctype}.{f}")

	def test_pull_amendment_keeps_fields(self):
		import frappe

		from quickbooks_connector.core.doc_hooks import clear_quickbooks_fields_on_amend

		amended = frappe.copy_doc(self._synced("Sales Invoice"))
		amended.amended_from = "TEST-Sales Invoice"
		amended.flags.from_quickbooks = True
		clear_quickbooks_fields_on_amend(amended)
		self.assertEqual(amended.quickbooks_id, "177")

	def test_new_document_untouched(self):
		import frappe

		from quickbooks_connector.core.doc_hooks import clear_quickbooks_fields_on_amend

		doc = frappe.new_doc("Sales Invoice")
		doc.quickbooks_id = "999"  # e.g. set on purpose by a pull
		clear_quickbooks_fields_on_amend(doc)
		self.assertEqual(doc.quickbooks_id, "999")


def tearDownModule():
	from quickbooks_connector.tests.utils import reset_controllers

	reset_controllers()
