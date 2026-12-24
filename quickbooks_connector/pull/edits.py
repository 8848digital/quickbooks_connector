# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Edit detection: what changed financially between an ERPNext document and
its QuickBooks record, and the total check after a pull."""

import frappe
from frappe import _
from frappe.utils import flt, getdate

from quickbooks_connector.sales import refund_receipts as qb_refund_receipts
from quickbooks_connector.sales import sales_receipt_pull as qb_sales_receipts
from quickbooks_connector.pull import specs as pull_specs
from quickbooks_connector.tax.totals import CHARGE_ITEM_PREFIX


def _money(value):
	return round(abs(flt(value)), 2)


def _line_key(row_item_code):
	qb_id = frappe.db.get_value("Item", row_item_code, "quickbooks_id")
	return str(qb_id) if qb_id else "account"


def financial_changes(doc, record, spec=None):
	"""Names of the financial differences between an ERPNext document and the
	QuickBooks record; empty when only memo / notes / email changed.
	Amounts are compared without sign (returns are negative in ERPNext).

	The lines the push adds below the items (#70, qb_totals) are not item
	rows in ERPNext: on a sales document the "ERPNext charge - <account>"
	lines are compared with the charge rows and the rounding; on a bill the
	account lines with the item rows (after the discount), the charge rows,
	the rounding and the write-off, by amount. The tax leaves out the charge
	rows, and the total is the one the push sends (rounded, less the
	write-off)."""
	spec = spec or pull_specs.SPECS["Invoice"]
	changes = []
	qbo_lines, qbo_charges = [], []
	qbo_tax = _money((record.get("TxnTaxDetail") or {}).get("TotalTax"))
	tax_lines = _us_purchase_tax_lines(doc, record, spec, qbo_tax)
	if tax_lines:
		qbo_tax = _money(sum(flt(line.get("Amount")) for line in tax_lines))
	for line in record.get("Line", []):
		if any(line is tax_line for tax_line in tax_lines):
			continue
		kind = line.get("DetailType")
		if spec.selling and charge_label(line):
			qbo_charges.append(_money(line.get("Amount")))
		elif kind in ("SalesItemLineDetail", "ItemBasedExpenseLineDetail"):
			detail = line[kind]
			qbo_lines.append((str(detail["ItemRef"]["value"]), _money(detail.get("Qty") or 1), _money(line.get("Amount"))))
		elif kind == "AccountBasedExpenseLineDetail":
			qbo_lines.append(("account", 1.0, _money(line.get("Amount"))))
	rows = [r for r in doc.items if not str(r.item_code or "").startswith(CHARGE_ITEM_PREFIX)]
	charges = _erp_charges(doc, spec)
	if spec.selling:
		erp_lines = [(_line_key(r.item_code), _money(r.qty), _money(r.amount)) for r in rows]
		lines_changed = sorted(qbo_lines) != sorted(erp_lines) or sorted(qbo_charges) != sorted(charges)
	else:
		erp_amounts = [_money(_purchase_row_amount(r, doc)) for r in rows] + charges
		lines_changed = sorted(line[2] for line in qbo_lines) != sorted(erp_amounts)
	if lines_changed:
		changes.append("lines")
	if abs(qbo_tax - erp_tax(doc)) > 0.01:
		changes.append("tax")
	if abs(_money(record.get("TotalAmt")) - erp_total(doc, spec)) > 0.01:
		changes.append("total")
	currency = (record.get("CurrencyRef") or {}).get("value")
	if currency and currency != doc.currency:
		changes.append("currency")
	if record.get("TxnDate") and getdate(record["TxnDate"]) != getdate(doc.posting_date):
		changes.append("date")
	party_field = "customer" if spec.selling else "supplier"
	party_qb_id = frappe.db.get_value(spec.party_type, getattr(doc, party_field), "quickbooks_id")
	if str((record.get(spec.party_ref) or {}).get("value")) != str(party_qb_id):
		changes.append("customer" if spec.selling else "vendor")
	if spec.entity in qb_sales_receipts.POS_ENTITIES and qb_sales_receipts.deposit_changed(doc, record):
		changes.append("deposit account")
	if spec.entity in qb_refund_receipts.REFUND_ENTITIES and qb_refund_receipts.refund_account_changed(doc, record):
		changes.append("refund account")
	return changes


def charge_label(line):
	"""
	The account label of a QuickBooks sales line on an "ERPNext charge -
	<account>" item (qb_totals.charge_item), or None.

	Parameters:
		line (dict, required): A QuickBooks line.

	Returns:
		str | None: For example "Freight and Forwarding Charges".
	"""
	if line.get("DetailType") != "SalesItemLineDetail":
		return None
	name = (((line.get("SalesItemLineDetail") or {}).get("ItemRef") or {}).get("name") or "")
	return name[len(CHARGE_ITEM_PREFIX):].strip() or None if name.startswith(CHARGE_ITEM_PREFIX) else None


def _erp_charges(doc, spec):
	"""
	The amounts the push sends below the item rows, positive: charge rows of
	the taxes table, the rounding, a bill's write-off, and item rows on an
	"ERPNext charge" item (made by an older pull).

	Parameters:
		doc (Document, required): The ERPNext document.
		spec (Spec, required): The pull spec.

	Returns:
		list: The amounts.
	"""
	from quickbooks_connector.tax import totals as qb_totals

	amounts = [_money(r.amount) for r in doc.items if str(r.item_code or "").startswith(CHARGE_ITEM_PREFIX)]
	if not getattr(doc, "taxes", None) and not flt(getattr(doc, "rounding_adjustment", 0)) \
			and not flt(getattr(doc, "write_off_amount", 0)):
		return amounts
	if not extras_pushed():
		return amounts
	amounts += [_money(qb_totals.charge_amount(row, doc)) for row in qb_totals.charge_rows(doc)]
	if flt(getattr(doc, "rounding_adjustment", 0)) and not flt(getattr(doc, "disable_rounded_total", 0)):
		amounts.append(_money(doc.rounding_adjustment))
	if not spec.selling and flt(getattr(doc, "write_off_amount", 0)):
		amounts.append(_money(doc.write_off_amount))
	return amounts


def _purchase_row_amount(row, doc):
	"""
	The amount of a bill line pushed for a Purchase Invoice row: after the
	Additional Discount when there is one (qb_totals.purchase_amount).

	Parameters:
		row (Document, required): The Purchase Invoice Item.
		doc (Document, required): The Purchase Invoice.

	Returns:
		float: The amount.
	"""
	if flt(getattr(doc, "discount_amount", 0)) and getattr(row, "net_amount", None) is not None:
		return flt(row.net_amount)
	return flt(row.amount)


def erp_tax(doc):
	"""
	The tax of an ERPNext document as QuickBooks shows it, positive: the
	taxes table without its charge rows (freight, handling), which the push
	sends as lines.

	Parameters:
		doc (Document, required): The ERPNext document.

	Returns:
		float: The tax.
	"""
	from quickbooks_connector.tax import totals as qb_totals

	if not getattr(doc, "taxes", None) or not extras_pushed():
		return _money(doc.total_taxes_and_charges)
	total = flt(doc.total_taxes_and_charges) * qb_totals.sign(doc)
	total -= sum(qb_totals.charge_amount(row, doc) for row in qb_totals.charge_rows(doc))
	return _money(total)


def erp_total(doc, spec=None):
	"""
	The total of an ERPNext document as the push sends it, positive: the
	rounded total when there is one, less a bill's write-off.

	Parameters:
		doc (Document, required): The ERPNext document.
		spec (Spec, optional): The pull spec; from the doctype when not given.

	Returns:
		float: The total.
	"""
	selling = spec.selling if spec else getattr(doc, "doctype", "Sales Invoice") != "Purchase Invoice"
	rounded = flt(getattr(doc, "rounded_total", 0)) if not flt(getattr(doc, "disable_rounded_total", 0)) else 0
	write_off = 0 if selling else flt(getattr(doc, "write_off_amount", 0))
	if not (rounded or write_off) or not extras_pushed():
		return _money(doc.grand_total)
	return _money(abs(rounded or flt(doc.grand_total)) - abs(write_off))


def extras_pushed():
	"""
	Whether the push sends the lines below the items (charges, rounding,
	write-off) and the rounded total: US region only (qb_totals.applies).

	Returns:
		bool: True for the US region.
	"""
	from quickbooks_connector.tax import totals as qb_totals
	from quickbooks_connector.core.settings import get_settings

	return qb_totals.applies(get_settings())


def _us_purchase_tax_lines(doc, record, spec, qbo_tax):
	"""
	The "Sales tax" expense lines a US bill / vendor credit pushed from
	ERPNext carries for the document's tax rows (qb_tax.apply_purchase_tax:
	QuickBooks bills have no sales tax; one line per tax row since #87). The
	edit check counts them as the tax, not as lines: otherwise any later
	change of the bill's SyncToken (a payment applied to it) looked like an
	edit of lines and tax.

	Parameters:
		doc (Document, required): The ERPNext Purchase Invoice.
		record (dict, required): The QuickBooks Bill / VendorCredit.
		spec (Spec, required): The pull spec.
		qbo_tax (float, required): QuickBooks TotalTax.

	Returns:
		list: The QuickBooks lines (empty when none).
	"""
	from quickbooks_connector.tax.payloads import PURCHASE_TAX_LINE

	if spec.selling or qbo_tax or not _money(doc.total_taxes_and_charges):
		return []
	return [line for line in record.get("Line", []) if line.get("DetailType") == "AccountBasedExpenseLineDetail"
		and (line.get("Description") or "").strip() == PURCHASE_TAX_LINE]


def check_totals(doc, record):
	"""Tax rows and total must match QuickBooks (± 0.01), sign ignored.
	Adds a Comment per difference and returns the messages (empty: match)."""
	messages = []
	qb_total_tax = _money((record.get("TxnTaxDetail") or {}).get("TotalTax"))
	erp_total_tax = erp_tax(doc)  # without the charge rows (freight), which are lines in QuickBooks
	if abs(qb_total_tax - erp_total_tax) > 0.01:
		messages.append(_("Tax check: QuickBooks TotalTax is {0} but the tax rows add up to {1}.").format(
			qb_total_tax, erp_total_tax))
	if abs(_money(record.get("TotalAmt")) - _money(doc.grand_total)) > 0.01:
		messages.append(_("Total check: QuickBooks total is {0} but ERPNext grand total is {1}.").format(
			record.get("TotalAmt"), doc.grand_total))
	for message in messages:
		doc.add_comment("Comment", message)
	return " ".join(messages)


check_tax_total = check_totals
