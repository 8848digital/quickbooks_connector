# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Same-name account match between ERPNext and QuickBooks takes only an
account of the same kind (#85)."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.masters import accounts as qb_accounts
from quickbooks_connector.reports import trial_balance as rtb

TRUCK_DEPRECIATION = {"Id": "39", "Name": "Depreciation", "FullyQualifiedName": "Truck:Depreciation",
	"AccountType": "Fixed Asset", "Classification": "Asset", "SubAccount": True}
DEPRECIATION = {"Id": "40", "Name": "Depreciation", "FullyQualifiedName": "Depreciation",
	"AccountType": "Other Expense", "Classification": "Expense", "SubAccount": False}
PLANTS_EXPENSE = {"Id": "66", "Name": "Plants and Soil", "FullyQualifiedName": "Job Expenses:Job Materials:Plants and Soil",
	"AccountType": "Expense", "Classification": "Expense", "SubAccount": True}
PLANTS_INCOME = {"Id": "49", "Name": "Plants and Soil",
	"FullyQualifiedName": "Landscaping Services:Job Materials:Plants and Soil", "AccountType": "Income",
	"Classification": "Revenue", "SubAccount": True}


class FakeAPI:
	"""QuickBooks client that answers an Account query with fixed rows."""

	def __init__(self, rows):
		self.rows = rows

	def make_request(self, endpoint, params=None, **kwargs):
		return {"QueryResponse": {"Account": list(self.rows)}}


def erp_account(root_type, currency="USD"):
	return frappe._dict(account_name="Depreciation", company="US Test Co", account_currency=currency,
		root_type=root_type)


class TestCompatible(unittest.TestCase):
	def test_kinds(self):
		self.assertTrue(qb_accounts.compatible(DEPRECIATION, "Expense"))
		self.assertFalse(qb_accounts.compatible(TRUCK_DEPRECIATION, "Expense"))
		self.assertTrue(qb_accounts.compatible(PLANTS_INCOME, "Income"))
		self.assertTrue(qb_accounts.compatible({"Id": "1"}, "Expense"))  # kind not known: no veto
		self.assertTrue(qb_accounts.compatible(DEPRECIATION, None))


class TestPushNameMatch(unittest.TestCase):
	def match(self, rows, root_type):
		with mock.patch.object(frappe, "get_cached_value", return_value="USD"):
			return qb_accounts._qbo_account_by_name(FakeAPI(rows), erp_account(root_type))

	def test_expense_account_skips_the_fixed_asset_sub_account(self):
		self.assertEqual(self.match([TRUCK_DEPRECIATION, DEPRECIATION], "Expense")["Id"], "40")

	def test_asset_account_takes_the_fixed_asset(self):
		self.assertEqual(self.match([DEPRECIATION, TRUCK_DEPRECIATION], "Asset")["Id"], "39")

	def test_no_account_of_the_same_kind_is_no_match(self):
		self.assertIsNone(self.match([TRUCK_DEPRECIATION], "Expense"))

	def test_top_level_account_before_a_sub_account(self):
		sub = {**DEPRECIATION, "Id": "41", "FullyQualifiedName": "Other:Depreciation", "SubAccount": True}
		self.assertEqual(self.match([sub, DEPRECIATION], "Expense")["Id"], "40")

	def test_other_currency_is_no_match(self):
		eur = {**DEPRECIATION, "CurrencyRef": {"value": "EUR"}}
		self.assertIsNone(self.match([eur], "Expense"))


class TestPullNameMatch(unittest.TestCase):
	def ensure(self, qbo, ledgers, taken=True):
		"""ensure_account with the ERPNext ledgers {account_name: [(name, root_type)]}."""
		ctx = SimpleNamespace(company="US Test Co", api=None, _qbo_accounts={qbo["Id"]: qbo})

		def get_all(doctype, filters=None, fields=None, **kwargs):
			return [frappe._dict(name=n, root_type=r) for n, r in ledgers.get(filters["account_name"], [])]

		created = []

		def get_doc(values, *args):
			if isinstance(values, dict):
				doc = mock.MagicMock()
				doc.name = values["account_name"] + " - UTC"
				created.append(values)
				return doc
			return mock.MagicMock()

		with mock.patch.object(frappe, "get_all", side_effect=get_all), \
			mock.patch.object(frappe.db, "exists", return_value=taken), \
			mock.patch.object(frappe, "get_doc", side_effect=get_doc), \
			mock.patch.object(qb_accounts, "parent_group", return_value="Fixed Assets - UTC"):
			name = qb_accounts.ensure_account(ctx, {"value": qbo["Id"], "name": qbo["FullyQualifiedName"]})
		return name, created

	def test_same_kind_ledger_is_used(self):
		name, created = self.ensure(DEPRECIATION, {"Depreciation": [("Depreciation - UTC", "Expense")]})
		self.assertEqual((name, created), ("Depreciation - UTC", []))

	def test_ledger_of_another_kind_is_not_used(self):
		name, created = self.ensure(TRUCK_DEPRECIATION, {"Depreciation": [("Depreciation - UTC", "Expense")]})
		self.assertEqual(name, "Truck Depreciation - UTC")
		self.assertEqual(created[0]["account_name"], "Truck Depreciation")
		self.assertEqual(created[0]["parent_account"], "Fixed Assets - UTC")

	def test_full_name_ledger_of_the_same_kind_is_used(self):
		name, created = self.ensure(TRUCK_DEPRECIATION, {"Depreciation": [("Depreciation - UTC", "Expense")],
			"Truck Depreciation": [("Truck Depreciation - UTC", "Asset")]})
		self.assertEqual((name, created), ("Truck Depreciation - UTC", []))


class TestCheckNameMatch(unittest.TestCase):
	def test_same_name_of_one_kind_is_linked(self):
		qbo_accounts = {"66": PLANTS_EXPENSE, "49": PLANTS_INCOME}

		def get_all(doctype, filters=None, fields=None, as_list=False, **kwargs):
			if doctype == "Account":
				return [frappe._dict(name="Plants and Soil - UTC", account_name="Plants and Soil", quickbooks_id=None,
					root_type="Expense")]
			return []

		with mock.patch.object(frappe, "get_all", side_effect=get_all):
			mapping = rtb.erp_to_qbo("US Test Co", SimpleNamespace(get=lambda k, d=None: []), qbo_accounts)
		self.assertEqual(mapping, {"Plants and Soil - UTC": "66"})


class TestRepair(unittest.TestCase):
	def test_account_ids_from_every_detail_type(self):
		from quickbooks_connector.repairs import issue_85_account_links as repair

		lines = [{"AccountBasedExpenseLineDetail": {"AccountRef": {"value": "66"}}},
			{"JournalEntryLineDetail": {"AccountRef": {"value": "40"}, "Entity": {"EntityRef": {"value": "9"}}}},
			{"SalesItemLineDetail": {"ItemRef": {"value": "4"}}}]
		self.assertEqual(sorted(repair._account_ids(lines)), ["40", "66"])

	def test_skip_reasons(self):
		from quickbooks_connector.repairs import issue_85_account_links as repair

		acc = frappe._dict(company="US Test Co", is_group=0, root_type="Expense", account_currency="USD")
		with mock.patch.object(frappe, "get_cached_value", return_value="USD"):
			self.assertEqual(repair._skip_reason(acc, DEPRECIATION, qb_accounts), "")
			self.assertIn("kinds differ", repair._skip_reason(acc, TRUCK_DEPRECIATION, qb_accounts))
			self.assertEqual(repair._skip_reason(acc, {**DEPRECIATION, "CurrencyRef": {"value": "EUR"}}, qb_accounts),
				"currencies differ")
			self.assertEqual(repair._skip_reason(acc, {**DEPRECIATION, "Active": False}, qb_accounts),
				"QuickBooks account is inactive")
			self.assertEqual(repair._skip_reason(None, DEPRECIATION, qb_accounts), "ERPNext account not found")
			self.assertEqual(repair._skip_reason(frappe._dict(acc, is_group=1), DEPRECIATION, qb_accounts),
				"ERPNext account is a group")
