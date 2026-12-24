# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""A QuickBooks record pushed from ERPNext is not pulled back as a second
document while its push is still saving the Entity Map link (regression R1:
deduction JournalEntry 773 of PE ACC-PAY-2026-00117 became JE 00061)."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.core import refs as qb_refs


class TestPushedFromErpnext(unittest.TestCase):
	def test_reads_the_document_from_the_private_note(self):
		with mock.patch.object(frappe.db, "exists", side_effect=lambda dt, n: dt == "Payment Entry" and n == "ACC-PAY-1"):
			self.assertEqual(qb_refs.pushed_from_erpnext({"PrivateNote": "ERPNext ACC-PAY-1: deductions of the payment"}),
				("Payment Entry", "ACC-PAY-1"))

	def test_unknown_name_or_other_note_is_not_ours(self):
		with mock.patch.object(frappe.db, "exists", return_value=False):
			self.assertIsNone(qb_refs.pushed_from_erpnext({"PrivateNote": "ERPNext ACC-PAY-404"}))
		self.assertIsNone(qb_refs.pushed_from_erpnext({"PrivateNote": "Paid by phone"}))
		self.assertIsNone(qb_refs.pushed_from_erpnext({}))


class TestPullSkipsPushInProgress(unittest.TestCase):
	def setUp(self):
		self.ctx = SimpleNamespace(note=mock.Mock(), company="US Test Co")

	def test_journal_entry_is_skipped_not_created(self):
		from quickbooks_connector.journals import pull as qb_journal_pull

		record = {"Id": "773", "SyncToken": "0", "PrivateNote": "ERPNext ACC-PAY-1: deductions of the payment", "Line": []}
		with mock.patch("quickbooks_connector.core.entity_map.get", return_value=None), \
			mock.patch.object(qb_journal_pull, "linked", return_value=None), \
			mock.patch.object(qb_refs, "pushed_from_erpnext", return_value=("Payment Entry", "ACC-PAY-1")), \
			mock.patch.object(qb_journal_pull, "build") as build:
			qb_journal_pull.apply_journal(self.ctx, record)
		build.assert_not_called()
		self.assertEqual(self.ctx.note.call_args[0][0], "skipped")
		self.assertIn("ACC-PAY-1", self.ctx.note.call_args[0][3])

	def test_payment_is_skipped_not_created(self):
		from quickbooks_connector.payments import pull as qb_payments

		record = {"Id": "774", "SyncToken": "0", "TotalAmt": 95, "CustomerRef": {"value": "1"}, "Line": [],
			"PrivateNote": "ERPNext ACC-PAY-1"}
		self.ctx.ensure_party = lambda spec, ref: "Cust"
		with mock.patch("quickbooks_connector.core.entity_map.is_own_push", return_value=False), \
			mock.patch.object(qb_payments, "linked_payment", return_value=None), \
			mock.patch.object(qb_payments, "desired_allocations", return_value={}), \
			mock.patch.object(qb_refs, "pushed_from_erpnext", return_value=("Payment Entry", "ACC-PAY-1")), \
			mock.patch.object(qb_payments, "build_payment_entry") as build:
			qb_payments.apply_payment(self.ctx, "Payment", record)
		build.assert_not_called()
		self.assertEqual(self.ctx.note.call_args[0][0], "skipped")


class FakeApi:
	"""Answers a POST with a saved record, or fails."""

	def __init__(self, saved=None, fail=False):
		self.saved, self.fail, self.calls = saved, fail, []

	def make_request(self, endpoint, method=None, data=None, params=None):
		from quickbooks_connector.core import push_registry as qb_push_registry

		# the record is known while the POST is on its way back
		self.calls.append(qb_push_registry.lookup("Payment", {"Id": "0", "DocNumber": data.get("DocNumber")}))
		if self.fail:
			raise Exception("QuickBooks is down")
		return {"Payment": self.saved}


class TestPushRegistry(unittest.TestCase):
	"""Primary echo check: the push registry (Redis), seen by every process
	before the push commits. The PrivateNote is only the secondary check."""

	def setUp(self):
		from quickbooks_connector.core import push_registry as qb_push_registry

		self.registry = qb_push_registry
		self.record = {"Id": "990001", "DocNumber": "REG-TEST-1", "SyncToken": "0"}

	def tearDown(self):
		for kind, value in (("id", "990001"), ("doc", "REG-TEST-1")):
			self.registry.forget(self.registry._key("Payment", kind, value))

	def test_post_registers_the_record_before_and_after_the_call(self):
		api = FakeApi(saved={"Id": "990001"})
		self.registry.post(api, "Payment", {"DocNumber": "REG-TEST-1"}, "Payment Entry", "ACC-PAY-REG")
		self.assertEqual(api.calls, [("Payment Entry", "ACC-PAY-REG")])
		self.assertEqual(self.registry.lookup("Payment", {"Id": "990001"}), ("Payment Entry", "ACC-PAY-REG"))
		self.assertIsNone(frappe.cache.get_value(self.registry._key("Payment", "doc", "REG-TEST-1")))

	def test_failed_post_leaves_nothing(self):
		with self.assertRaises(Exception):
			self.registry.post(FakeApi(fail=True), "Payment", {"DocNumber": "REG-TEST-1"}, "Payment Entry", "ACC-PAY-REG")
		self.assertIsNone(self.registry.lookup("Payment", self.record))

	def test_rollback_removes_the_record(self):
		self.registry.remember("Payment", "990001", "Payment Entry", "ACC-PAY-REG")
		frappe.db.after_rollback.run()
		self.assertIsNone(self.registry.lookup("Payment", self.record))

	def test_edited_memo_is_still_ours(self):
		self.registry.remember("Payment", "990001", "Payment Entry", "ACC-PAY-REG")
		record = {**self.record, "PrivateNote": "Paid by phone (memo edited in QuickBooks)"}
		self.assertEqual(self.registry.pushed_from_erpnext("Payment", record), ("Payment Entry", "ACC-PAY-REG"))

	def test_note_is_the_fallback(self):
		with mock.patch.object(frappe.db, "exists", side_effect=lambda dt, n: dt == "Payment Entry" and n == "ACC-PAY-1"):
			self.assertEqual(self.registry.pushed_from_erpnext("Payment", {**self.record, "PrivateNote": "ERPNext ACC-PAY-1"}),
				("Payment Entry", "ACC-PAY-1"))
		self.assertIsNone(self.registry.pushed_from_erpnext("Payment", {**self.record, "PrivateNote": "Paid by phone"}))


class TestPullSkipsRegisteredPush(unittest.TestCase):
	"""A record a push registered is skipped even when its memo was edited
	in QuickBooks; a record nobody registered is built."""

	def setUp(self):
		from quickbooks_connector.core import push_registry as qb_push_registry

		self.registry = qb_push_registry
		self.ctx = SimpleNamespace(note=mock.Mock(), company="US Test Co", ensure_party=lambda spec, ref: "Cust")

	def tearDown(self):
		for entity in ("Payment", "JournalEntry"):
			self.registry.forget(self.registry._key(entity, "id", "990002"))

	def _journal(self):
		from quickbooks_connector.journals import pull as qb_journal_pull

		record = {"Id": "990002", "SyncToken": "1", "PrivateNote": "edited in QuickBooks", "Line": []}
		with mock.patch("quickbooks_connector.core.entity_map.get", return_value=None), \
			mock.patch.object(qb_journal_pull, "linked", return_value=None), \
			mock.patch.object(qb_journal_pull, "build", side_effect=RuntimeError("built")) as build:
			try:
				qb_journal_pull.apply_journal(self.ctx, record)
			except RuntimeError:
				pass
		return build

	def _payment(self):
		from quickbooks_connector.payments import pull as qb_payments

		record = {"Id": "990002", "SyncToken": "1", "TotalAmt": 95, "CustomerRef": {"value": "1"}, "Line": [],
			"PrivateNote": "edited in QuickBooks"}
		with mock.patch("quickbooks_connector.core.entity_map.is_own_push", return_value=False), \
			mock.patch.object(qb_payments, "linked_payment", return_value=None), \
			mock.patch.object(qb_payments, "desired_allocations", return_value={}), \
			mock.patch.object(qb_payments, "build_payment_entry", side_effect=RuntimeError("built")) as build:
			try:
				qb_payments.apply_payment(self.ctx, "Payment", record)
			except RuntimeError:
				pass
		return build

	def test_journal_with_edited_memo_is_skipped(self):
		self.registry.remember("JournalEntry", "990002", "Payment Entry", "ACC-PAY-REG")
		self._journal().assert_not_called()
		self.assertEqual(self.ctx.note.call_args[0][0], "skipped")

	def test_payment_with_edited_memo_is_skipped(self):
		self.registry.remember("Payment", "990002", "Payment Entry", "ACC-PAY-REG")
		self._payment().assert_not_called()
		self.assertEqual(self.ctx.note.call_args[0][0], "skipped")

	def test_unregistered_records_are_built(self):
		self._journal().assert_called_once()
		self._payment().assert_called_once()


class TestRegistryWithoutRedis(unittest.TestCase):
	"""Redis restarted or down: no error, the Entity Map and the note decide."""

	def test_lookup_and_post_work_when_redis_fails(self):
		from quickbooks_connector.core import push_registry as reg

		broken = mock.Mock(side_effect=ConnectionError("redis down"))
		with mock.patch.object(frappe.cache, "get_value", broken), mock.patch.object(frappe.cache, "set_value", broken), \
			mock.patch.object(frappe.cache, "delete_value", broken), mock.patch.object(frappe, "log_error") as log, \
			mock.patch("quickbooks_connector.core.entity_map.realm_id", return_value="123"):
			self.assertIsNone(reg.lookup("Payment", {"Id": "1", "DocNumber": "X"}))
			saved = reg.post(FakeApi(saved={"Id": "990003"}), "Payment", {"DocNumber": "X"}, "Payment Entry", "PE")
			self.assertEqual(saved["Id"], "990003")
		self.assertEqual(log.call_count, 1)
		frappe.flags.qb_push_registry_logged = False

	def test_keys_expire_after_a_day(self):
		from quickbooks_connector.core import push_registry as reg

		with mock.patch.object(frappe.cache, "set_value") as set_value:
			reg.remember("Payment", "990004", "Payment Entry", "PE")
		self.assertEqual(set_value.call_args.kwargs["expires_in_sec"], 24 * 3600)
