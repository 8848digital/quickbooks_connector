# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Small lookups the pull shares: the linked ERPNext document, the generic
expense item, fractional quantities, payments, price lists."""

import frappe
from frappe import _
from frappe.utils import flt

from quickbooks_connector.pull import specs as pull_specs


def linked_doc(spec, qb_id):
	"""Submitted (else cancelled) ERPNext document linked to this QBO record.
	QuickBooks transaction ids share one sequence, so the doctype and
	is_return tell an Invoice id from a CreditMemo id (Bill / VendorCredit)."""
	for docstatus in (1, 2):
		row = frappe.db.get_value(
			spec.doctype,
			{"quickbooks_id": qb_id, "is_return": spec.is_return, "docstatus": docstatus},
			["name", "docstatus"],
			as_dict=True,
			order_by="creation desc",
		)
		if row:
			return row
	return None


def linked_sales_invoice(qb_id):
	return linked_doc(pull_specs.SPECS["Invoice"], qb_id)


def generic_expense_item():
	"""Non-stock item used for QuickBooks bill lines that post to an
	account instead of an item; the row's expense account carries the meaning."""
	if frappe.db.exists("Item", pull_specs.GENERIC_EXPENSE_ITEM):
		return pull_specs.GENERIC_EXPENSE_ITEM
	item = frappe.get_doc({
		"doctype": "Item",
		"item_code": pull_specs.GENERIC_EXPENSE_ITEM,
		"item_name": pull_specs.GENERIC_EXPENSE_ITEM,
		"item_group": frappe.db.get_value("Item Group", {"is_group": 0}) or "All Item Groups",
		"stock_uom": "Nos",
		"is_stock_item": 0,
		"is_sales_item": 0,
		"is_purchase_item": 1,
		"description": "Bill / vendor credit lines pulled from QuickBooks that post to an expense account",
	})
	item.flags.ignore_permissions = True
	item.insert()
	return item.name


FRACTION_UOM = "QuickBooks Unit"


def allow_fractions(item_code):
	"""QuickBooks quantities can be fractional (3.5 hours of design) on any
	item; ERPNext refuses them when the item's UOM must be a whole number
	("Nos"). Move the item to a UOM that allows fractions, which ERPNext
	permits while the item has no stock transactions; otherwise stop with
	a reason a person can act on."""
	stock_uom = frappe.db.get_value("Item", item_code, "stock_uom")
	if not frappe.db.get_value("UOM", stock_uom, "must_be_whole_number"):
		return
	if frappe.db.exists("Stock Ledger Entry", {"item_code": item_code, "is_cancelled": 0}):
		frappe.throw(_("QuickBooks has a fractional quantity of {0}, whose UOM {1} must be a whole number and which "
			"has stock transactions: allow fractions on UOM {1} or use another item").format(item_code, stock_uom))
	if not frappe.db.exists("UOM", FRACTION_UOM):
		uom = frappe.get_doc({"doctype": "UOM", "uom_name": FRACTION_UOM, "must_be_whole_number": 0})
		uom.flags.ignore_permissions = True
		uom.insert()
	# ERPNext rebuilds the unit table when the stock unit changes and refuses
	# to drop a unit an Item Price uses: move the item's prices to the new
	# unit first (1:1, so the price itself is unchanged)
	for price in frappe.get_all("Item Price", filters={"item_code": item_code, "uom": stock_uom}, pluck="name"):
		frappe.db.set_value("Item Price", price, "uom", FRACTION_UOM)
	item = frappe.get_doc("Item", item_code)
	for row in item.get("uoms") or []:
		if row.uom == stock_uom:
			row.uom = FRACTION_UOM
	item.stock_uom = FRACTION_UOM
	item.flags.from_quickbooks = True
	item.flags.ignore_permissions = True
	item.save()
	item.add_comment("Comment", _("Unit changed from {0} to {1}: QuickBooks sells it in fractional quantities.").format(
		stock_uom, FRACTION_UOM))


MANUAL_AMEND_COMMENT = "Edited in QuickBooks, needs manual amend"


def awaiting_manual_amend(doctype, name):
	"""The pull asked for a manual amend of this document (comment)."""
	return bool(frappe.db.exists("Comment", {"reference_doctype": doctype, "reference_name": name,
		"comment_type": "Comment", "content": ["like", f"{MANUAL_AMEND_COMMENT}%"]}))


def has_payments(doc):
	if frappe.db.exists("Payment Entry Reference",
		{"reference_doctype": doc.doctype, "reference_name": doc.name, "docstatus": 1}):
		return True
	return abs(flt(doc.outstanding_amount) - flt(doc.grand_total)) > 0.01


def price_list(currency, selling):
	field = "selling" if selling else "buying"
	name = frappe.db.get_value("Price List", {field: 1, "enabled": 1, "currency": currency})
	if name:
		return name
	pl = frappe.get_doc({
		"doctype": "Price List",
		"price_list_name": f"QuickBooks {'Selling' if selling else 'Buying'} {currency}",
		"currency": currency,
		field: 1,
		"enabled": 1,
	})
	pl.insert(ignore_permissions=True)
	return pl.name


def selling_price_list(currency):
	return price_list(currency, selling=True)
