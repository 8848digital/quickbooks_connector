"""QuickBooks Entity Map. Uses the site database with a test realm that is
removed afterwards; QuickBooks is never called."""

import unittest
from unittest import mock

import frappe

from quickbooks_connector.core import entity_map as em

REALM = "TEST-REALM-1"


class TestEntityMap(unittest.TestCase):
	def setUp(self):
		self.patch = mock.patch.object(em, "realm_id", return_value=REALM)
		self.patch.start()

	def tearDown(self):
		self.patch.stop()
		frappe.db.delete(em.DOCTYPE, {"realm_id": REALM})
		frappe.db.commit()

	def rows(self, **filters):
		return frappe.get_all(em.DOCTYPE, filters={"realm_id": REALM, **filters},
			fields=["reference_name", "qbo_entity", "qbo_id", "sync_token", "origin", "status", "last_direction", "qbo_doc_number"])

	def test_record_creates_one_row(self):
		em.record("Sales Invoice", "SINV-T1", "Invoice", {"Id": "901", "SyncToken": "0", "DocNumber": "Q-1"}, "Pull")
		rows = self.rows()
		self.assertEqual(len(rows), 1)
		self.assertEqual((rows[0].origin, rows[0].sync_token, rows[0].qbo_doc_number, rows[0].last_direction),
			("QuickBooks", "0", "Q-1", "Pull"))

	def test_amendment_moves_the_row(self):
		em.record("Sales Invoice", "SINV-T1", "Invoice", {"Id": "901", "SyncToken": "0"}, "Push")
		em.record("Sales Invoice", "SINV-T1-1", "Invoice", {"Id": "901", "SyncToken": "2"}, "Push")
		rows = self.rows()
		self.assertEqual(len(rows), 1)
		self.assertEqual((rows[0].reference_name, rows[0].sync_token, rows[0].origin), ("SINV-T1-1", "2", "ERPNext"))

	def test_same_id_different_entity_are_separate(self):
		em.record("Customer", "Cust", "Customer", "5", "Pull")
		em.record("Item", "Thing", "Item", "5", "Pull")
		self.assertEqual(len(self.rows()), 2)

	def test_status_and_lookup(self):
		em.record("Purchase Invoice", "PINV-T1", "Bill", {"Id": "77"}, "Push")
		em.set_status("Bill", "77", "Deleted in QuickBooks")
		self.assertEqual(self.rows()[0].status, "Deleted in QuickBooks")
		self.assertEqual(em.get("Bill", "77").reference_name, "PINV-T1")
		self.assertEqual(em.for_document("Purchase Invoice", "PINV-T1").qbo_id, "77")

	def test_record_never_raises(self):
		with mock.patch.object(em, "_record", side_effect=Exception("db down")), mock.patch.object(frappe, "log_error") as log:
			em.record("Sales Invoice", "X", "Invoice", {"Id": "1"}, "Push")
		log.assert_called_once()

	def test_missing_id_ignored(self):
		em.record("Sales Invoice", "X", "Invoice", {"Id": None}, "Push")
		self.assertEqual(self.rows(), [])

	def test_unique_constraint(self):
		em.record("Customer", "Cust", "Customer", "6", "Pull")
		dup = frappe.get_doc({"doctype": em.DOCTYPE, "realm_id": REALM, "qbo_entity": "Customer", "qbo_id": "6",
			"reference_doctype": "Customer", "reference_name": "Other"})
		dup.flags.ignore_links = True
		with self.assertRaises(frappe.UniqueValidationError):
			dup.insert(ignore_permissions=True)
		frappe.db.rollback()
