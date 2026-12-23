# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""QuickBooks tax masters → ERPNext (qb_tax_masters, qb_pull
ensure_tax_account). QuickBooks is a fake; the records are written to the
test company "US Test Co" and rolled back after each test."""

import copy
import unittest
from unittest import mock

import frappe

from quickbooks_connector.core import entity_map as qb_entity_map
from quickbooks_connector.tax import masters as tm
from quickbooks_connector.pull.context import PullContext
from quickbooks_connector.tests.fixtures import TEST_ABBR, TEST_COMPANY

SALES = "Sales Taxes and Charges Template"
PURCHASE = "Purchase Taxes and Charges Template"

AGENCIES = [
	{"Id": "1", "DisplayName": "Arizona Dept. of Revenue"},
	{"Id": "3", "DisplayName": "California Department of Tax and Fee Administration"},
	{"Id": "4", "DisplayName": "No Tax Agency"},
]
RATES = [
	{"Id": "901", "Name": "QBT California State", "RateValue": 6.25, "AgencyRef": {"value": "3"}, "SpecialTaxType": "NONE"},
	{"Id": "902", "Name": "QBT Alameda County District", "RateValue": 3, "AgencyRef": {"value": "3"},
		"SpecialTaxType": "NONE"},
	{"Id": "903", "Name": "QBT Tucson City", "RateValue": 2, "AgencyRef": {"value": "1"}, "SpecialTaxType": "NONE"},
	{"Id": "904", "Name": "QBT NO TAX SALES", "RateValue": 0, "AgencyRef": {"value": "4"}, "SpecialTaxType": "ZERO_RATE"},
]


def detail(rate_id, kind="TaxOnAmount", order=0):
	"""One TaxRateDetail of a TaxCode rate list."""
	return {"TaxRateRef": {"value": rate_id}, "TaxTypeApplicable": kind, "TaxOrder": order}


CODES = [
	{"Id": "TAX", "Name": "TAX", "Taxable": True},
	{"Id": "NON", "Name": "NON", "Taxable": False},
	{"Id": "802", "Name": "QBT CA-Alameda", "Active": True,
		"SalesTaxRateList": {"TaxRateDetail": [detail("901"), detail("902")]},
		"PurchaseTaxRateList": {"TaxRateDetail": []}},
	{"Id": "803", "Name": "QBT Tucson", "Active": True,
		"SalesTaxRateList": {"TaxRateDetail": [detail("903")]}},
	{"Id": "804", "Name": "QBT Out of scope", "Active": True,
		"SalesTaxRateList": {"TaxRateDetail": [detail("904")]},
		"PurchaseTaxRateList": {"TaxRateDetail": [detail("904")]}},
]


class FakeApi:
	"""Answers the three list queries from the lists given; counts calls."""

	def __init__(self, agencies=AGENCIES, rates=RATES, codes=CODES):
		self.lists = {"TaxAgency": copy.deepcopy(agencies), "TaxRate": copy.deepcopy(rates),
			"TaxCode": copy.deepcopy(codes)}
		self.queries = []

	def make_request(self, endpoint, method="GET", data=None, params=None, **kwargs):
		"""QueryResponse of the entity named in the query."""
		query = (params or {}).get("query", "")
		self.queries.append(query)
		entity = query.split(" FROM ")[1].split()[0]
		return {"QueryResponse": {entity: self.lists[entity]}}


def settings(**values):
	"""The parts of Quickbooks Setting the pull reads."""
	return frappe._dict({"company": TEST_COMPANY, "tax_parent_account": None, "qb_region": "US", **values})


def account(name):
	"""Account name with the test company's abbreviation."""
	return f"{name} - {TEST_ABBR}"


def tax_account_count(name_part):
	"""Number of accounts of the test company whose name contains name_part."""
	return frappe.db.count("Account", {"company": TEST_COMPANY, "account_name": ["like", f"%{name_part}%"]})


class TaxMastersBase(unittest.TestCase):
	def tearDown(self):
		frappe.db.rollback()

	def pull(self, api=None, **values):
		"""Run the pull against a fake QuickBooks."""
		return tm.pull(api or FakeApi(), settings(**values))


class TestPull(TaxMastersBase):
	def test_rates_become_tax_accounts(self):
		summary = self.pull()
		self.assertEqual(sorted(summary["accounts_created"]), sorted([
			account("QBT California State"), account("QBT Alameda County District"), account("QBT Tucson City")]))
		row = frappe.db.get_value("Account", account("QBT California State"),
			["account_type", "tax_rate", "parent_account"], as_dict=True)
		self.assertEqual(row.account_type, "Tax")
		self.assertEqual(row.tax_rate, 6.25)
		self.assertEqual(row.parent_account, account("Duties and Taxes"))
		self.assertEqual(qb_entity_map.get("TaxRate", "901").reference_name, account("QBT California State"))

	def test_zero_rate_and_codes_without_rates_are_skipped(self):
		summary = self.pull()
		self.assertEqual(tax_account_count("QBT NO TAX SALES"), 0)
		skipped = " | ".join(summary["skipped"])
		for text in ("QBT NO TAX SALES", "TAX:", "NON:", "QBT Out of scope"):
			self.assertIn(text.rstrip(":"), skipped)
		self.assertFalse(frappe.db.exists(SALES, {"title": "QBO - TAX"}))
		self.assertFalse(frappe.db.exists(SALES, {"title": "QBO - QBT Out of scope"}))

	def test_tax_code_becomes_sales_template(self):
		summary = self.pull()
		name = frappe.db.get_value(SALES, {"title": "QBO - QBT CA-Alameda", "company": TEST_COMPANY})
		self.assertIn(name, summary["templates_created"])
		doc = frappe.get_doc(SALES, name)
		self.assertEqual([(r.charge_type, r.account_head, r.rate) for r in doc.taxes], [
			("On Net Total", account("QBT California State"), 6.25),
			("On Net Total", account("QBT Alameda County District"), 3),
		])
		self.assertEqual(doc.taxes[0].description,
			"QBT California State (California Department of Tax and Fee Administration)")
		self.assertFalse(frappe.db.exists(PURCHASE, {"title": "QBO - QBT CA-Alameda"}))

	def test_second_pull_changes_nothing(self):
		self.pull()
		summary = self.pull()
		self.assertFalse(tm.summary_changed(summary), summary)
		self.assertEqual(tax_account_count("QBT California State"), 1)

	def test_rate_change_updates_account_and_template(self):
		self.pull()
		rates = copy.deepcopy(RATES)
		rates[0]["RateValue"] = 7.25
		summary = self.pull(FakeApi(rates=rates))
		self.assertEqual(summary["accounts_updated"], [account("QBT California State")])
		name = frappe.db.get_value(SALES, {"title": "QBO - QBT CA-Alameda"})
		self.assertEqual(summary["templates_updated"], [name])
		self.assertEqual(frappe.get_doc(SALES, name).taxes[0].rate, 7.25)
		self.assertEqual(frappe.db.get_value("Account", account("QBT California State"), "tax_rate"), 7.25)

	def test_inactive_code_disables_template_and_keeps_it(self):
		self.pull()
		codes = copy.deepcopy(CODES)
		codes[3]["Active"] = False
		self.pull(FakeApi(codes=codes))
		self.assertEqual(frappe.db.get_value(SALES, {"title": "QBO - QBT Tucson"}, "disabled"), 1)

	def test_renamed_code_makes_new_template_and_keeps_old(self):
		self.pull()
		codes = copy.deepcopy(CODES)
		codes[3]["Name"] = "QBT Tucson New"
		self.pull(FakeApi(codes=codes))
		self.assertTrue(frappe.db.exists(SALES, {"title": "QBO - QBT Tucson"}))
		self.assertTrue(frappe.db.exists(SALES, {"title": "QBO - QBT Tucson New"}))

	def test_purchase_rate_list_makes_purchase_template(self):
		codes = [{"Id": "810", "Name": "QBT VAT 20", "Active": True,
			"SalesTaxRateList": {"TaxRateDetail": [detail("901")]},
			"PurchaseTaxRateList": {"TaxRateDetail": [detail("902")]}}]
		self.pull(FakeApi(codes=codes))
		doc = frappe.get_doc(PURCHASE, frappe.db.get_value(PURCHASE, {"title": "QBO - QBT VAT 20"}))
		self.assertEqual([(r.account_head, r.category, r.add_deduct_tax) for r in doc.taxes],
			[(account("QBT Alameda County District"), "Total", "Add")])
		self.assertTrue(frappe.db.exists(SALES, {"title": "QBO - QBT VAT 20"}))

	def test_tax_on_tax_uses_previous_row_total(self):
		codes = [{"Id": "811", "Name": "QBT Tax on tax", "Active": True,
			"SalesTaxRateList": {"TaxRateDetail": [detail("902", "TaxOnTax", 1), detail("901", order=0)]}}]
		self.pull(FakeApi(codes=codes))
		doc = frappe.get_doc(SALES, frappe.db.get_value(SALES, {"title": "QBO - QBT Tax on tax"}))
		self.assertEqual([(r.charge_type, r.row_id, r.account_head) for r in doc.taxes], [
			("On Net Total", None, account("QBT California State")),
			("On Previous Row Total", "1", account("QBT Alameda County District")),
		])

	def test_reads_only_the_three_lists(self):
		api = FakeApi()
		self.pull(api)
		self.assertEqual([q.split(" FROM ")[1].split()[0] for q in api.queries], ["TaxAgency", "TaxRate", "TaxCode"])


class TestReuseAccounts(TaxMastersBase):
	def make_account(self, name, rate):
		"""A tax account as the invoice pull made it."""
		return tm.create_tax_account(TEST_COMPANY, name, rate, account("Duties and Taxes"))

	def test_same_name_account_is_linked_not_duplicated(self):
		existing = self.make_account("QBT California State", 6.25)
		summary = self.pull()
		self.assertIn(existing, summary["accounts_linked"])
		self.assertEqual(tax_account_count("QBT California State"), 1)
		self.assertEqual(qb_entity_map.get("TaxRate", "901").reference_name, existing)

	def test_state_prefixed_account_is_linked(self):
		existing = self.make_account("AZ - QBT Tucson City", 2)
		summary = self.pull()
		self.assertIn(existing, summary["accounts_linked"])
		self.assertEqual(tax_account_count("QBT Tucson City"), 1)
		doc = frappe.get_doc(SALES, frappe.db.get_value(SALES, {"title": "QBO - QBT Tucson"}))
		self.assertEqual(doc.taxes[0].account_head, existing)

	def test_long_prefix_is_not_a_state(self):
		self.make_account("Some Other - QBT Tucson City", 2)
		summary = self.pull()
		self.assertIn(account("QBT Tucson City"), summary["accounts_created"])

	def test_mapped_account_wins(self):
		other = self.make_account("QBT Renamed by user", 6.25)
		tm.link_rate("901", other)
		summary = self.pull()
		self.assertNotIn(account("QBT California State"), summary["accounts_created"])
		self.assertEqual(tax_account_count("QBT California State"), 0)


class TestInvoicePullUsesTheMap(TaxMastersBase):
	def ctx(self):
		"""A PullContext with the test settings and no QuickBooks."""
		return PullContext(mock.Mock(), settings())

	def test_other_state_reuses_the_rate_account(self):
		self.pull()
		record = {"ShipAddr": {"CountrySubDivisionCode": "NV"}}
		got = self.ctx().ensure_tax_account("QBT Tucson City", 2, record, rate_id="903")
		self.assertEqual(got, account("QBT Tucson City"))
		self.assertEqual(tax_account_count("QBT Tucson City"), 1)

	def test_existing_state_account_is_kept(self):
		self.pull()
		state = tm.create_tax_account(TEST_COMPANY, "NV - QBT Tucson City", 2, account("Duties and Taxes"))
		got = self.ctx().ensure_tax_account("QBT Tucson City", 2, {"BillAddr": {"CountrySubDivisionCode": "NV"}},
			rate_id="903")
		self.assertEqual(got, state)

	def test_new_account_is_linked_to_its_rate(self):
		got = self.ctx().ensure_tax_account("QBT Fresh Rate", 1.5, {"ShipAddr": {"CountrySubDivisionCode": "CA"}},
			rate_id="950")
		self.assertEqual(got, account("CA - QBT Fresh Rate"))
		self.assertEqual(qb_entity_map.get("TaxRate", "950").reference_name, got)
		again = self.ctx().ensure_tax_account("QBT Fresh Rate", 1.5, {"ShipAddr": {"CountrySubDivisionCode": "OR"}},
			rate_id="950")
		self.assertEqual(again, got)

	def test_without_rate_id_behaves_as_before(self):
		got = self.ctx().ensure_tax_account("QBT Old Rate", 1, {"ShipAddr": {"CountrySubDivisionCode": "WA"}})
		self.assertEqual(got, account("WA - QBT Old Rate"))
		self.assertIsNone(qb_entity_map.get("TaxRate", ""))


class TestAutomatedSalesTax(TaxMastersBase):
	def test_same_result_with_ast_on_and_off(self):
		on = self.pull(us_uses_ast=1)
		frappe.db.rollback()
		off = self.pull(us_uses_ast=0)
		self.assertEqual(tm.counts(on), tm.counts(off))


class TestScheduling(unittest.TestCase):
	def setUp(self):
		frappe.cache().delete_value(tm.THROTTLE_KEY)
		self.addCleanup(frappe.cache().delete_value, tm.THROTTLE_KEY)
		for target in ("frappe.db.commit", "frappe.db.rollback", "quickbooks_connector.core.sync_log.log_action"):
			p = mock.patch(target)
			p.start()
			self.addCleanup(p.stop)

	def test_runs_once_an_hour(self):
		ctx = mock.Mock()
		with mock.patch.object(tm, "pull", return_value={"skipped": []}) as pull:
			tm.pull_with_pull(ctx)
			self.assertIsNone(tm.pull_with_pull(ctx))
		self.assertEqual(pull.call_count, 1)

	def test_failure_never_stops_the_pull(self):
		with mock.patch.object(tm, "pull", side_effect=Exception("QuickBooks down")):
			self.assertIsNone(tm.pull_with_pull(mock.Mock()))
		self.assertFalse(frappe.cache().get_value(tm.THROTTLE_KEY, expires=True))

	def test_job_sends_counts_to_the_user(self):
		summary = {"accounts_created": ["a"], "templates_created": ["t", "u"], "skipped": []}
		with mock.patch.object(tm, "pull", return_value=summary), \
				mock.patch("quickbooks_connector.core.client.QuickBooksAPI"), \
				mock.patch("quickbooks_connector.core.settings.get_settings"), \
				mock.patch("frappe.publish_realtime") as realtime:
			tm.run_job(user="someone@example.com")
		realtime.assert_called_once_with(tm.DONE_EVENT, {"accounts_created": 1, "templates_created": 2, "skipped": 0},
			user="someone@example.com")

	def test_job_reports_an_error(self):
		with mock.patch.object(tm, "pull", side_effect=Exception("no company")), \
				mock.patch("quickbooks_connector.core.client.QuickBooksAPI"), \
				mock.patch("quickbooks_connector.core.settings.get_settings"), \
				mock.patch("frappe.publish_realtime") as realtime:
			tm.run_job(user="someone@example.com")
		self.assertEqual(realtime.call_args.args[1], {"error": "no company"})

	def test_button_needs_a_connection(self):
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=frappe._dict(is_connected=0)), \
				mock.patch("frappe.only_for"), mock.patch("frappe.enqueue") as enqueue:
			self.assertRaises(frappe.ValidationError, tm.start_sync)
		enqueue.assert_not_called()

	def test_button_queues_the_job(self):
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=frappe._dict(is_connected=1)), \
				mock.patch("frappe.only_for"), mock.patch("frappe.enqueue") as enqueue:
			self.assertEqual(tm.start_sync(), {"queued": True})
		self.assertEqual(enqueue.call_args.args[0], "quickbooks_connector.tax.masters.run_job")
		self.assertEqual(enqueue.call_args.kwargs["queue"], "long")
