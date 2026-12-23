# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Multi-step pushes (#31): a record created in QuickBooks is saved before
the next step; when that step fails, the retry reuses the record and never
creates it again. QuickBooks is faked; database writes are mocked, except
the Entity Map rollback test, which removes its own rows."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.core import push_state as push_state
from quickbooks_connector.sales import invoice_push as invoice_push
from quickbooks_connector.core import entity_map as qb_entity_map
from quickbooks_connector.payments import push as pp
from quickbooks_connector.payments import refund_push as rp
from quickbooks_connector.tests.payments import test_push as tpp
from quickbooks_connector.tests.payments import test_refunds as trf
from quickbooks_connector.tests.utils import Capture, make_si

M = "quickbooks_connector.payments.push"
TEST_REALM = "TEST-REALM-31"


class StoreAPI:
	"""A tiny QuickBooks: POST creates or updates, GET reads, delete can fail."""

	def __init__(self, fail_post=(), fail_delete=False):
		self.records, self.posts = {}, []
		self.fail_post, self.fail_delete = set(fail_post), fail_delete
		self.next_id = 500

	def make_request(self, endpoint, method="GET", data=None, params=None, missing_ok=False, **kw):
		if method == "GET":
			entity, _sep, qb_id = endpoint.partition("/")
			record = self.records.get((entity, qb_id))
			return {record["_entity"]: record} if record else {}
		op = (params or {}).get("operation")
		if op == "delete":
			if self.fail_delete:
				raise frappe.ValidationError("QuickBooks error 6000: delete refused")
			self.records.pop((endpoint, str(data["Id"])), None)
			return {}
		if endpoint in self.fail_post:
			self.fail_post.discard(endpoint)  # fails once, like a temporary QuickBooks error
			raise frappe.ValidationError(f"QuickBooks error 6000: {endpoint} refused")
		self.posts.append((endpoint, data))  # only what QuickBooks accepted
		entity = {"payment": "Payment", "billpayment": "BillPayment", "journalentry": "JournalEntry",
			"purchase": "Purchase", "deposit": "Deposit", "transfer": "Transfer"}[endpoint]
		qb_id = str(data.get("Id") or self.next_id + 1)
		if not data.get("Id"):
			self.next_id += 1
		record = {**data, "Id": qb_id, "SyncToken": "1", "_entity": entity}
		self.records[(endpoint, qb_id)] = record
		return {entity: record}

	def created(self, endpoint):
		"""Accepted POSTs to endpoint without an Id: records created."""
		return [d for e, d in self.posts if e == endpoint and not d.get("Id")]


class MapRows:
	"""In-memory Entity Map for one Payment Entry: record / for_document / forget."""

	def __init__(self):
		self.rows = {}

	def record(self, doctype, name, entity, qbo, direction, origin=None, status="Linked", realm=None, role=None):
		qbo_id = str(qbo.get("Id") if isinstance(qbo, dict) else qbo)
		self.rows[role or "Main"] = frappe._dict(qbo_entity=entity, qbo_id=qbo_id, status=status,
			origin=origin or "ERPNext", link_role=role or "Main")

	def for_document(self, doctype, name, role="Main"):
		return self.rows.get(role)

	def forget(self, entity, qbo_id, realm=None):
		for role, row in list(self.rows.items()):
			if row.qbo_entity == entity and row.qbo_id == str(qbo_id):
				del self.rows[role]


class Base(tpp.Base):
	def setUp(self):
		super().setUp()
		self.map = MapRows()
		self.own_patches = [mock.patch(f"{M}.qb_entity_map.{target}", side_effect=fn) for target, fn in
			(("record", self.map.record), ("for_document", self.map.for_document), ("forget", self.map.forget))]
		self.own_patches.append(mock.patch(f"{M}.main_row", side_effect=lambda name: self.map.rows.get("Main")))
		for p in self.own_patches:
			p.start()

	def tearDown(self):
		# stop ours first: they patch the same attributes as tpp.Base
		for p in reversed(self.own_patches):
			p.stop()
		super().tearDown()


class TestDeductionJournal(Base):
	def receipt(self):
		# invoice 100, received 95, write-off 5: deduction JournalEntry + Payment
		return tpp.make_pe(paid_amount=95, received_amount=95, total_allocated_amount=100,
			references=[tpp.ref("Sales Invoice", "SINV-1", 100)],
			deductions=[frappe._dict(account="Write Off - UTC", amount=5)])

	def test_payment_fails_delete_fails_retry_reuses_the_journal(self):
		api = StoreAPI(fail_post={"payment"}, fail_delete=True)
		pe = self.receipt()
		with self.assertRaisesRegex(frappe.ValidationError, "payment refused"):
			pp.create(pe, api, self.settings)
		self.assertEqual(self.map.rows["Deduction"].qbo_entity, "JournalEntry")  # saved before the payment
		pp.create(pe, api, self.settings)  # the retry
		self.assertEqual(len(api.created("journalentry")), 1)
		self.assertEqual(len(api.created("payment")), 1)
		payment = api.created("payment")[0]
		self.assertIn(("JournalEntry", self.map.rows["Deduction"].qbo_id),
			[(l["LinkedTxn"][0]["TxnType"], l["LinkedTxn"][0]["TxnId"]) for l in payment["Line"]])

	def test_payment_fails_journal_deleted_and_forgotten(self):
		api = StoreAPI(fail_post={"payment"})
		with self.assertRaises(frappe.ValidationError):
			pp.create(self.receipt(), api, self.settings)
		self.assertNotIn("Deduction", self.map.rows)
		self.assertEqual([k for k in api.records if k[0] == "journalentry"], [])


class TestCashBillPayment(Base):
	def test_link_fails_retry_makes_the_link_only(self):
		pe = tpp.make_pe(payment_type="Pay", party_type="Supplier", party="Supp A", paid_from="Cash - UTC",
			paid_to="Creditors - UTC", received_amount=318, paid_amount=318,
			references=[tpp.ref("Purchase Invoice", "PINV-1", 318)])
		api = StoreAPI(fail_post={"billpayment"})
		with mock.patch("quickbooks_connector.payments.credits._bank_account_id", return_value="35"):
			with self.assertRaisesRegex(frappe.ValidationError, "billpayment refused"):
				pp.create(pe, api, self.settings)
			pp.update_allocations(pe, api, self.settings)  # what push() does when the Main row exists
		self.assertEqual(len(api.created("journalentry")), 1)
		self.assertEqual(len(api.created("billpayment")), 1)
		self.assertEqual(self.map.rows["Advance Link"].qbo_entity, "BillPayment")


class TestRefund(trf.PushBase):
	def setUp(self):
		super().setUp()
		self.map = MapRows()
		for target, fn in (("record", self.map.record), ("for_document", self.map.for_document), ("forget", self.map.forget)):
			p = mock.patch(f"quickbooks_connector.core.entity_map.{target}", side_effect=fn)
			p.start()
			self.addCleanup(p.stop)
		self.mocks["main_row"].side_effect = lambda name: self.map.rows.get("Main")
		self.mocks["_delete_quietly"].side_effect = lambda api, entity, qb_id: False  # the delete fails

	def test_link_fails_retry_makes_the_link_only(self):
		api = StoreAPI(fail_post={"payment"})
		pe = trf.customer_refund()
		with self.assertRaisesRegex(frappe.ValidationError, "payment refused"):
			rp.push_refund(pe, api, self.settings)
		self.assertEqual(self.map.rows["Main"].qbo_entity, "Purchase")  # the Check is kept for the retry
		result = rp.push_refund(pe, api, self.settings)
		self.assertEqual(len(api.created("purchase")), 1)
		self.assertEqual(len(api.created("payment")), 1)
		self.assertEqual(result["entity"], "Payment")
		self.assertEqual(self.map.rows["Credit Link"].qbo_entity, "Payment")

	def test_refund_pulled_from_quickbooks_gets_no_new_link(self):
		self.map.rows["Main"] = frappe._dict(qbo_entity="Purchase", qbo_id="77", status="Linked", origin="QuickBooks",
			link_role="Main")
		api = StoreAPI()
		result = rp.push_refund(trf.customer_refund(), api, self.settings)
		self.assertEqual(result["status"], "skipped")
		self.assertEqual(api.posts, [])


class TestInvoice(unittest.TestCase):
	def test_id_saved_before_the_tax_override_and_retry_updates(self):
		si = make_si(20)
		with Capture() as cap, mock.patch("quickbooks_connector.sales.invoice_push._complete_us_ast_override",
				side_effect=frappe.ValidationError("override refused")):
			with self.assertRaises(frappe.ValidationError):
				invoice_push.create_qb_invoice_from_sales_invoice(si)
			self.assertEqual(cap.set_values("Sales Invoice", si.name).get("quickbooks_id"), "100")
		with Capture() as cap, mock.patch("quickbooks_connector.core.push_state._earlier_push", return_value={"Id": "100", "SyncToken": "3"}):
			si.quickbooks_id = None  # the failed push's db_set was rolled back
			invoice_push.create_qb_invoice_from_sales_invoice(si)
			first = cap.posted("invoice")
		self.assertEqual((first.get("Id"), first.get("SyncToken")), ("100", "3"))

	def test_earlier_push_needs_a_live_own_record(self):
		api = mock.Mock()
		api.make_request.return_value = {}
		with mock.patch.object(frappe.db, "get_value", return_value="100"), \
				mock.patch.object(qb_entity_map, "realm_id", return_value=TEST_REALM):
			self.assertIsNone(push_state._earlier_push(api, "Sales Invoice", "SINV-X", "Invoice"))  # deleted in QuickBooks
		with mock.patch.object(frappe.db, "get_value", return_value=None), \
				mock.patch.object(qb_entity_map, "realm_id", return_value=TEST_REALM):
			self.assertIsNone(push_state._earlier_push(api, "Sales Invoice", "SINV-X", "Invoice"))


class TestEntityMapSurvivesRollback(unittest.TestCase):
	def setUp(self):
		frappe.flags.qb_keep_map_rows = True

	def tearDown(self):
		frappe.flags.qb_keep_map_rows = False
		frappe.db.rollback()
		for name in frappe.get_all(qb_entity_map.DOCTYPE, filters={"realm_id": TEST_REALM}, pluck="name"):
			frappe.delete_doc(qb_entity_map.DOCTYPE, name, force=True, ignore_permissions=True)
		frappe.db.commit()

	def rows(self):
		return frappe.get_all(qb_entity_map.DOCTYPE, filters={"realm_id": TEST_REALM},
			fields=["qbo_entity", "qbo_id", "reference_name", "link_role"])

	def test_push_row_is_written_again_after_rollback(self):
		qb_entity_map.record("Payment Entry", "PE-T31", "JournalEntry", {"Id": "9001", "SyncToken": "0"}, "Push",
			origin="ERPNext", realm=TEST_REALM, role="Main")
		frappe.db.rollback()
		self.assertEqual([(r.qbo_entity, r.qbo_id, r.reference_name) for r in self.rows()],
			[("JournalEntry", "9001", "PE-T31")])

	def test_pull_row_is_not_kept(self):
		qb_entity_map.record("Payment Entry", "PE-T31", "Payment", {"Id": "9002"}, "Pull", realm=TEST_REALM)
		frappe.db.rollback()
		self.assertEqual(self.rows(), [])

	def test_forgotten_row_is_not_written_again(self):
		qb_entity_map.record("Payment Entry", "PE-T31", "JournalEntry", {"Id": "9003"}, "Push", realm=TEST_REALM,
			role="Deduction")
		qb_entity_map.forget("JournalEntry", "9003", realm=TEST_REALM)
		frappe.db.rollback()
		self.assertEqual(self.rows(), [])


class TestJournalEntry(unittest.TestCase):
	def test_link_fails_retry_updates_the_same_journal(self):
		from quickbooks_connector.journals import push as jp

		rows = MapRows()
		api = StoreAPI()
		je = frappe._dict(name="ACC-JV-T31", posting_date="2026-12-17", user_remark="", amended_from=None, company="C")
		je.set = lambda key, value: je.__setitem__(key, value)
		je.add_comment = mock.Mock()
		link_calls = []

		def link(*args):
			link_calls.append(args)
			if len(link_calls) == 1:
				raise frappe.ValidationError("QuickBooks error 6000: link refused")
			return None

		def post(api_, entity, payload, doctype, name, params=None):
			return api.make_request("journalentry", method="POST", data=payload, params=params)["JournalEntry"]

		with mock.patch.object(jp, "_" + "_currency", return_value=(None, 1), create=True), \
				mock.patch.object(jp, "_" + "_lines", return_value=[{"Amount": 10}], create=True), \
				mock.patch.object(jp, "_" + "_sync_reference_link", side_effect=link, create=True), \
				mock.patch.object(jp, "_" + "_log", create=True), \
				mock.patch.object(jp.qb_push_registry, "post", side_effect=post), \
				mock.patch.object(jp.qb_entity_map, "record", side_effect=rows.record), \
				mock.patch.object(jp.qb_entity_map, "for_document", side_effect=rows.for_document), \
				mock.patch.object(frappe.db, "set_value"), \
				mock.patch("quickbooks_connector.pull.deleted.after_push"), \
				mock.patch("quickbooks_connector.core.refs.doc_number", return_value="JV-T31"), \
				mock.patch("quickbooks_connector.core.refs.private_note", return_value="ERPNext ACC-JV-T31"):
			push_journal = getattr(jp, "_" + "_push_journal")
			with self.assertRaisesRegex(frappe.ValidationError, "link refused"):
				push_journal(je, api, SimpleNamespace())
			push_journal(je, api, SimpleNamespace())
		self.assertEqual(len(api.created("journalentry")), 1)
		updates = [d for e, d in api.posts if e == "journalentry" and d.get("Id")]
		self.assertEqual([u["Id"] for u in updates], [rows.rows["Main"].qbo_id])
