# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""The one QuickBooks location of a document (masters.document_location,
#108): header, else the rows' shared location. QuickBooks is a fake;
locations and comments are written and rolled back after each test."""

from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.masters import classes as qc
from quickbooks_connector.masters import document_location as dl
from quickbooks_connector.tests.fixtures import TEST_COMPANY
from quickbooks_connector.tests.masters.test_classes import ON, PER_LINE, ClassesBase, FakeApi, make_location


def purchase_invoice(header=None, rows=(), taxes=()):
	"""
	An unsaved Purchase Invoice with item rows (and tax rows) at these
	locations.

	Returns:
		Document
	"""
	doc = frappe.new_doc("Purchase Invoice")
	doc.quickbooks_location = header
	for location in rows:
		doc.append("items", {"item_code": "A", "quickbooks_location": location})
	for location in taxes:
		doc.append("taxes", {"charge_type": "Actual", "quickbooks_location": location})
	return doc


class TestLocationOf(ClassesBase):
	def test_header_wins(self):
		self.assertEqual(dl.location_of(purchase_invoice("Boston", ["Austin"])), "Boston")

	def test_rows_shared_location_when_header_empty(self):
		self.assertEqual(dl.location_of(purchase_invoice(None, ["Boston", None, "Boston"], ["Boston"])), "Boston")

	def test_rows_disagree_or_none(self):
		self.assertIsNone(dl.location_of(purchase_invoice(None, ["Boston", "Austin"])))
		self.assertIsNone(dl.location_of(purchase_invoice(None, [None])))
		self.assertEqual(dl.row_locations(purchase_invoice(None, ["Boston", "Austin", "Boston"])), ["Boston", "Austin"])


class TestPush(ClassesBase):
	def setUp(self):
		super().setUp()
		self.api = FakeApi(PER_LINE)
		self.boston = make_location("QBT Boston", "9")
		self.austin = make_location("QBT Austin", "10")
		self.st = qc.state(ON, self.api)

	def test_row_location_goes_on_the_bill(self):
		"""ACC-PINV-2026-00249: location on the item row only."""
		payload = qc.apply_header({}, purchase_invoice(None, [self.boston]), "Bill", self.api, self.st)
		self.assertEqual(payload["DepartmentRef"], {"value": "9"})

	def test_mixed_rows_send_none_and_comment_once(self):
		doc = purchase_invoice(None, [self.boston, self.austin])
		doc.name = "QBT-PINV-108"
		with mock.patch.object(dl, "__saved", create=True, return_value=True):
			for _attempt in range(2):
				payload = qc.apply_header({}, doc, "Bill", self.api, self.st)
		self.assertNotIn("DepartmentRef", payload)
		comments = frappe.get_all("Comment", filters={"reference_name": "QBT-PINV-108"}, pluck="content")
		self.assertEqual(len(comments), 1)
		self.assertIn("one location per Bill", comments[0])

	def test_journal_entries_are_not_changed(self):
		self.assertNotIn("DepartmentRef", qc.apply_header({}, purchase_invoice(None, [self.boston]), "JournalEntry",
			self.api, self.st))


class TestEditCheck(ClassesBase):
	def test_pushed_bill_with_row_location_is_no_change(self):
		boston = make_location("QBT Boston", "9")
		ctx = SimpleNamespace(settings=ON, api=FakeApi(PER_LINE), company=TEST_COMPANY)
		record = {"DepartmentRef": {"value": "9"}, "Line": []}
		self.assertEqual(qc.changes(purchase_invoice(None, [boston]), record, ctx), [])
		self.assertEqual(qc.changes(purchase_invoice(None, [boston]), {"Line": []}, ctx), ["location"])
