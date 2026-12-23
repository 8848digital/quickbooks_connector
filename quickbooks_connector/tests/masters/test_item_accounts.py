# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Item income account owned by the side that made the item (#91)."""

import json
import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.masters import item_accounts as ia
from quickbooks_connector.masters import sync_pull as mp
from quickbooks_connector.masters import sync_push as ms
from quickbooks_connector.repairs import issue_91_item_income_accounts as repair

PAYLOAD = getattr(ms, "__payload")
PULL_INCOME = getattr(mp, "__income_account")
ITEM_SPEC = ms.SPECS["Item"]

QBO_ITEM = {"Id": "4", "SyncToken": "3", "Name": "Design", "Type": "Service",
	"IncomeAccountRef": {"value": "82", "name": "Design income"}, "MetaData": {}}
ITEM_VALUES = {"name": "Design", "description": "", "price": None, "cost": None, "disabled": False, "income": "Sales - UTC"}


def item_doc(name="Design"):
	return SimpleNamespace(doctype="Item", name=name, quickbooks_id="4", get=lambda k, d=None: d)


class TestSnapshot(unittest.TestCase):
	def test_missing_key_takes_the_current_value(self):
		row = SimpleNamespace(get=lambda key: json.dumps({"name": "Design"}) if key == "erp_snapshot" else None)
		self.assertEqual(ms.snapshot(row, "erp", {"name": "Other", "income": "Sales - UTC"}),
			{"name": "Design", "income": "Sales - UTC"})

	def test_no_snapshot_stays_none(self):
		self.assertIsNone(ms.snapshot(SimpleNamespace(get=lambda key: None), "erp", {"income": "x"}))

	def test_qbo_values_have_the_income_account(self):
		self.assertEqual(ms.qbo_values("Item", QBO_ITEM)["income"], "82")


class TestPushPayload(unittest.TestCase):
	def payload(self, origin, name="Design", mapped="1150040002"):
		api = SimpleNamespace(settings=SimpleNamespace(company="US Test Co"))
		with mock.patch.object(ia, "qbo_income_id", return_value=mapped):
			return PAYLOAD(item_doc(name), ITEM_SPEC, ITEM_VALUES, dict(QBO_ITEM), api, keys=["income"], origin=origin)

	def test_item_made_in_erpnext_sends_its_income_account(self):
		self.assertEqual(self.payload("ERPNext")["IncomeAccountRef"], {"value": "1150040002"})

	def test_item_made_in_quickbooks_keeps_the_quickbooks_account(self):
		self.assertEqual(self.payload("QuickBooks")["IncomeAccountRef"]["value"], "82")

	def test_unlinked_income_account_or_charge_item_keeps_the_quickbooks_account(self):
		self.assertEqual(self.payload("ERPNext", mapped=None)["IncomeAccountRef"]["value"], "82")
		self.assertEqual(self.payload("ERPNext", name="ERPNext charge - Freight")["IncomeAccountRef"]["value"], "82")


class TestPullIncome(unittest.TestCase):
	def pull(self, name="Design", mapped="Design income - UTC"):
		settings = SimpleNamespace(company="US Test Co")
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=settings), \
			mock.patch("quickbooks_connector.core.client.QuickBooksAPI"), \
			mock.patch.object(ia, "erpnext_account_for", return_value=mapped) as account_for, \
			mock.patch.object(ia, "set_item_income_account") as set_account:
			PULL_INCOME(item_doc(name), QBO_ITEM)
		return account_for, set_account

	def test_item_default_set_from_income_account_ref(self):
		account_for, set_account = self.pull()
		self.assertEqual(account_for.call_args[0][1], "82")
		set_account.assert_called_once_with("Design", "US Test Co", "Design income - UTC")

	def test_charge_item_is_left_alone(self):
		account_for, set_account = self.pull(name="ERPNext charge - Freight")
		account_for.assert_not_called()
		set_account.assert_not_called()

	def test_apply_uses_the_income_only_for_items_made_in_quickbooks(self):
		apply = getattr(mp, "__apply")
		for origin, calls in (("QuickBooks", 1), ("ERPNext", 0)):
			with mock.patch.object(mp, "__income_account", create=True) as income, \
				mock.patch.object(mp, "__item_fields", create=True), mock.patch.object(mp, "__save", create=True), \
				mock.patch.object(frappe, "get_doc", return_value=item_doc()):
				apply("Item", item_doc(), QBO_ITEM, keys=["income"], origin=origin)
			self.assertEqual(income.call_count, calls, origin)


class TestErpnextAccountFor(unittest.TestCase):
	QBO = {"Id": "82", "Name": "Design income", "FullyQualifiedName": "Design income", "Classification": "Revenue"}

	def lookup(self, links=(), mapped=(), accounts=None, create=True):
		accounts = accounts or {}
		settings = SimpleNamespace(get=lambda key, default=None: [frappe._dict(erpnext_account=a, qbo_account_id=i)
			for a, i in links])
		ctx = SimpleNamespace(company="US Test Co", api=None, _qbo_accounts={"82": self.QBO})
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=settings), \
			mock.patch.object(frappe, "get_all", return_value=list(mapped)), \
			mock.patch.object(frappe.db, "get_value", side_effect=lambda dt, name, fields, as_dict=False: accounts.get(name)), \
			mock.patch("quickbooks_connector.masters.accounts.ensure_account", return_value="Design income - UTC") as ensure, \
			mock.patch("quickbooks_connector.masters.accounts._same_name_account", return_value=None):
			return ia.erpnext_account_for(ctx, "82", create=create), ensure

	def test_account_link_of_the_same_kind_wins(self):
		income = frappe._dict(company="US Test Co", is_group=0, root_type="Income")
		expense = frappe._dict(company="US Test Co", is_group=0, root_type="Expense")
		found, ensure = self.lookup(links=[("Plants - UTC", "82"), ("Design - UTC", "82")],
			accounts={"Plants - UTC": expense, "Design - UTC": income})
		self.assertEqual(found, "Design - UTC")
		ensure.assert_not_called()

	def test_no_link_creates_or_reports_none(self):
		self.assertEqual(self.lookup()[0], "Design income - UTC")
		self.assertIsNone(self.lookup(create=False)[0])


class TestRepairPlan(unittest.TestCase):
	def plan(self, origin, qbo_item, erp_now="Sales - UTC", qbo_target="1150040002", erp_target=None, name="Design"):
		settings = SimpleNamespace(company="US Test Co")
		accounts = {"1150040002": {"FullyQualifiedName": "Sales"},
			"82": {"Name": "Design income", "FullyQualifiedName": "Design income"}}
		with mock.patch.object(repair, "items", return_value=[frappe._dict(name=name, quickbooks_id="4")]), \
			mock.patch.object(ia, "origin", return_value=origin), \
			mock.patch.object(ia, "qbo_item", return_value=qbo_item), \
			mock.patch.object(ia, "erpnext_income_account", return_value=erp_now), \
			mock.patch.object(ia, "qbo_income_id", return_value=qbo_target), \
			mock.patch.object(ia, "erpnext_account_for", return_value=erp_target), \
			mock.patch("quickbooks_connector.masters.accounts.qbo_account", side_effect=lambda ctx, i: accounts[i]), \
			mock.patch.object(frappe.db, "exists", return_value=False):
			return repair.plan(None, settings)[0]

	def test_item_made_in_erpnext_changes_quickbooks(self):
		step = self.plan("ERPNext", QBO_ITEM)
		self.assertEqual((step["action"], step["target"], step["target_name"]), (repair.TO_QBO, "1150040002", "Sales"))

	def test_item_made_in_quickbooks_changes_erpnext_and_may_create_the_account(self):
		step = self.plan("QuickBooks", QBO_ITEM)
		self.assertEqual((step["action"], step["create"], step["target_name"]), (repair.TO_ERP, True, "Design income"))
		step = self.plan("QuickBooks", QBO_ITEM, erp_target="Design income - UTC")
		self.assertEqual((step["action"], step["create"], step["target"]), (repair.TO_ERP, False, "Design income - UTC"))

	def test_already_the_same_and_skips(self):
		self.assertEqual(self.plan("QuickBooks", QBO_ITEM, erp_now="Design income - UTC",
			erp_target="Design income - UTC")["action"], "ok")
		self.assertEqual(self.plan("ERPNext", QBO_ITEM, qbo_target="82")["action"], "ok")
		self.assertIn("no QuickBooks account", self.plan("ERPNext", QBO_ITEM, qbo_target=None)["reason"])
		self.assertEqual(self.plan("ERPNext", {})["reason"], "not found in QuickBooks")
		self.assertEqual(self.plan(None, QBO_ITEM)["reason"], "no Entity Map origin")
		self.assertEqual(self.plan("QuickBooks", QBO_ITEM, name="ERPNext charge - Freight")["reason"], "charge item")
