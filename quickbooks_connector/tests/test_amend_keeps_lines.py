# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""An amendment never drops a line (#56): api.manual_amend_invoice creates a
missing QuickBooks item first, as the first push does, and stops with an
error when it can't; api.manual_amend_bill sends every row. QuickBooks and
the database are mocked; nothing is written."""

import unittest
from unittest import mock

from quickbooks_connector.purchases import manual as purchase_manual
from quickbooks_connector.sales import manual as sales_manual
from quickbooks_connector.tests import utils
from quickbooks_connector.tests.utils import Capture, item_row, make_pi, make_settings, make_si

NEW_ITEM = "ITEM-NEW"


class Base(unittest.TestCase):
	def setUp(self):
		ids = dict(utils.QB_IDS)
		ids[("Item", "quickbooks_id")] = dict(utils.QB_IDS[("Item", "quickbooks_id")])
		p = mock.patch.dict(utils.QB_IDS, ids)
		p.start()
		self.addCleanup(p.stop)

	def ensure_master(self, doctype, name, api=None):
		"""Push a missing master: it gets a QuickBooks id."""
		utils.QB_IDS[(doctype, "quickbooks_id")].setdefault(name, "70")
		return utils.QB_IDS[(doctype, "quickbooks_id")][name]

	def amend(self, builder, doc, settings=None):
		endpoint, fn = {"invoice": ("invoice", sales_manual.manual_amend_invoice),
			"bill": ("bill", purchase_manual.manual_amend_bill)}[builder]
		with Capture(settings) as cap, \
				mock.patch("quickbooks_connector.masters.ensure.ensure_master", side_effect=self.ensure_master) as ensure:
			cap.docs[("Sales Invoice" if builder == "invoice" else "Purchase Invoice", doc.name)] = doc
			result = fn(doc.name)
			return result, cap.posted_all(endpoint), ensure


class TestAmendInvoice(Base):
	def si(self):
		return make_si(rate=0, name="SINV-0001-1", amended_from="SINV-0001",
			items=[item_row("ITEM-1", 1, 60), item_row(NEW_ITEM, 1, 40)])

	def test_missing_item_is_pushed_first_and_kept(self):
		result, posted, ensure = self.amend("invoice", self.si())
		self.assertTrue(result["success"], result)
		ensure.assert_any_call("Item", NEW_ITEM, mock.ANY)
		lines = [l for l in posted[0]["Line"] if l["DetailType"] == "SalesItemLineDetail"]
		self.assertEqual([l["SalesItemLineDetail"]["ItemRef"]["value"] for l in lines], ["11", "70"])
		self.assertEqual(sum(l["Amount"] for l in lines), 100.0)

	def test_item_not_created_stops_the_amendment(self):
		# Create missing masters in QuickBooks is off: the first push would refuse too
		result, posted, ensure = self.amend("invoice", self.si(), make_settings(auto_create_masters=0))
		self.assertFalse(result["success"])
		self.assertIn(f"Item '{NEW_ITEM}' missing QuickBooks ID, so the amendment was not sent", result["error"])
		self.assertEqual(posted, [])
		ensure.assert_not_called()


class TestAmendBill(Base):
	def test_every_row_is_sent(self):
		pi = make_pi(rate=0, name="PINV-0001-1", amended_from="PINV-0001",
			items=[item_row("ITEM-1", 1, 100), item_row("ITEM-2", -1, 6), item_row(NEW_ITEM, 1, 0)])
		result, posted, ensure = self.amend("bill", pi)
		self.assertTrue(result["success"], result)
		self.assertEqual([l["Amount"] for l in posted[0]["Line"]], [100.0, -6.0, 0.0])
		ensure.assert_any_call("Supplier", "Supp A", mock.ANY)
		ensure.assert_any_call("Item", NEW_ITEM, mock.ANY)
