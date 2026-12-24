# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Tax rows of an amendment from QuickBooks: keep the ERPNext template and
rows when QuickBooks has the same tax, else split the tax over the
template."""

import frappe
from frappe.utils import flt

from quickbooks_connector.tax import masters as qb_tax_masters
from quickbooks_connector.pull import edits as pull_edits
from quickbooks_connector.pull import specs as pull_specs


def keep_erpnext_taxes(doc, original, record):
	"""
	An amendment from QuickBooks keeps the Sales Taxes and Charges Template,
	the taxes table and the discount of the cancelled invoice when QuickBooks
	has the same tax, charges and discount, and ERPNext works out the same
	total from them. Otherwise the rows the pull made from QuickBooks stay
	(template_tax_rows; charges as Actual rows).

	Example: ACC-SINV-2026-00330 (four California rows, freight 15, discount
	20 on the grand total) edited in QuickBooks: the amendment has the same
	template, rows and discount.

	Parameters:
		doc (Document, required): The amendment built from QuickBooks; changed in place.
		original (Document, required): The cancelled invoice.
		record (dict, required): The QuickBooks record.

	Returns:
		bool: True when the ERPNext taxes were kept.
	"""
	from quickbooks_connector.tax import totals as qb_totals

	if not original.get("taxes"):
		return False
	qbo_tax = pull_edits._money((record.get("TxnTaxDetail") or {}).get("TotalTax"))
	qbo_charges = sorted(pull_edits._money(line.get("Amount")) for line in record.get("Line", []) if pull_edits.charge_label(line))
	qbo_discount = pull_edits._money(sum(flt(line.get("Amount")) for line in record.get("Line", [])
		if line.get("DetailType") == "DiscountLineDetail"))
	if abs(qbo_tax - pull_edits.erp_tax(original)) > 0.01 or qbo_charges != sorted(pull_edits._erp_charges(original, pull_specs.SPECS["Invoice"])) \
			or abs(qbo_discount - pull_edits._money(qb_totals.sales_discount(original))) > 0.01:
		return False
	pulled = ([r.as_dict() for r in doc.taxes], doc.get("apply_discount_on"), doc.get("discount_amount"),
		doc.get("taxes_and_charges"))
	doc.set("taxes", [])
	for row in original.taxes:
		doc.append("taxes", {field: row.get(field) for field in KEPT_TAX_FIELDS if row.get(field) is not None})
	for field in ("taxes_and_charges", "tax_category", "apply_discount_on", "additional_discount_percentage",
			"discount_amount", "additional_discount_account", "disable_rounded_total"):
		doc.set(field, original.get(field))
	try:
		doc.calculate_taxes_and_totals()
		kept = abs(pull_edits.erp_total(doc) - pull_edits._money(record.get("TotalAmt"))) <= 0.01
	except Exception:
		frappe.clear_messages()
		kept = False
	if not kept:
		doc.set("taxes", [])
		for row in pulled[0]:
			doc.append("taxes", {k: v for k, v in row.items() if k in KEPT_TAX_FIELDS and v is not None})
		doc.update({"taxes_and_charges": pulled[3], "additional_discount_percentage": 0, "disable_rounded_total": 1,
			"apply_discount_on": pulled[1], "discount_amount": pulled[2]})
	return kept


def template_rows_for_lines(template, lines, sign, company):
	"""
	Tax rows on a template's accounts for QuickBooks tax lines: each line
	goes on the template row whose account the Entity Map links to the
	line's tax rate (qb_tax_masters), with the QuickBooks amount; rows in the
	template's order. None when a line's rate has no row in the template.

	Parameters:
		template (str, required): Sales Taxes and Charges Template.
		lines (list, required): QuickBooks TaxLine entries with an amount.
		sign (int, required): -1 for a return, else 1.
		company (str, required): The company.

	Returns:
		list | None: The rows.
	"""
	rows = frappe.get_all("Sales Taxes and Charges", filters={"parent": template,
		"parenttype": "Sales Taxes and Charges Template"}, fields=["account_head", "description", "cost_center"],
		order_by="idx")
	amounts = {}
	for line in lines:
		rate_id = ((line.get("TaxLineDetail") or {}).get("TaxRateRef") or {}).get("value")
		account = qb_tax_masters.mapped_account(rate_id, company) if rate_id else None
		if not account or account not in {row.account_head for row in rows}:
			return None
		amounts[account] = amounts.get(account, 0) + flt(line.get("Amount"))
	return [{"charge_type": "Actual", "account_head": row.account_head, "description": row.description,
		"cost_center": row.cost_center, "tax_amount": sign * flt(amounts[row.account_head], 2)}
		for row in rows if row.account_head in amounts]


def split_over_template(original, total, sign):
	"""
	The QuickBooks tax total split over the tax rows of the template an
	invoice had, by their rates (the last row takes the rounding cent), as
	Actual rows on the template's accounts.

	Example: 18.49 over 6.25 + 1 + 3 + 0.5 %: 10.75, 1.72, 5.16, 0.86.

	Parameters:
		original (Document, required): The invoice being amended.
		total (float, required): QuickBooks TotalTax (positive).
		sign (int, required): -1 for a return, else 1.

	Returns:
		list: The rows; empty when the template has no rates.
	"""
	rows = frappe.get_all("Sales Taxes and Charges", filters={"parent": original.taxes_and_charges,
		"parenttype": "Sales Taxes and Charges Template"}, fields=["account_head", "description", "cost_center", "rate"],
		order_by="idx")
	rows = [row for row in rows if flt(row.rate)]
	rates = sum(flt(row.rate) for row in rows)
	if not rates:
		return []
	result, left = [], flt(total, 2)
	for i, row in enumerate(rows):
		amount = left if i == len(rows) - 1 else flt(total * flt(row.rate) / rates, 2)
		left = flt(left - amount, 2)
		result.append({"charge_type": "Actual", "account_head": row.account_head, "description": row.description,
			"cost_center": row.cost_center, "tax_amount": sign * amount})
	return result


# taxes-table fields an amendment copies from the cancelled invoice (keep_erpnext_taxes)
KEPT_TAX_FIELDS = ("charge_type", "row_id", "account_head", "description", "rate", "tax_amount", "cost_center",
	"included_in_print_rate", "included_in_paid_amount", "dont_recompute_tax", "category", "add_deduct_tax")
