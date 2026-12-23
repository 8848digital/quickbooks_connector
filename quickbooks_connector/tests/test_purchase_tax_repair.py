# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Repair of purchase tax lines pushed on the items' account (#87)."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.repairs import issue_87_purchase_tax_lines as repair


def bill(tax_account="80", tax=18.0, class_ref=None):
	detail = {"AccountRef": {"value": tax_account}}
	if class_ref:
		detail["ClassRef"] = {"value": class_ref}
	return {"Id": "1031", "SyncToken": "2", "Line": [
		{"DetailType": "ItemBasedExpenseLineDetail", "Amount": 300.0, "ItemBasedExpenseLineDetail": {"ItemRef": {"value": "70"}}},
		{"DetailType": "AccountBasedExpenseLineDetail", "Amount": tax, "Description": "Sales tax",
			"AccountBasedExpenseLineDetail": detail}]}


class FakeAPI:
	def __init__(self, record):
		self.record = record
		self.posted = []

	def make_request(self, endpoint, method="GET", data=None, params=None, **kwargs):
		if method == "POST":
			self.posted.append(data)
			return {"Bill": {**data, "SyncToken": "3"}}
		return {"Bill": self.record}


class TestPlan(unittest.TestCase):
	def plan(self, record, wanted=(("ST 6% - UTC", 18.0),), qbo=None):
		rows = [frappe._dict(doctype="Purchase Invoice", name="PINV-1", entity="Bill", qbo_id="1031")]
		with mock.patch.object(repair, "pushed_documents", return_value=rows), \
			mock.patch.object(frappe, "get_doc", return_value=SimpleNamespace()), \
			mock.patch.object(repair, "expected_lines", return_value=list(wanted)), \
			mock.patch.object(repair, "resolve", return_value=qbo):
			return repair.plan(FakeAPI(record), SimpleNamespace(get=lambda k, d=None: []))

	def test_line_on_items_account_is_fixed_with_a_new_account(self):
		step = self.plan(bill())[0]
		self.assertEqual((step["action"], step["now"], step["wanted"]),
			(repair.FIX, [("80", 18.0)], [("ST 6% - UTC", None, None, 18.0)]))

	def test_line_already_on_the_tax_account_is_ok(self):
		step = self.plan(bill(tax_account="120"), qbo={"Id": "120", "FullyQualifiedName": "ST 6%"})[0]
		self.assertEqual(step["action"], "ok")

	def test_tax_edited_in_quickbooks_is_skipped(self):
		step = self.plan(bill(tax=20.0))[0]
		self.assertEqual(step["action"], "skip")
		self.assertIn("differ", step["reason"])

	def test_record_without_tax_line_or_missing_is_skipped(self):
		no_tax = bill()
		no_tax["Line"] = no_tax["Line"][:1]
		self.assertEqual(self.plan(no_tax)[0]["reason"], "no Sales tax line")
		self.assertEqual(self.plan({})[0]["reason"], "not found in QuickBooks")


class TestFix(unittest.TestCase):
	def test_tax_line_replaced_in_place_keeping_its_class(self):
		api = FakeAPI(bill(class_ref="5"))
		step = {"doctype": "Purchase Invoice", "name": "PINV-1", "entity": "Bill", "qbo_id": "1031", "now": [("80", 18.0)],
			"wanted": [("ST 6% - UTC", None, None, 18.0)]}
		with mock.patch("quickbooks_connector.masters.accounts.qbo_account_for", return_value={"Id": "120"}), \
			mock.patch("quickbooks_connector.core.entity_map.record") as record, \
			mock.patch("quickbooks_connector.core.sync_log.log_action"), \
			mock.patch.object(frappe.db, "set_value") as set_value:
			result = repair.fix(api, SimpleNamespace(), step)
		lines = api.posted[0]["Line"]
		self.assertEqual(len(lines), 2)
		self.assertEqual(lines[1]["AccountBasedExpenseLineDetail"], {"AccountRef": {"value": "120"}, "ClassRef": {"value": "5"}})
		self.assertEqual((lines[1]["Amount"], lines[1]["Description"]), (18.0, "Sales tax"))
		self.assertEqual(result["lines"], [("120", 18.0)])
		record.assert_called_once()
		set_value.assert_called_once_with("Purchase Invoice", "PINV-1", "quickbooks_sync_token", "3", update_modified=False)
