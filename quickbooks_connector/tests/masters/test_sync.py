# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Customer / Supplier / Item sync both ways (qb_master_sync, qb_master_pull,
qb_terms). Everything is mocked: no database writes, QuickBooks is never
called."""

import json
import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.masters import sync_pull as mp
from quickbooks_connector.masters import sync_push as ms
from quickbooks_connector.masters import terms as qb_terms

M = "quickbooks_connector.masters.sync_push"


def party_values(**overrides):
	"""
	erp_values() of a customer, with overrides.

	Returns:
		dict
	"""
	values = {"name": "Bay Gardens", "given": "Ann", "family": "Lee", "email": "ann@bay.test", "phone": "555",
		"bill": {"Line1": "1 Main St", "City": "Austin"}, "ship": {"Line1": "9 Dock Rd", "City": "Austin"},
		"terms": "", "disabled": False, "currency": ""}
	values.update(overrides)
	return values


def qbo_customer(**overrides):
	"""
	A QuickBooks Customer record.

	Returns:
		dict
	"""
	record = {"Id": "58", "SyncToken": "3", "DisplayName": "Bay Gardens", "Active": True,
		"CurrencyRef": {"value": "USD"}, "MetaData": {"LastUpdatedTime": "2026-12-16T10:00:00-08:00"}}
	record.update(overrides)
	return record


def snap(values):
	"""
	A stored snapshot of values.

	Returns:
		str: JSON
	"""
	return json.dumps(ms.normalize(values), sort_keys=True)


class FakeAPI:
	"""Records POSTs; GET returns the given record."""

	def __init__(self, record, entity="Customer"):
		self.record, self.entity, self.posts = record, entity, []
		self.settings = SimpleNamespace(company="US Test Co")

	def make_request(self, path, method="GET", data=None, params=None, **kwargs):
		if method == "POST":
			self.posts.append((path, data))
			return {self.entity: {**self.record, **data, "SyncToken": str(int(self.record["SyncToken"]) + 1)}}
		return {self.entity: self.record}


def customer_doc(**overrides):
	"""
	A Customer stand-in.

	Returns:
		frappe._dict
	"""
	doc = frappe._dict(doctype="Customer", name="Bay Gardens", customer_name="Bay Gardens", quickbooks_id="58",
		customer_type="Company", flags=frappe._dict())
	doc.update(overrides)
	return doc


class Base(unittest.TestCase):
	def setUp(self):
		self.issues = mock.patch("quickbooks_connector.core.issues.record_failure").start()
		self.resolve = mock.patch("quickbooks_connector.core.issues.resolve").start()
		mock.patch("quickbooks_connector.core.settings.get_settings", return_value=SimpleNamespace(is_connected=1,
			get=lambda key, default=None: default)).start()
		mock.patch("quickbooks_connector.core.entity_map.record").start()
		self.set_fp = mock.patch(f"{M}.set_snapshots").start()

	def tearDown(self):
		mock.patch.stopall()

	def push(self, doc, values, record, row, entity="Customer"):
		api = FakeAPI(record, entity)
		with mock.patch(f"{M}.erp_values", return_value=values), \
			mock.patch("quickbooks_connector.core.entity_map.get", return_value=row), \
			mock.patch("quickbooks_connector.core.client.QuickBooksAPI", return_value=api), \
			mock.patch("quickbooks_connector.masters.terms.term_ref", return_value={"value": "3", "name": "Net 30"}), \
			mock.patch.object(ms, "__pull_later", create=True) as later:
			outcome = ms.push(doc)
		return outcome, api, later


class TestPush(Base):
	def test_unchanged_values_send_nothing(self):
		values = party_values()
		row = frappe._dict(erp_snapshot=snap(values), qbo_snapshot=None, origin="ERPNext")
		outcome, api, _later = self.push(customer_doc(), values, qbo_customer(), row)
		self.assertEqual((outcome, api.posts), ("unchanged", []))

	def test_customer_sparse_update_with_ship_address_contact_and_terms(self):
		values = party_values(terms="Net 30")
		record = qbo_customer()
		row = frappe._dict(erp_snapshot=None, qbo_snapshot=snap(ms.qbo_values("Customer", record)), origin="ERPNext")
		outcome, api, _later = self.push(customer_doc(), values, record, row)
		self.assertEqual(outcome, "sent")
		payload = api.posts[0][1]
		self.assertTrue(payload["sparse"])
		self.assertEqual((payload["DisplayName"], payload["CompanyName"], payload["GivenName"], payload["FamilyName"]),
			("Bay Gardens", "Bay Gardens", "Ann", "Lee"))
		self.assertEqual(payload["ShipAddr"], {"Line1": "9 Dock Rd", "City": "Austin"})
		self.assertEqual(payload["SalesTermRef"]["value"], "3")
		self.set_fp.assert_called_once()  # both snapshots stored: the echo is skipped on pull

	def test_only_changed_fields_are_sent(self):
		record = qbo_customer()
		row = frappe._dict(erp_snapshot=snap(party_values()), qbo_snapshot=snap(ms.qbo_values("Customer", record)), origin="ERPNext")
		_outcome, api, _later = self.push(customer_doc(), party_values(phone="556"), record, row)
		payload = api.posts[0][1]
		self.assertEqual(payload["PrimaryPhone"], {"FreeFormNumber": "556"})
		for field in ("DisplayName", "BillAddr", "ShipAddr", "PrimaryEmailAddr", "Active"):
			self.assertNotIn(field, payload)

	def test_vendor_gets_no_ship_address(self):
		values = party_values()
		record = qbo_customer()
		doc = customer_doc(doctype="Supplier", supplier_name="Bay Gardens", supplier_type="Company")
		_outcome, api, _later = self.push(doc, values, record, None, entity="Vendor")
		self.assertNotIn("ShipAddr", api.posts[0][1])
		self.assertIn("BillAddr", api.posts[0][1])

	def test_conflict_won_by_quickbooks_sends_nothing_and_pulls(self):
		record = qbo_customer(DisplayName="Bay Gardens QBO")
		row = frappe._dict(erp_snapshot=snap(party_values(phone="1")), qbo_snapshot=snap({"name": "before"}), origin="QuickBooks")
		outcome, api, later = self.push(customer_doc(), party_values(), record, row)
		self.assertEqual((outcome, api.posts), ("conflict", []))
		later.assert_called_once_with("Customer", "58")
		self.assertEqual(self.issues.call_args.kwargs["error_type"], "Conflict")
		self.assertEqual(self.issues.call_args.kwargs["details"]["quickbooks"]["name"], "Bay Gardens QBO")

	def test_conflict_won_by_erpnext_overwrites_quickbooks(self):
		row = frappe._dict(erp_snapshot=snap(party_values()), qbo_snapshot=snap({"name": "before"}), origin="ERPNext")
		outcome, api, _later = self.push(customer_doc(), party_values(name="Bay Gardens Ltd"), qbo_customer(), row)
		self.assertEqual(outcome, "sent")
		self.assertEqual(api.posts[0][1]["DisplayName"], "Bay Gardens Ltd")
		self.assertIn("ShipAddr", api.posts[0][1])  # the whole ERPNext version, not only the changed name
		self.assertEqual(self.issues.call_args.kwargs["details"]["winner"], "ERPNext")

	def test_duplicate_name_opens_clear_issue(self):
		api = mock.MagicMock()
		api.make_request.side_effect = [{"Customer": qbo_customer()}, frappe.ValidationError("QuickBooks error 6240: Duplicate Name Exists")]
		with mock.patch(f"{M}.erp_values", return_value=party_values(name="Acme Vendor")), \
			mock.patch("quickbooks_connector.core.entity_map.get", return_value=None), \
			mock.patch("quickbooks_connector.core.client.QuickBooksAPI", return_value=api):
			self.assertEqual(ms.push(customer_doc()), "failed")
		message = self.issues.call_args.args[1]
		self.assertIn("already used by another QuickBooks customer, vendor or employee", message)
		self.assertIn("Retry", message)

	def test_name_in_use_error_6000_opens_clear_issue(self):
		api = mock.MagicMock()
		api.make_request.side_effect = [{"Customer": qbo_customer()}, frappe.ValidationError(
			"QuickBooks error 6000: Business Validation Error: This name is being used by another customer, vendor or employee")]
		with mock.patch(f"{M}.erp_values", return_value=party_values(name="ABC")), \
			mock.patch("quickbooks_connector.core.entity_map.get", return_value=None), \
			mock.patch("quickbooks_connector.core.client.QuickBooksAPI", return_value=api):
			ms.push(customer_doc())
		self.assertIn("already used by another QuickBooks customer", self.issues.call_args.args[1])

	def test_currency_change_is_not_supported(self):
		self.push(customer_doc(), party_values(currency="EUR"), qbo_customer(), None)
		self.assertIn("Not supported yet: changing the currency", self.issues.call_args.args[1])

	def test_item_full_update_with_prices(self):
		record = {"Id": "75", "SyncToken": "1", "Name": "HOSE", "Type": "Service", "Active": True}
		values = {"name": "HOSE-2", "description": "Garden hose", "price": 25.0, "cost": 9.5, "disabled": False}
		doc = frappe._dict(doctype="Item", name="HOSE-2", item_code="HOSE-2", quickbooks_id="75", is_purchase_item=1, flags=frappe._dict())
		_outcome, api, _later = self.push(doc, values, record, None, entity="Item")
		payload = api.posts[0][1]
		self.assertEqual((payload["Name"], payload["Type"], payload["UnitPrice"], payload["PurchaseCost"], payload["PurchaseDesc"]),
			("HOSE-2", "Service", 25.0, 9.5, "Garden hose"))


class TestHooks(unittest.TestCase):
	def test_rename_pushes_the_renamed_record(self):
		doc = customer_doc()
		renamed = customer_doc(name="Bay Gardens Ltd")
		with mock.patch.object(ms, "push") as push, mock.patch("frappe.get_doc", return_value=renamed):
			ms.on_master_rename(doc, "after_rename", "Bay Gardens", "Bay Gardens Ltd", False)
		push.assert_called_once_with(renamed)

	def test_merge_is_not_supported(self):
		with mock.patch.object(ms, "push") as push, mock.patch("quickbooks_connector.core.issues.record_failure") as issue:
			ms.on_master_rename(customer_doc(), "after_rename", "A", "B", True)
		push.assert_not_called()
		self.assertIn("Not supported yet: merging", issue.call_args.args[1])

	def test_address_change_queues_each_synced_party(self):
		address = frappe._dict(doctype="Address", flags=frappe._dict(), links=[
			frappe._dict(link_doctype="Customer", link_name="Bay Gardens"),
			frappe._dict(link_doctype="Customer", link_name="Not Synced"),
			frappe._dict(link_doctype="Lead", link_name="L-1")])
		with mock.patch.object(frappe.db, "get_value", side_effect=lambda dt, n, f: "58" if n == "Bay Gardens" else None), \
			mock.patch("quickbooks_connector.core.push_lock.queue") as queue:
			ms.on_linked_change(address)
		self.assertEqual([c.args[:2] for c in queue.call_args_list], [("Customer", "Bay Gardens")])

	def test_address_saved_by_the_pull_is_not_sent(self):
		address = frappe._dict(doctype="Address", flags=frappe._dict(from_quickbooks=True),
			links=[frappe._dict(link_doctype="Customer", link_name="Bay Gardens")])
		with mock.patch("quickbooks_connector.core.push_lock.queue") as queue:
			ms.on_linked_change(address)
		queue.assert_not_called()

	def test_item_price_only_standard_lists(self):
		with mock.patch.object(ms, "price_lists", return_value=("Standard Selling", "Standard Buying")), \
			mock.patch.object(frappe.db, "get_value", return_value="75"), \
			mock.patch("quickbooks_connector.core.push_lock.queue") as queue:
			ms.on_item_price_change(frappe._dict(flags=frappe._dict(), price_list="Wholesale", item_code="HOSE"))
			queue.assert_not_called()
			ms.on_item_price_change(frappe._dict(flags=frappe._dict(), price_list="Standard Selling", item_code="HOSE"))
		self.assertEqual(queue.call_args.args[:2], ("Item", "HOSE"))


class TestPullUpdate(Base):
	def update(self, record, row, doc, erp=None, setting=0):
		mock.patch("quickbooks_connector.core.settings.get_settings", return_value=SimpleNamespace(is_connected=1,
			get=lambda key, default=None: setting if key == "rename_documents_from_quickbooks" else default)).start()
		with mock.patch("quickbooks_connector.core.entity_map.get", return_value=row), \
			mock.patch("frappe.get_doc", return_value=doc), \
			mock.patch.object(ms, "erp_values", return_value=erp or party_values()), \
			mock.patch.object(mp, "__apply", create=True, side_effect=lambda entity, d, r, keys=None, origin=None: d) as apply, \
			mock.patch.object(ms, "push") as push:
			outcome = mp.update_existing("Customer", record, doc.name)
		return outcome, apply, push

	def test_unchanged_in_quickbooks_is_skipped(self):
		record = qbo_customer()
		row = frappe._dict(qbo_snapshot=snap(ms.qbo_values("Customer", record)), erp_snapshot=snap({}), origin="QuickBooks")
		outcome, apply, _push = self.update(record, row, customer_doc())
		self.assertEqual(outcome, "skipped")
		apply.assert_not_called()

	def test_conflict_won_by_erpnext_pushes_instead_of_applying(self):
		row = frappe._dict(qbo_snapshot=snap(ms.qbo_values("Customer", qbo_customer())), erp_snapshot=snap({"name": "old"}), origin="ERPNext")
		outcome, apply, push = self.update(qbo_customer(DisplayName="New"), row, customer_doc())
		self.assertEqual(outcome, "conflict")
		apply.assert_not_called()
		push.assert_called_once()
		self.assertEqual(self.issues.call_args.kwargs["error_type"], "Conflict")

	def test_conflict_won_by_quickbooks_applies(self):
		row = frappe._dict(qbo_snapshot=snap(ms.qbo_values("Customer", qbo_customer())), erp_snapshot=snap({"name": "old"}), origin="QuickBooks")
		outcome, apply, push = self.update(qbo_customer(DisplayName="New"), row, customer_doc())
		self.assertEqual(outcome, "updated")
		self.assertIsNone(apply.call_args.args[3])  # the whole QuickBooks version
		push.assert_not_called()

	def test_no_conflict_when_only_quickbooks_changed(self):
		values = party_values()
		row = frappe._dict(qbo_snapshot=snap(ms.qbo_values("Customer", qbo_customer())), erp_snapshot=snap(values), origin="ERPNext")
		outcome, apply, _push = self.update(qbo_customer(DisplayName="New"), row, customer_doc(), erp=values)
		self.assertEqual(outcome, "updated")
		self.assertEqual(apply.call_args.args[3], ["name"])  # only what changed in QuickBooks
		self.issues.assert_not_called()


class TestPullRename(Base):
	def rename(self, setting, exists=False):
		mock.patch("quickbooks_connector.core.settings.get_settings", return_value=SimpleNamespace(is_connected=1,
			get=lambda key, default=None: setting if key == "rename_documents_from_quickbooks" else default)).start()
		doc = mock.MagicMock(doctype="Customer", flags=frappe._dict())
		doc.name = "Bay Gardens"
		with mock.patch.object(frappe.db, "exists", return_value=exists), \
			mock.patch("frappe.rename_doc", return_value="Bay Gardens Ltd") as rename_doc, \
			mock.patch("frappe.get_doc", return_value=mock.MagicMock(flags=frappe._dict())):
			getattr(mp, "__rename")(doc, "Bay Gardens Ltd", "customer_name", "Bay Gardens")
		return doc, rename_doc

	def test_setting_off_changes_only_the_name_field(self):
		doc, rename_doc = self.rename(0)
		doc.set.assert_called_with("customer_name", "Bay Gardens Ltd")
		rename_doc.assert_not_called()

	def test_setting_on_renames_the_document(self):
		_doc, rename_doc = self.rename(1)
		self.assertEqual(rename_doc.call_args.args, ("Customer", "Bay Gardens", "Bay Gardens Ltd"))

	def test_taken_name_is_a_partial_issue(self):
		_doc, rename_doc = self.rename(1, exists=True)
		rename_doc.assert_not_called()
		self.assertIn("already exists in ERPNext", self.issues.call_args.args[1])


class TestTerms(unittest.TestCase):
	def test_installments_are_not_supported(self):
		rows = [frappe._dict(credit_days=30, due_date_based_on=qb_terms.DAYS_AFTER_INVOICE, invoice_portion=50)] * 2
		with mock.patch("frappe.get_all", return_value=rows), self.assertRaises(qb_terms.NotSupported):
			qb_terms.due_days("50-50")

	def test_existing_term_is_linked_by_name(self):
		api = mock.MagicMock()
		api.make_request.return_value = {"QueryResponse": {"Term": [{"Id": "3", "Name": "Net 30"}]}}
		with mock.patch.object(qb_terms, "due_days", return_value=30):
			self.assertEqual(qb_terms.term_ref(api, "Net 30"), {"value": "3", "name": "Net 30"})
		self.assertEqual(api.make_request.call_count, 1)  # no POST

	def test_date_driven_term_is_not_supported(self):
		api = mock.MagicMock()
		api.make_request.return_value = {"Term": {"Id": "9", "Name": "15th of month", "Type": "DATE_DRIVEN"}}
		with mock.patch.object(frappe.db, "exists", return_value=False), self.assertRaises(qb_terms.NotSupported):
			qb_terms.template_for(api, {"value": "9"})


class TestSnapshots(unittest.TestCase):
	def test_changed_keys(self):
		self.assertEqual(ms.changed_keys(party_values(), party_values(phone="556", terms="Net 30")), ["phone", "terms"])

	def test_first_sync_fills_in_and_never_clears(self):
		keys = mp.first_sync_keys(ms.normalize(ms.qbo_values("Customer", qbo_customer(PrimaryEmailAddr={"Address": "a@b.c"}))))
		self.assertEqual(sorted(keys), ["active", "email", "name"])  # no terms / ship / phone: ERPNext keeps its own

	def test_first_pull_without_snapshot_applies_only_filled_fields(self):
		record = qbo_customer()
		with mock.patch("quickbooks_connector.core.entity_map.get", return_value=frappe._dict(origin="ERPNext")), \
			mock.patch("frappe.get_doc", return_value=customer_doc()), mock.patch.object(ms, "set_snapshots"), \
			mock.patch("quickbooks_connector.core.entity_map.record"), \
			mock.patch.object(mp, "__apply", create=True, side_effect=lambda e, d, r, keys=None, origin=None: d) as apply:
			self.assertEqual(mp.update_existing("Customer", record, "Bay Gardens"), "updated")
		self.assertEqual(sorted(apply.call_args.args[3]), ["active", "name"])

	def test_qbo_values_read_both_address_kinds(self):
		values = ms.qbo_values("Customer", qbo_customer(BillAddr={"Line1": "1", "City": "A", "Id": "7"},
			ShipAddr={"Line1": "2", "City": "B"}, SalesTermRef={"value": "3"}))
		self.assertEqual((values["bill"], values["ship"], values["terms"]), ({"Line1": "1", "City": "A"}, {"Line1": "2", "City": "B"}, "3"))
