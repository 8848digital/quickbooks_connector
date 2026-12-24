# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""#79: the tax template of a Sales Invoice survives a round trip to
QuickBooks.

- Push: an invoice with template "QBO - <TaxCode>" sends that TaxCode, not
  the setting's US Sales Tax Code.
- Pull: the TaxCode of a QuickBooks invoice picks its template; each tax
  line goes on the template row of its rate, with the QuickBooks amount.
- Amendment when QuickBooks used another code: the template stays and the
  QuickBooks tax is split over its rows by rate.

Real ERPNext documents on the test site, rolled back after each test.
QuickBooks answers from a fake client.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.utils import flt, today

from quickbooks_connector.core import entity_map as qb_entity_map
from quickbooks_connector.tax import payloads as qb_tax
from quickbooks_connector.pull import context as pull_context
from quickbooks_connector.pull import specs as pull_specs

CO = "US Test Co"


class FakeApi:
	"""Answers TaxCode reads; fails on anything else."""

	def __init__(self, codes):
		self.codes = codes  # id -> TaxCode
		self.calls = []

	def make_request(self, endpoint, **kwargs):
		"""
		Fake QuickBooks read of a TaxCode, by id or by name.

		Parameters:
			endpoint (str, required): taxcode/<id> or query.

		Returns:
			dict: The QuickBooks answer.
		"""
		self.calls.append(endpoint)
		if endpoint.startswith("taxcode/"):
			return {"TaxCode": self.codes.get(endpoint.split("/")[1])}
		if endpoint == "query" and "FROM TaxCode" in kwargs["params"]["query"]:
			return {"QueryResponse": {"TaxCode": list(self.codes.values())}}
		raise AssertionError(f"unexpected QuickBooks call {endpoint}")


class TestTaxTemplate(unittest.TestCase):
	def setUp(self):
		accounts = frappe.get_all("Account", filters={"company": CO, "account_type": "Tax", "is_group": 0},
			pluck="name", limit=2)
		if len(accounts) < 2:
			self.skipTest(f"needs two tax accounts in {CO}")
		frappe.flags.in_quickbooks_pull = True
		self.addCleanup(setattr, frappe.flags, "in_quickbooks_pull", False)
		self.addCleanup(frappe.db.rollback)
		for p in (mock.patch("quickbooks_connector.pull.edits.extras_pushed", return_value=True),
				mock.patch("quickbooks_connector.core.sync_log.log_action")):
			p.start()
			self.addCleanup(p.stop)
		tag = frappe.generate_hash(length=6)
		self.state, self.county = accounts
		self.code_name = f"CA-TEST-{tag}"
		self.template = frappe.get_doc({"doctype": "Sales Taxes and Charges Template", "title": f"QBO - {self.code_name}",
			"company": CO, "taxes": [
				{"charge_type": "On Net Total", "account_head": self.state, "description": "State", "rate": 6.25},
				{"charge_type": "On Net Total", "account_head": self.county, "description": "County", "rate": 1}]}
			).insert(ignore_permissions=True).name
		for rate_id, account in ((f"r1{tag}", self.state), (f"r2{tag}", self.county)):
			frappe.db.delete(qb_entity_map.DOCTYPE, {"qbo_entity": "TaxRate", "reference_name": account})
			qb_entity_map.record("Account", account, "TaxRate", {"Id": rate_id}, "Pull", origin="QuickBooks")
		self.rates = (f"r1{tag}", f"r2{tag}")
		self.code_id = f"c{tag}"
		self.api = FakeApi({self.code_id: {"Id": self.code_id, "Name": self.code_name, "TaxGroup": True, "Active": True},
			"2": {"Id": "2", "Name": "California", "TaxGroup": True, "Active": True}})
		self.item = frappe.get_doc({"doctype": "Item", "item_code": f"KIT-{tag}", "item_group": "All Item Groups",
			"stock_uom": "Nos", "is_stock_item": 0, "quickbooks_id": f"i{tag}"}).insert(ignore_permissions=True).name
		self.customer = frappe.get_doc({"doctype": "Customer", "customer_name": f"Tax {tag}",
			"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
			"territory": frappe.db.get_value("Territory", {"is_group": 0}, "name") or "All Territories",
			"quickbooks_id": f"k{tag}"}).insert(ignore_permissions=True).name
		from quickbooks_connector.core.settings import get_settings

		settings = frappe._dict(get_settings().as_dict())
		settings.update({"company": CO, "sync_classes": 0, "sync_locations": 0, "us_sales_tax_code": "2"})
		self.ctx = pull_context.PullContext(self.api, settings)

	def _record(self, qty, lines, code=None):
		"""A QuickBooks Invoice: qty x 50 and the given (rate id, amount) tax lines."""
		tax = flt(sum(amount for _rate, amount in lines), 2)
		detail = {"TotalTax": tax, "TaxLine": [{"Amount": amount, "DetailType": "TaxLineDetail",
			"TaxLineDetail": {"TaxRateRef": {"value": rate}, "PercentBased": True, "TaxPercent": 1}} for rate, amount in lines]}
		if code:
			detail["TxnTaxCodeRef"] = {"value": code}
		return {"Id": "9100", "SyncToken": "1", "TxnDate": today(), "DueDate": today(), "CurrencyRef": {"value": "USD"},
			"CustomerRef": {"value": frappe.db.get_value("Customer", self.customer, "quickbooks_id")},
			"TotalAmt": flt(qty * 50 + tax, 2), "TxnTaxDetail": detail,
			"Line": [{"DetailType": "SalesItemLineDetail", "Amount": qty * 50, "SalesItemLineDetail": {
				"ItemRef": {"value": frappe.db.get_value("Item", self.item, "quickbooks_id"), "name": self.item},
				"Qty": qty, "UnitPrice": 50, "TaxCodeRef": {"value": "TAX"}}}]}

	def _rows(self, doc):
		return [(r.account_head, flt(r.tax_amount)) for r in doc.taxes]

	# -- push ----------------------------------------------------------------

	def test_push_sends_the_templates_tax_code(self):
		doc = SimpleNamespace(taxes_and_charges=self.template)
		self.assertEqual(qb_tax.template_tax_code(doc, self.api), self.code_id)
		payload, settings = {}, SimpleNamespace(region="US", us_uses_ast=1, us_sales_tax_code="2")
		with mock.patch.object(qb_tax, "is_us", return_value=True), mock.patch.object(qb_tax, "us_is_taxed", return_value=True), \
				mock.patch.object(qb_tax, "us_total_tax", return_value=13.5):
			qb_tax.apply_sales_tax(payload, doc, settings, api=self.api)
		self.assertEqual(payload["TxnTaxDetail"], {"TxnTaxCodeRef": {"value": self.code_id}, "TotalTax": 13.5})

	def test_push_falls_back_to_the_setting(self):
		other = frappe.get_value("Sales Taxes and Charges Template", {"company": CO, "title": ["not like", "QBO - %"]})
		self.assertIsNone(qb_tax.template_tax_code(SimpleNamespace(taxes_and_charges=other), self.api))
		self.assertIsNone(qb_tax.template_tax_code(SimpleNamespace(taxes_and_charges=self.template), None))
		inactive = FakeApi({self.code_id: {"Id": self.code_id, "Name": self.code_name, "TaxGroup": True, "Active": False}})
		self.assertIsNone(qb_tax.template_tax_code(SimpleNamespace(taxes_and_charges=self.template), inactive))

	# -- pull ----------------------------------------------------------------

	def test_pull_maps_tax_lines_to_the_template_of_the_code(self):
		record = self._record(5, [(self.rates[1], 2.5), (self.rates[0], 15.63)], code=self.code_id)
		doc = self.ctx.build(pull_specs.SPECS["Invoice"], record)
		doc.insert(ignore_permissions=True)
		self.assertEqual(doc.taxes_and_charges, self.template)
		self.assertEqual(self._rows(doc), [(self.state, 15.63), (self.county, 2.5)])  # template order
		self.assertEqual(flt(doc.grand_total), record["TotalAmt"])

	def test_rate_outside_the_template_keeps_one_row_per_line(self):
		record = self._record(5, [(self.rates[0], 15.63)], code=self.code_id)
		record["TxnTaxDetail"]["TaxLine"].append({"Amount": 1, "DetailType": "TaxLineDetail",
			"TaxLineDetail": {"TaxRateRef": {"value": "zz"}, "TaxPercent": 1}})
		record["TxnTaxDetail"]["TotalTax"] = 16.63
		record["TotalAmt"] = 266.63
		with mock.patch.object(self.ctx, "tax_rate", return_value=("Other", 1)), \
				mock.patch.object(self.ctx, "ensure_tax_account", return_value=self.county):
			doc = self.ctx.build(pull_specs.SPECS["Invoice"], record)
		self.assertFalse(doc.taxes_and_charges)
		self.assertEqual(len(doc.taxes), 2)

	def test_amendment_on_another_code_splits_the_tax_over_the_template(self):
		"""ACC-SINV-2026-00346: pushed with code 2 (8 %), Qty 4 -> 5 in QuickBooks, tax 18.49."""
		si = frappe.get_doc({"doctype": "Sales Invoice", "company": CO, "customer": self.customer, "posting_date": today(),
			"due_date": today(), "taxes_and_charges": self.template, "items": [{"item_code": self.item, "qty": 4, "rate": 50}]})
		si.flags.ignore_permissions = True
		si.set_missing_values()
		si.set_taxes()
		si.insert()
		si.submit()
		si.flags.from_quickbooks = True
		si.cancel()
		# the setting's code 2 has its own template (as "QBO - California - UTC" on site1); the invoice's wins
		frappe.get_doc({"doctype": "Sales Taxes and Charges Template", "title": "QBO - California", "company": CO,
			"taxes": [{"charge_type": "On Net Total", "account_head": self.county, "description": "California", "rate": 8}]}
			).insert(ignore_permissions=True)
		record = self._record(5, [("3", 18.49)], code="2")
		new = self.ctx.build(pull_specs.SPECS["Invoice"], record, amended_from=si.name)
		new.insert(ignore_permissions=True)
		self.assertEqual(new.taxes_and_charges, self.template)
		self.assertEqual(self._rows(new), [(self.state, 15.94), (self.county, 2.55)])  # 18.49 x 6.25/7.25 = 15.94, the rest
		self.assertEqual(flt(new.total_taxes_and_charges), 18.49)
		self.assertEqual(flt(new.grand_total), record["TotalAmt"])

	def test_a_code_chosen_in_quickbooks_wins_over_the_old_template(self):
		"""Not the setting's code: the accountant picked another code in QuickBooks."""
		other = frappe.get_doc({"doctype": "Sales Taxes and Charges Template", "title": "QBO - Tucson-TEST", "company": CO,
			"taxes": [{"charge_type": "On Net Total", "account_head": self.county, "description": "Tucson", "rate": 8.7}]}
			).insert(ignore_permissions=True).name
		self.api.codes["3"] = {"Id": "3", "Name": "Tucson-TEST", "TaxGroup": True, "Active": True}
		original = SimpleNamespace(taxes_and_charges=self.template, get=lambda field: self.template)
		template, rows = self.ctx.template_tax_rows(self._record(5, [(self.rates[1], 21.75)], code="3"), 1, original)
		self.assertEqual((template, [(r["account_head"], r["tax_amount"]) for r in rows]), (other, [(self.county, 21.75)]))

