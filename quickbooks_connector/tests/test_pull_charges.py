# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""#70: a Sales Invoice pushed with freight (a charge row), a tax template and
a discount is not amended when only its SyncToken changed in QuickBooks
(for example a payment applied to it). When it really is edited, the
amendment keeps the template, the tax rows and the discount if QuickBooks
has the same tax, charges and discount; else the rows come from QuickBooks,
with the freight as a taxes-table row, not an item row.

Real ERPNext documents on the test site, rolled back after each test.
QuickBooks is not called: the record is built as the push sends it.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.utils import flt, today

from quickbooks_connector.tax import totals as qb_totals
from quickbooks_connector.pull import context as pull_context
from quickbooks_connector.pull import edits as pull_edits
from quickbooks_connector.pull import specs as pull_specs

CO = "US Test Co"
TEMPLATE = "US ST 6.25% - UTC"
FREIGHT = "Freight and Forwarding Charges - UTC"


class FakeApi:
	"""Fails on any QuickBooks call."""

	def make_request(self, endpoint, **kwargs):
		"""
		Fail the test: the pull must not call QuickBooks here.

		Parameters:
			endpoint (str, required): The endpoint.

		Returns:
			None
		"""
		raise AssertionError(f"unexpected QuickBooks call {endpoint}")


class TestPushedInvoiceCharges(unittest.TestCase):
	def setUp(self):
		if not all(frappe.db.exists(dt, name) for dt, name in (("Company", CO), ("Account", FREIGHT),
				("Sales Taxes and Charges Template", TEMPLATE))):
			self.skipTest(f"needs {CO}, {TEMPLATE} and {FREIGHT}")
		frappe.flags.in_quickbooks_pull = True
		self.addCleanup(setattr, frappe.flags, "in_quickbooks_pull", False)
		self.addCleanup(frappe.db.rollback)
		for p in (mock.patch("quickbooks_connector.pull.edits.extras_pushed", return_value=True),
				mock.patch("quickbooks_connector.core.sync_log.log_action")):
			p.start()
			self.addCleanup(p.stop)
		tag = frappe.generate_hash(length=6)
		self.item = frappe.get_doc({"doctype": "Item", "item_code": f"HOSE-{tag}", "item_group": "All Item Groups",
			"stock_uom": "Nos", "is_stock_item": 0, "quickbooks_id": f"i{tag}"}).insert(ignore_permissions=True).name
		self.customer = frappe.get_doc({"doctype": "Customer", "customer_name": f"Sunrise {tag}",
			"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
			"territory": frappe.db.get_value("Territory", {"is_group": 0}, "name") or "All Territories",
			"quickbooks_id": f"c{tag}"}).insert(ignore_permissions=True).name
		self.si = self._invoice()
		from quickbooks_connector.core.settings import get_settings

		settings = frappe._dict(get_settings().as_dict())
		settings.update({"company": CO, "sync_classes": 0, "sync_locations": 0})
		self.ctx = pull_context.PullContext(FakeApi(), settings)

	def _invoice(self):
		"""4 x 50, template TEMPLATE, freight 15 (Actual), discount 20 on the grand total; submitted."""
		si = frappe.get_doc({"doctype": "Sales Invoice", "company": CO, "customer": self.customer,
			"posting_date": today(), "due_date": today(), "currency": "USD", "taxes_and_charges": TEMPLATE,
			"apply_discount_on": "Grand Total", "discount_amount": 20,
			"items": [{"item_code": self.item, "qty": 4, "rate": 50}]})
		si.flags.ignore_permissions = True
		si.set_missing_values()
		si.set_taxes()
		si.append("taxes", {"charge_type": "Actual", "account_head": FREIGHT, "description": "Freight and Forwarding Charges",
			"tax_amount": 15, "cost_center": frappe.get_cached_value("Company", CO, "cost_center")})
		si.insert()
		si.submit()
		return si

	def _record(self, tax=None, freight=15, total=None, token="1"):
		"""The QuickBooks Invoice as the push sends self.si (qb_totals: charge line, discount line, tax)."""
		si = self.si
		tax = pull_edits.erp_tax(si) if tax is None else tax
		return {"Id": "9001", "SyncToken": token, "TxnDate": str(si.posting_date), "DueDate": str(si.due_date),
			"CurrencyRef": {"value": "USD"}, "CustomerRef": {"value": f"{frappe.db.get_value('Customer', self.customer, 'quickbooks_id')}"},
			"DocNumber": si.name, "TotalAmt": flt(si.grand_total) if total is None else total,
			"TxnTaxDetail": {"TotalTax": tax},
			"Line": [
				{"DetailType": "SalesItemLineDetail", "Amount": 200, "Description": self.item,
					"SalesItemLineDetail": {"ItemRef": {"value": frappe.db.get_value("Item", self.item, "quickbooks_id"),
						"name": self.item}, "Qty": 4, "UnitPrice": 50, "TaxCodeRef": {"value": "TAX"}}},
				{"DetailType": "SalesItemLineDetail", "Amount": freight, "Description": "Freight and Forwarding Charges",
					"SalesItemLineDetail": {"ItemRef": {"value": "777", "name": "ERPNext charge - Freight and Forwarding Charges"},
						"ItemAccountRef": {"value": "79", "name": "Sales of Product Income"}, "Qty": 1, "UnitPrice": freight,
						"TaxCodeRef": {"value": "NON"}}},
				{"DetailType": "SubTotalLineDetail", "Amount": 200 + freight, "SubTotalLineDetail": {}},
				{"DetailType": "DiscountLineDetail", "Amount": qb_totals.sales_discount(si),
					"DiscountLineDetail": {"PercentBased": False}}]}

	# -- the edit check ------------------------------------------------------

	def test_payment_only_is_not_an_edit(self):
		"""ACC-SINV-2026-00330: a payment raised the SyncToken; nothing else changed."""
		self.assertEqual(pull_edits.erp_tax(self.si), flt(flt(self.si.total_taxes_and_charges) - 15, 2))
		self.assertEqual(pull_edits.financial_changes(self.si, self._record()), [])

	def test_real_tax_edit_is_found(self):
		record = self._record(tax=pull_edits.erp_tax(self.si) + 1, total=flt(self.si.grand_total) + 1)
		self.assertEqual(pull_edits.financial_changes(self.si, record), ["tax", "total"])

	def test_freight_edit_is_found(self):
		record = self._record(freight=20, total=flt(self.si.grand_total) + 5)
		self.assertEqual(pull_edits.financial_changes(self.si, record), ["lines", "total"])

	def test_tax_check_leaves_out_the_freight(self):
		self.assertEqual(pull_edits.check_totals(self.si, self._record()), "")

	# -- the amendment -------------------------------------------------------

	def _amend(self, record):
		self.si.reload()
		self.si.flags.from_quickbooks = True
		self.si.cancel()
		new = self.ctx.build(pull_specs.SPECS["Invoice"], record, amended_from=self.si.name)
		new.insert(ignore_permissions=True)
		return new

	def test_amendment_keeps_template_rows_and_discount(self):
		new = self._amend(self._record())
		self.assertEqual(new.taxes_and_charges, TEMPLATE)
		self.assertEqual((new.apply_discount_on, flt(new.discount_amount)), ("Grand Total", 20))
		self.assertEqual([(r.charge_type, r.account_head, flt(r.tax_amount_after_discount_amount)) for r in new.taxes],
			[(r.charge_type, r.account_head, flt(r.tax_amount_after_discount_amount)) for r in self.si.taxes])
		self.assertEqual([r.item_code for r in new.items], [self.item])
		self.assertEqual(flt(new.grand_total), flt(self.si.grand_total))

	def test_changed_tax_keeps_the_template_with_the_quickbooks_amount_and_freight_as_a_tax_row(self):
		"""#79: QuickBooks tax on another code; the template's row gets the QuickBooks total."""
		record = self._record(tax=pull_edits.erp_tax(self.si) + 1, total=flt(self.si.grand_total) + 1)
		record["TxnTaxDetail"]["TaxLine"] = [{"Amount": record["TxnTaxDetail"]["TotalTax"], "DetailType": "TaxLineDetail",
			"TaxLineDetail": {"TaxPercent": 8}}]
		new = self._amend(record)
		self.assertEqual(new.taxes_and_charges, TEMPLATE)
		self.assertEqual([r.item_code for r in new.items], [self.item])
		self.assertEqual([(r.account_head, flt(r.tax_amount)) for r in new.taxes],
			[(self.si.taxes[0].account_head, record["TxnTaxDetail"]["TotalTax"]), (FREIGHT, 15.0)])
		self.assertEqual(flt(new.grand_total), flt(record["TotalAmt"]))


class TestPushedExtrasUnit(unittest.TestCase):
	"""Bill write-off and invoice rounding (#70); the UK region is unchanged. No database rows."""

	def _changes(self, doc, record, spec, us=True):
		ids = {("Item", "W"): "21", ("Supplier", "V"): "77", ("Item", "KIT"): "42", ("Customer", "Bay"): "66"}
		with mock.patch("quickbooks_connector.pull.edits.extras_pushed", return_value=us), \
				mock.patch.object(frappe.db, "get_value", side_effect=lambda dt, name, field: ids[(dt, name)]):
			return pull_edits.financial_changes(doc, record, pull_specs.SPECS[spec])

	def _bill(self):
		doc = SimpleNamespace(doctype="Purchase Invoice", items=[SimpleNamespace(item_code="W", qty=4, amount=100)],
			total_taxes_and_charges=0, grand_total=100, write_off_amount=5, currency="USD",
			posting_date="2026-12-18", supplier="V", is_return=0)
		record = {"Line": [
			{"DetailType": "ItemBasedExpenseLineDetail", "Amount": 100, "ItemBasedExpenseLineDetail": {"ItemRef": {"value": "21"}, "Qty": 4}},
			{"DetailType": "AccountBasedExpenseLineDetail", "Amount": -5, "Description": "Write-off",
				"AccountBasedExpenseLineDetail": {"AccountRef": {"value": "90"}}}],
			"TotalAmt": 95, "TxnDate": "2026-12-18", "VendorRef": {"value": "77"}, "CurrencyRef": {"value": "USD"}}
		return doc, record

	def test_bill_write_off_after_a_bill_payment_is_not_an_edit(self):
		"""ACC-PINV-2026-00220: lines 100 and -5, balance 95."""
		doc, record = self._bill()
		self.assertEqual(self._changes(doc, record, "Bill"), [])
		record["Line"][0]["Amount"], record["TotalAmt"] = 120, 115
		self.assertEqual(self._changes(doc, record, "Bill"), ["lines", "total"])

	def test_invoice_rounding_line_is_not_an_edit(self):
		doc = SimpleNamespace(doctype="Sales Invoice", items=[SimpleNamespace(item_code="KIT", qty=1, amount=105.74)],
			total_taxes_and_charges=0, grand_total=105.74, rounded_total=106, rounding_adjustment=0.26,
			disable_rounded_total=0, currency="USD", posting_date="2026-12-18", customer="Bay", is_return=0)
		record = {"Line": [
			{"DetailType": "SalesItemLineDetail", "Amount": 105.74, "SalesItemLineDetail": {"ItemRef": {"value": "42"}, "Qty": 1}},
			{"DetailType": "SalesItemLineDetail", "Amount": 0.26, "Description": "Rounding adjustment",
				"SalesItemLineDetail": {"ItemRef": {"value": "5", "name": "ERPNext charge - Round Off"}, "Qty": 1}}],
			"TxnTaxDetail": {"TotalTax": 0}, "TotalAmt": 106, "TxnDate": "2026-12-18", "CustomerRef": {"value": "66"},
			"CurrencyRef": {"value": "USD"}}
		self.assertEqual(self._changes(doc, record, "Invoice"), [])

	def test_uk_region_compares_as_before(self):
		"""The push sends no write-off line outside the US: the bill total is the grand total."""
		doc, record = self._bill()
		record["Line"].pop()
		record["TotalAmt"] = 100
		self.assertEqual(self._changes(doc, record, "Bill", us=False), [])
