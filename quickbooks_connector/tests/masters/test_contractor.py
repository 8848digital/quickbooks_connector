# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""1099 contractors (masters.contractor, #97): Supplier irs_1099 / tax_id ↔
Vendor Vendor1099 / TaxIdentifier. Documents are unsaved; nothing is
written."""

import unittest
from unittest import mock

import frappe

from quickbooks_connector.masters import sync_push as ms
from quickbooks_connector.masters import contractor as ct

TAX_ID = "12-3456789"
MASKED = "XXXXXX6789"


def supplier(flag=0, tax_id=None):
	"""An unsaved Supplier."""
	doc = frappe.new_doc("Supplier")
	doc.supplier_name = "QBT Contractor"
	doc.tax_id = tax_id
	if doc.meta.has_field(ct.FLAG_FIELD):
		doc.set(ct.FLAG_FIELD, flag)
	return doc


def vendor(flag=False, tax_id=None):
	"""A QuickBooks Vendor."""
	record = {"Id": "56", "SyncToken": "0", "DisplayName": "QBT Contractor", "Vendor1099": flag}
	if tax_id is not None:
		record["TaxIdentifier"] = tax_id
	return record


def want_all(key):
	"""want() that takes every key."""
	return True


class ContractorBase(unittest.TestCase):
	def setUp(self):
		if not frappe.get_meta("Supplier").has_field(ct.FLAG_FIELD):
			self.skipTest("irs_1099 needs ERPNext's US regional setup")


class TestValues(ContractorBase):
	def test_erp_values_keep_a_hash_not_the_number(self):
		values = ct.erp_values(supplier(1, TAX_ID))
		self.assertEqual(values["vendor1099"], True)
		self.assertNotIn("6789", values["tax_id"])
		self.assertEqual(values["tax_id"], ct.fingerprint(TAX_ID))
		self.assertEqual(ct.erp_values(supplier())["tax_id"], "")

	def test_qbo_values(self):
		self.assertEqual(ct.qbo_values(vendor(True, MASKED)), {"vendor1099": True, "tax_id": MASKED})
		self.assertEqual(ct.qbo_values({}), {"vendor1099": False, "tax_id": ""})

	def test_supplier_snapshots_carry_the_fields(self):
		self.assertEqual(ms.erp_values(supplier(1, TAX_ID))["vendor1099"], True)
		self.assertEqual(ms.qbo_values("Vendor", vendor(True, MASKED))["tax_id"], MASKED)
		self.assertNotIn("vendor1099", ms.qbo_values("Customer", vendor(True)))

	def test_masked(self):
		self.assertTrue(ct.is_masked(MASKED))
		self.assertTrue(ct.is_masked("***-**-6789"))
		self.assertFalse(ct.is_masked(TAX_ID))
		self.assertTrue(ct.same_tail(TAX_ID, MASKED))
		self.assertFalse(ct.same_tail("12-3456700", MASKED))
		self.assertFalse(ct.same_tail(None, MASKED))


class TestPush(ContractorBase):
	def test_new_vendor_sends_flag_and_tax_id(self):
		payload = ct.add_to_payload({}, supplier(1, TAX_ID), want_all)
		self.assertEqual(payload, {"Vendor1099": True, "TaxIdentifier": TAX_ID})

	def test_new_vendor_without_flag_sends_nothing(self):
		self.assertEqual(ct.add_to_payload({}, supplier(), want_all), {})

	def test_unchanged_tax_id_is_not_sent_again(self):
		doc = supplier(1, TAX_ID)
		payload = ct.add_to_payload({}, doc, want_all, before=ct.erp_values(doc))
		self.assertEqual(payload, {"Vendor1099": True})

	def test_changed_tax_id_is_sent(self):
		doc = supplier(1, TAX_ID)
		before = ct.erp_values(supplier(1, "98-7654321"))
		self.assertEqual(ct.add_to_payload({}, doc, want_all, before)["TaxIdentifier"], TAX_ID)

	def test_flag_turned_off_is_sent(self):
		doc = supplier(0)
		self.assertEqual(ct.add_to_payload({}, doc, lambda key: key == "vendor1099", before={"vendor1099": True}),
			{"Vendor1099": False})

	def test_only_wanted_keys(self):
		self.assertEqual(ct.add_to_payload({}, supplier(1, TAX_ID), lambda key: key == "tax_id", before={}),
			{"TaxIdentifier": TAX_ID})

	def test_vendor_payload_of_a_new_supplier(self):
		from quickbooks_connector.masters import ensure as qb_masters

		api = mock.Mock(settings=frappe._dict(company=None))
		with mock.patch.object(qb_masters, "_primary_bill_addr", return_value={}):
			payload = qb_masters.vendor_payload(supplier(1, TAX_ID), "QBT Contractor", api)
		self.assertEqual((payload["Vendor1099"], payload["TaxIdentifier"]), (True, TAX_ID))


class TestPull(ContractorBase):
	def test_flag_applied_both_ways(self):
		doc = supplier(0)
		ct.apply_pulled(doc, vendor(True), want_all)
		self.assertEqual(doc.get(ct.FLAG_FIELD), 1)
		ct.apply_pulled(doc, vendor(False), want_all)
		self.assertEqual(doc.get(ct.FLAG_FIELD), 0)

	def test_masked_tax_id_is_never_written(self):
		doc = supplier(1, "98-7654321")
		with mock.patch.object(doc, "add_comment") as comment:
			ct.apply_pulled(doc, vendor(True, MASKED), want_all)
		self.assertEqual(doc.tax_id, "98-7654321")
		self.assertIn(MASKED, comment.call_args[0][1])

	def test_masked_tax_id_with_the_same_digits_is_quiet(self):
		doc = supplier(1, TAX_ID)
		with mock.patch.object(doc, "add_comment") as comment:
			ct.apply_pulled(doc, vendor(True, MASKED), want_all)
		self.assertEqual(doc.tax_id, TAX_ID)
		comment.assert_not_called()

	def test_unmasked_tax_id_is_written(self):
		doc = supplier(1)
		ct.apply_pulled(doc, vendor(True, TAX_ID), want_all)
		self.assertEqual(doc.tax_id, TAX_ID)

	def test_keys_not_wanted_are_left_alone(self):
		doc = supplier(1, "98-7654321")
		ct.apply_pulled(doc, vendor(False, TAX_ID), lambda key: False)
		self.assertEqual((doc.get(ct.FLAG_FIELD), doc.tax_id), (1, "98-7654321"))

	def test_new_supplier_fields(self):
		self.assertEqual(ct.new_supplier_fields(vendor(True, MASKED)), {ct.FLAG_FIELD: 1})
		self.assertEqual(ct.new_supplier_fields(vendor(False, TAX_ID)), {"tax_id": TAX_ID})
		self.assertEqual(ct.new_supplier_fields(vendor(False)), {})


class TestEditDetection(ContractorBase):
	"""Snapshots see a changed flag or tax ID, and the pull's own masked
	read-back of a pushed tax ID is not a change."""

	def test_changed_keys(self):
		before = ms.normalize(ms.erp_values(supplier(0, TAX_ID)))
		now = ms.normalize(ms.erp_values(supplier(1, "98-7654321")))
		self.assertEqual(sorted(k for k in ms.changed_keys(before, now) if k in ("vendor1099", "tax_id")),
			["tax_id", "vendor1099"])

	def test_pushed_tax_id_read_back_masked_is_no_change(self):
		saved = ms.normalize(ms.qbo_values("Vendor", vendor(True, MASKED)))
		again = ms.normalize(ms.qbo_values("Vendor", vendor(True, MASKED)))
		self.assertEqual(ms.changed_keys(saved, again), [])
