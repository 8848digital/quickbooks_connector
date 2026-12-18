# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Make the QuickBooks total of a pushed invoice or bill equal the ERPNext total.

The item lines alone miss what ERPNext adds or takes off below them. US region
only: UK payloads stay exactly as they were (tests/test_uk_payload_snapshot).

| ERPNext                         | QuickBooks Invoice / SalesReceipt / CreditMemo | QuickBooks Bill / VendorCredit        |
|---------------------------------|------------------------------------------------|---------------------------------------|
| Additional Discount             | DiscountLineDetail, tax after the discount     | lines at net_amount (bills take no    |
|                                 | (ApplyTaxAfterDiscount)                         | discount line: sandbox error 2020)    |

Example: 2 x 50 = 100, discount 10, 6% tax on 90. ERPNext grand total 95.40;
QuickBooks gets 100 - 10 + 5.40 = 95.40 (sandbox, 18 Dec).
"""

from frappe.utils import flt

from quickbooks_connector import qb_tax


def applies(settings):
	"""
	Whether the lines below the items are sent: US region only.

	Parameters:
		settings (Document, required): Quickbooks Setting.

	Returns:
		bool: True for the US region.
	"""
	return qb_tax.is_us(settings)


def sign(doc):
	"""
	-1 for a return, whose ERPNext amounts are negative while the QuickBooks
	CreditMemo / VendorCredit lines are positive; else 1.

	Parameters:
		doc (Document, required): The Sales or Purchase Invoice.

	Returns:
		int: 1 or -1.
	"""
	return -1 if getattr(doc, "is_return", 0) else 1


def sales_discount(doc):
	"""
	The Additional Discount before tax, as a positive amount.

	ERPNext keeps it as total - net_total: with "Apply Additional Discount On"
	Grand Total, part of the discount lowers the tax instead, and the tax
	sent (tax_amount_after_discount_amount) already has that part.

	Parameters:
		doc (Document, required): The Sales Invoice.

	Returns:
		float: The discount, 0 when there is none.
	"""
	if not flt(getattr(doc, "discount_amount", 0)):
		return 0.0
	return abs(flt(flt(getattr(doc, "total", 0)) - flt(getattr(doc, "net_total", 0)), 2))


def apply_sales_discount(payload, doc, settings, api):
	"""
	Add the Additional Discount to an Invoice / SalesReceipt / CreditMemo
	payload as a discount line; tax is worked out after the discount.

	Parameters:
		payload (dict, required): The payload; changed in place.
		doc (Document, required): The Sales Invoice.
		settings (Document, required): Quickbooks Setting.
		api (QuickBooksAPI, optional): QuickBooks client, for the discount account.

	Returns:
		dict: The payload.
	"""
	amount = sales_discount(doc) if applies(settings) else 0
	if not amount:
		return payload
	detail = {"PercentBased": False}
	account = getattr(doc, "additional_discount_account", None)
	if account and api:
		from quickbooks_connector import qb_accounts

		detail["DiscountAccountRef"] = {"value": str(qb_accounts.qbo_account_for(api, settings, account, create=True)["Id"])}
	payload["Line"].append({"DetailType": "DiscountLineDetail", "Amount": amount, "DiscountLineDetail": detail})
	payload["ApplyTaxAfterDiscount"] = True
	return payload


def purchase_amount(row, doc, settings):
	"""
	The amount of a Bill / VendorCredit line: after the Additional Discount
	(net_amount) when the invoice has one, else the row amount.

	Parameters:
		row (Document, required): The Purchase Invoice Item.
		doc (Document, required): The Purchase Invoice.
		settings (Document, required): Quickbooks Setting.

	Returns:
		float: The amount, with the row's sign.
	"""
	if applies(settings) and flt(getattr(doc, "discount_amount", 0)) and getattr(row, "net_amount", None) is not None:
		return flt(row.net_amount, 2)
	return float(row.amount or 0)
