# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""The QuickBooks total of a pushed document equals the ERPNext total.

For each push builder, the test adds up what QuickBooks would book from the
payload (item lines - discount lines + sales tax, or the bill lines) and
compares it with the ERPNext rounded / grand total. QuickBooks and the
database are mocked; nothing is written.

Example: 2 x 50 = 100, 10 additional discount, 6% tax on 90 = 5.40, grand
total 95.40. QuickBooks must show 95.40, not 105.40.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.utils import flt

from quickbooks_connector.purchases import bill_push as bill_push
from quickbooks_connector.purchases import manual as purchase_manual
from quickbooks_connector.sales import invoice_push as invoice_push
from quickbooks_connector.sales import manual as sales_manual
from quickbooks_connector.tax import totals as qb_totals
from quickbooks_connector.tests.utils import FREIGHT_ACCOUNT, TAX_ACCOUNT, Capture, make_pi, make_settings, make_si

US = dict(qb_region="US", us_uses_ast=1, us_sales_tax_code="5")
ROUND_OFF = "Round Off - TC"
WRITE_OFF = "Write Off - TC"


def row(code="ITEM-1", qty=2, rate=50.0, net_amount=None, expense_account="Cost of Goods Sold - TC"):
	"""An item row with ERPNext's amount (before the invoice discount) and net_amount (after)."""
	amount = qty * rate
	return SimpleNamespace(item_code=code, item_name=f"{code} name", description=f"{code} description", qty=qty,
		rate=rate, amount=amount, net_amount=amount if net_amount is None else net_amount,
		net_rate=(amount if net_amount is None else net_amount) / qty, expense_account=expense_account,
		income_account="Sales - TC", cost_center=None)


def tax(amount, account=TAX_ACCOUNT, rate=0, category="Total", add_deduct="Add"):
	"""A taxes-table row: sales tax on a Tax account, or a charge (freight) on another account."""
	return SimpleNamespace(rate=rate, tax_amount=amount, tax_amount_after_discount_amount=amount,
		account_head=account, charge_type="Actual", description=account, category=category,
		add_deduct_tax=add_deduct, cost_center=None)


def totals(items, taxes, discount=0.0, rounding=0.0, write_off=0.0):
	"""ERPNext totals of a document, the way ERPNext computes them."""
	total = sum(i.amount for i in items)
	net_total = sum(i.net_amount for i in items)
	grand = net_total + sum(t.tax_amount if t.add_deduct_tax == "Add" else -t.tax_amount
		for t in taxes if t.category != "Valuation")
	return dict(items=items, taxes=taxes, total=total, net_total=net_total, discount_amount=discount,
		apply_discount_on="Net Total", additional_discount_account=None, grand_total=flt(grand, 2),
		rounding_adjustment=rounding, rounded_total=flt(grand + rounding, 2) if rounding else 0,
		write_off_amount=write_off, write_off_account=WRITE_OFF if write_off else None,
		total_taxes_and_charges=sum(t.tax_amount for t in taxes), company="Test Co", currency="USD",
		conversion_rate=1)


def discounted():
	"""100 of items, 10 discount, 6% tax on 90."""
	return totals([row(net_amount=90.0)], [tax(5.4, rate=6)], discount=10.0)


def with_freight():
	"""100 of items, 6% tax, 15 freight (a charge on a non-tax account)."""
	return totals([row()], [tax(6.0, rate=6), tax(15.0, account=FREIGHT_ACCOUNT)])


def rounded():
	"""99.75 + 6% tax = 105.74, rounded to 106 (+0.26)."""
	return totals([row(qty=1, rate=99.75)], [tax(5.99, rate=6)], rounding=0.26)


def expected(doc, sign=1):
	"""The ERPNext total QuickBooks must show (positive)."""
	return abs(flt((doc.rounded_total or doc.grand_total) - flt(getattr(doc, "write_off_amount", 0)), 2))


def sales_total(payload):
	"""What QuickBooks books from an Invoice / SalesReceipt / CreditMemo payload."""
	lines = sum(flt(l["Amount"]) for l in payload["Line"] if l["DetailType"] == "SalesItemLineDetail")
	discount = sum(flt(l["Amount"]) for l in payload["Line"] if l["DetailType"] == "DiscountLineDetail")
	return flt(lines - discount + flt((payload.get("TxnTaxDetail") or {}).get("TotalTax")), 2)


def bill_total(payload):
	"""What QuickBooks books from a Bill / VendorCredit payload."""
	return flt(sum(flt(l["Amount"]) for l in payload["Line"]), 2)


def negate(values):
	"""A return of the same document: every amount negative, as ERPNext stores it."""
	for i in values["items"]:
		i.qty, i.amount, i.net_amount = -i.qty, -i.amount, -i.net_amount
	for t in values["taxes"]:
		t.tax_amount, t.tax_amount_after_discount_amount = -t.tax_amount, -t.tax_amount_after_discount_amount
	for key in ("total", "net_total", "discount_amount", "grand_total", "rounding_adjustment", "rounded_total",
			"total_taxes_and_charges"):
		values[key] = -values[key]
	return values


class PushBase(unittest.TestCase):
	"""Runs a builder with QuickBooks and the database mocked."""

	def setUp(self):
		patches = {
			"quickbooks_connector.masters.accounts.qbo_account_for": dict(side_effect=lambda api, s, acc, create=False:
				{"Id": {ROUND_OFF: "91", WRITE_OFF: "92", FREIGHT_ACCOUNT: "93"}.get(acc, "94")}),
			"frappe.get_cached_value": dict(side_effect=lambda dt, name, field=None:
				{"round_off_account": ROUND_OFF, "default_currency": "USD"}.get(field)),
			"quickbooks_connector.tax.totals.charge_item": dict(return_value="95"),
		}
		for target, kwargs in patches.items():
			p = mock.patch(target, **kwargs)
			p.start()
			self.addCleanup(p.stop)

	def push(self, builder, doc, region="US"):
		settings = make_settings(**US) if region == "US" else make_settings()
		with Capture(settings) as cap:
			cap.docs[("Sales Invoice", doc.name)] = doc
			cap.docs[("Purchase Invoice", doc.name)] = doc
			if builder in ("invoice", "salesreceipt"):
				invoice_push.create_qb_invoice_from_sales_invoice(doc)
			elif builder == "amend_invoice":
				result = sales_manual.manual_amend_invoice(doc.name)
				self.assertTrue(result["success"], result)
				builder = "invoice"
			elif builder == "amend_bill":
				result = purchase_manual.manual_amend_bill(doc.name)
				self.assertTrue(result["success"], result)
				builder = "bill"
			elif builder == "creditmemo":
				result = sales_manual.manual_create_credit_memo(doc.name)
				self.assertTrue(result["success"], result)
			elif builder == "bill":
				bill_push.create_qb_bill_from_purchase_invoice(doc)
			elif builder == "vendorcredit":
				result = purchase_manual.manual_create_vendor_credit(doc.name)
				self.assertTrue(result["success"], result)
			return cap.posted(builder)


class TestSalesInvoiceTotal(PushBase):
	def test_discount_line_after_the_items(self):
		doc = make_si(rate=0, **discounted())
		payload = self.push("invoice", doc)
		self.assertEqual(sales_total(payload), expected(doc))  # 95.40, sandbox P2
		self.assertEqual(payload["Line"][-1], {"DetailType": "DiscountLineDetail", "Amount": 10.0,
			"DiscountLineDetail": {"PercentBased": False}})
		self.assertTrue(payload["ApplyTaxAfterDiscount"])

	def test_discount_on_grand_total_lowers_tax_too(self):
		# ERPNext: total 100, net 90.57, tax 6.00 -> 5.43 after the discount, grand total 96.00
		values = totals([row(net_amount=90.57)], [tax(6.0, rate=6)], discount=10.0)
		values["taxes"][0].tax_amount_after_discount_amount = 5.43
		values.update(apply_discount_on="Grand Total", grand_total=96.0)
		payload = self.push("invoice", make_si(rate=0, **values))
		self.assertEqual(payload["Line"][-1]["Amount"], 9.43)
		self.assertEqual(sales_total(payload), 96.0)

	def test_discount_account_is_sent_when_set(self):
		doc = make_si(rate=0, **discounted())
		doc.additional_discount_account = FREIGHT_ACCOUNT
		payload = self.push("invoice", doc)
		self.assertEqual(payload["Line"][-1]["DiscountLineDetail"]["DiscountAccountRef"], {"value": "93"})

	def test_no_discount_no_line(self):
		payload = self.push("invoice", make_si(rate=0, **totals([row()], [tax(6.0, rate=6)])))
		self.assertNotIn("ApplyTaxAfterDiscount", payload)
		self.assertEqual([l["DetailType"] for l in payload["Line"]], ["SalesItemLineDetail"])

	def test_sales_receipt(self):
		doc = make_si(rate=0, is_pos=1, outstanding_amount=0, payments=[SimpleNamespace(account="Cash - TC", amount=95.4,
			mode_of_payment="Cash")], **discounted())
		with mock.patch("quickbooks_connector.masters.accounts.payment_method_for", return_value=None):
			payload = self.push("salesreceipt", doc)
		self.assertEqual(sales_total(payload), expected(doc))

	def test_amended_invoice(self):
		doc = make_si(rate=0, amended_from="SINV-0000", **discounted())
		self.assertEqual(sales_total(self.push("amend_invoice", doc)), expected(doc))

	def test_uk_is_unchanged(self):
		doc = make_si(rate=0, **discounted())
		payload = self.push("invoice", doc, region="UK")
		self.assertNotIn("ApplyTaxAfterDiscount", payload)
		self.assertEqual(len(payload["Line"]), 1)


class TestCreditNoteTotal(PushBase):
	def test_discount(self):
		doc = make_si(rate=0, is_return=1, **negate(discounted()))
		payload = self.push("creditmemo", doc)
		self.assertEqual(payload["Line"][-1]["Amount"], 10.0)
		self.assertEqual(sales_total(payload), expected(doc))


class TestBillTotal(PushBase):
	def test_discount_lines_at_net_amount(self):
		doc = make_pi(rate=0, **discounted())
		payload = self.push("bill", doc)
		self.assertEqual(bill_total(payload), expected(doc))  # sandbox P5: a Bill takes no discount line
		self.assertNotIn("DiscountLineDetail", [l["DetailType"] for l in payload["Line"]])

	def test_amended_bill(self):
		doc = make_pi(rate=0, amended_from="PINV-0000", **discounted())
		self.assertEqual(bill_total(self.push("amend_bill", doc)), expected(doc))


class TestDebitNoteTotal(PushBase):
	def test_discount(self):
		doc = make_pi(rate=0, is_return=1, **negate(discounted()))
		self.assertEqual(bill_total(self.push("vendorcredit", doc)), expected(doc))


class TestCharges(PushBase):
	"""Freight and other Taxes-table rows that are not sales tax (#50)."""

	def test_invoice_charge_line(self):
		doc = make_si(rate=0, **with_freight())
		payload = self.push("invoice", doc)
		self.assertEqual(sales_total(payload), expected(doc))  # 121.00
		self.assertEqual(payload["Line"][-1], {"DetailType": "SalesItemLineDetail", "Amount": 15.0,
			"Description": FREIGHT_ACCOUNT, "SalesItemLineDetail": {"ItemRef": {"value": "95"}, "Qty": 1,
			"UnitPrice": 15.0, "TaxCodeRef": {"value": "NON"}}})

	def test_credit_note_and_amended_invoice(self):
		doc = make_si(rate=0, is_return=1, **negate(with_freight()))
		self.assertEqual(sales_total(self.push("creditmemo", doc)), expected(doc))
		doc = make_si(rate=0, amended_from="SINV-0000", **with_freight())
		self.assertEqual(sales_total(self.push("amend_invoice", doc)), expected(doc))

	def test_bill_account_line(self):
		doc = make_pi(rate=0, **with_freight())
		payload = self.push("bill", doc)
		self.assertEqual(bill_total(payload), expected(doc))
		self.assertEqual(payload["Line"][-1]["AccountBasedExpenseLineDetail"], {"AccountRef": {"value": "93"}})

	def test_debit_note_and_amended_bill(self):
		doc = make_pi(rate=0, is_return=1, **negate(with_freight()))
		self.assertEqual(bill_total(self.push("vendorcredit", doc)), expected(doc))
		doc = make_pi(rate=0, amended_from="PINV-0000", **with_freight())
		self.assertEqual(bill_total(self.push("amend_bill", doc)), expected(doc))

	def test_deduct_row_is_negative_and_valuation_row_left_out(self):
		values = totals([row()], [tax(15.0, account=FREIGHT_ACCOUNT, add_deduct="Deduct"),
			tax(7.0, account=FREIGHT_ACCOUNT, category="Valuation")])
		doc = make_pi(rate=0, **values)
		payload = self.push("bill", doc)
		self.assertEqual([l["Amount"] for l in payload["Line"]], [100.0, -15.0])
		self.assertEqual(bill_total(payload), expected(doc))  # 85

	def test_uk_is_unchanged(self):
		payload = self.push("invoice", make_si(rate=0, **with_freight()), region="UK")
		self.assertEqual(len(payload["Line"]), 1)


class TestChargeItem(unittest.TestCase):
	"""The QuickBooks Service item for an ERPNext charge account."""

	def api(self, active=None, inactive=None):
		api = mock.Mock()

		def request(endpoint, method="GET", data=None, params=None):
			if endpoint == "query":
				rows = inactive if "Active = false" in params["query"] else active
				return {"QueryResponse": {"Item": rows} if rows else {}}
			return {"Item": {"Id": (data or {}).get("Id") or "61", "SyncToken": "1"}}

		api.make_request.side_effect = request
		return api

	def charge_item(self, api):
		with mock.patch("frappe.get_cached_value", return_value="Freight: In"), \
				mock.patch("quickbooks_connector.masters.accounts.qbo_account_for", return_value={"Id": "93"}):
			return qb_totals.charge_item(api, make_settings(**US), FREIGHT_ACCOUNT)

	def posted(self, api):
		return [c.kwargs["data"] for c in api.make_request.call_args_list if c.kwargs.get("method") == "POST"]

	def test_found_by_name_and_cached(self):
		api = self.api(active=[{"Id": "60", "SyncToken": "0", "IncomeAccountRef": {"value": "93"}}])
		self.assertEqual(self.charge_item(api), "60")
		self.assertEqual(self.charge_item(api), "60")
		self.assertEqual(api.make_request.call_count, 1)
		self.assertIn("Name = 'ERPNext charge - Freight- In'", api.make_request.call_args.kwargs["params"]["query"])

	def test_other_income_account_is_corrected(self):
		# changed in QuickBooks, or the ERPNext account now maps elsewhere: the P&L must follow ERPNext
		api = self.api(active=[{"Id": "60", "SyncToken": "2", "IncomeAccountRef": {"value": "8"}}])
		self.assertEqual(self.charge_item(api), "60")
		self.assertEqual(self.posted(api), [{"Id": "60", "SyncToken": "2", "sparse": True, "Active": True,
			"IncomeAccountRef": {"value": "93"}}])

	def test_inactive_item_is_made_active(self):
		api = self.api(inactive=[{"Id": "60", "SyncToken": "4", "IncomeAccountRef": {"value": "93"}}])
		self.assertEqual(self.charge_item(api), "60")
		self.assertEqual(self.posted(api), [{"Id": "60", "SyncToken": "4", "sparse": True, "Active": True,
			"IncomeAccountRef": {"value": "93"}}])

	def test_missing_item_is_created_on_the_charge_account(self):
		api = self.api()
		self.assertEqual(self.charge_item(api), "61")
		created = self.posted(api)[0]
		self.assertEqual((created["Name"], created["Type"], created["IncomeAccountRef"]),
			("ERPNext charge - Freight- In", "Service", {"value": "93"}))


class TestRounding(PushBase):
	"""The Rounding Adjustment, on the company's Round Off account (#51)."""

	def test_invoice_rounding_line(self):
		doc = make_si(rate=0, **rounded())
		payload = self.push("invoice", doc)
		self.assertEqual(sales_total(payload), expected(doc))  # 106.00
		self.assertEqual((payload["Line"][-1]["Amount"], payload["Line"][-1]["Description"]), (0.26, "Rounding adjustment"))

	def test_rounding_down_is_a_negative_line(self):
		values = totals([row(qty=1, rate=100.0)], [tax(6.4, rate=6.4)], rounding=-0.4)  # 106.40 -> 106.00
		doc = make_si(rate=0, **values)
		payload = self.push("invoice", doc)
		self.assertEqual(payload["Line"][-1]["Amount"], -0.4)  # sandbox P3: a negative line is accepted
		self.assertEqual(sales_total(payload), 106.0)

	def test_credit_note(self):
		doc = make_si(rate=0, is_return=1, **negate(rounded()))
		self.assertEqual(sales_total(self.push("creditmemo", doc)), expected(doc))

	def test_bill_and_debit_note(self):
		doc = make_pi(rate=0, **rounded())
		payload = self.push("bill", doc)
		self.assertEqual(bill_total(payload), expected(doc))
		self.assertEqual(payload["Line"][-1]["AccountBasedExpenseLineDetail"], {"AccountRef": {"value": "91"}})
		doc = make_pi(rate=0, is_return=1, **negate(rounded()))
		self.assertEqual(bill_total(self.push("vendorcredit", doc)), expected(doc))

	def test_amendments(self):
		doc = make_si(rate=0, amended_from="SINV-0000", **rounded())
		self.assertEqual(sales_total(self.push("amend_invoice", doc)), expected(doc))
		doc = make_pi(rate=0, amended_from="PINV-0000", **rounded())
		self.assertEqual(bill_total(self.push("amend_bill", doc)), expected(doc))

	def test_no_round_off_account_is_a_missing_mapping(self):
		with mock.patch("frappe.get_cached_value", return_value=None):
			with self.assertRaises(frappe.ValidationError) as caught:
				qb_totals.rounding(SimpleNamespace(rounding_adjustment=0.26, is_return=0, company="Test Co", name="SINV-1"))
		self.assertIn("missing mapping", str(caught.exception))


class TestWriteOff(PushBase):
	"""A Purchase Invoice write-off: the Bill balance equals the ERPNext outstanding (#52)."""

	def written_off(self):
		return totals([row()], [tax(6.0, rate=6)], write_off=6.0)

	def test_bill(self):
		doc = make_pi(rate=0, **self.written_off())
		payload = self.push("bill", doc)
		self.assertEqual(bill_total(payload), expected(doc))  # 100, sandbox P6
		self.assertEqual((payload["Line"][-1]["Amount"], payload["Line"][-1]["AccountBasedExpenseLineDetail"]),
			(-6.0, {"AccountRef": {"value": "92"}}))

	def test_amended_bill(self):
		doc = make_pi(rate=0, amended_from="PINV-0000", **self.written_off())
		self.assertEqual(bill_total(self.push("amend_bill", doc)), expected(doc))

	def test_debit_note(self):
		values = negate(self.written_off())
		values["write_off_amount"] = -6.0
		doc = make_pi(rate=0, is_return=1, **values)
		self.assertEqual(bill_total(self.push("vendorcredit", doc)), expected(doc))  # 100

	def test_company_write_off_account_when_the_invoice_has_none(self):
		doc = make_pi(rate=0, **self.written_off())
		doc.write_off_account = None
		with mock.patch("frappe.get_cached_value", return_value=WRITE_OFF):
			payload = self.push("bill", doc)
		self.assertEqual(payload["Line"][-1]["AccountBasedExpenseLineDetail"], {"AccountRef": {"value": "92"}})
