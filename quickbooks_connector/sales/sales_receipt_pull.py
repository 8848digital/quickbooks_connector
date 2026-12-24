# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""QuickBooks SalesReceipt → paid ERPNext Sales Invoice (pull).

A SalesReceipt is an invoice paid on the spot. It is pulled through the
invoice path (qb_pull.PullContext.build: customer, items, discount, tax per
jurisdiction) as a Sales Invoice with is_pos = 1 and one payment row on the
ERPNext account of DepositToAccountRef (Undeposited Funds → Cash, or a bank):
one document, Dr deposit account / Cr Debtors, outstanding 0.

ERPNext v15 Sales Invoice has no "is_paid" field (Purchase Invoice only),
and is_pos works without a POS Profile: set_pos_fields() returns when the
company has none, and flags.ignore_pos_profile keeps a profile added later
from replacing the payment row. ERPNext takes the row's account from the
Mode of Payment, so the row uses a mode whose default account is the
deposit account (one is made when none is: "QuickBooks Checking").

Edits: a financial change (lines, tax, total, date, customer, deposit
account) cancels and amends, a memo change updates the remark, a void or
delete cancels.
"""

import frappe
from frappe import _
from frappe.utils import flt

from quickbooks_connector.journals import bank_journals as bj

# QuickBooks entities pulled as paid (POS) Sales Invoices
POS_ENTITIES = ("SalesReceipt",)


def add_payment(ctx, doc, record, currency, sign=1):
	"""
	Make the draft Sales Invoice a paid one: is_pos and one payment row on
	the deposit-to account for the QuickBooks total.

	Parameters:
		ctx (PullContext, required): The running pull.
		doc (Document, required): The draft Sales Invoice.
		record (dict, required): The QuickBooks SalesReceipt.
		currency (str, required): The receipt currency.
		sign (int, optional): -1 for a refund (return).

	Returns:
		None. Throws "Missing account: ..." when the deposit account can't be found or made.
	"""
	ref = record.get("DepositToAccountRef")
	if not ref:
		frappe.throw(_("Missing account: QuickBooks {0} {1} has no deposit account").format(doc.quickbooks_entity, record.get("Id")))
	account = bj.account_for(ctx, ref, currency)
	doc.is_pos = 1
	doc.flags.ignore_pos_profile = True
	doc.set("payments", [])
	doc.append("payments", {"mode_of_payment": mode_of_payment(record, account, doc.company), "account": account,
		"amount": sign * flt(record.get("TotalAmt"), 2)})


def mode_of_payment(record, account, company):
	"""
	The ERPNext Mode of Payment for the deposit account. ERPNext v15 sets each
	payment row's account from its Mode of Payment (before_save), so the mode
	must have the deposit account as its default for the company: the
	QuickBooks payment method when it has, else any enabled mode that has,
	else a new mode "QuickBooks <account>" made for it.

	Parameters:
		record (dict, required): The QuickBooks record.
		account (str, required): The ERPNext deposit account.
		company (str, required): The company.

	Returns:
		str
	"""
	modes = frappe.get_all("Mode of Payment Account", filters={"company": company, "default_account": account,
		"parenttype": "Mode of Payment"}, pluck="parent", order_by="parent")
	modes = [m for m in modes if frappe.db.get_value("Mode of Payment", m, "enabled")]
	method = (record.get("PaymentMethodRef") or {}).get("name")
	if method in modes:
		return method
	if modes:
		return modes[0]
	return make_mode_of_payment(account, company)


def make_mode_of_payment(account, company):
	"""
	Make an enabled Mode of Payment whose default account for the company is
	the given account.

	Parameters:
		account (str, required): The ERPNext account.
		company (str, required): The company.

	Returns:
		str: The Mode of Payment name.
	"""
	name = f"QuickBooks {frappe.get_cached_value('Account', account, 'account_name') or account}"
	if frappe.db.exists("Mode of Payment", name):
		mode = frappe.get_doc("Mode of Payment", name)
		if any(r.company == company for r in mode.accounts):
			name = f"QuickBooks {account}"
			mode = frappe.get_doc("Mode of Payment", name) if frappe.db.exists("Mode of Payment", name) else None
	else:
		mode = None
	if not mode:
		mode = frappe.new_doc("Mode of Payment")
		mode.mode_of_payment = name
		mode.type = "Cash" if frappe.get_cached_value("Account", account, "account_type") == "Cash" else "Bank"
	mode.enabled = 1
	if not any(r.company == company for r in mode.accounts):
		mode.append("accounts", {"company": company, "default_account": account})
	mode.flags.ignore_permissions = True
	mode.save()
	return mode.name


def deposit_changed(doc, record):
	"""
	Whether the receipt now goes to another account than the invoice's
	payment row (a financial change).

	Parameters:
		doc (Document, required): The Sales Invoice.
		record (dict, required): The QuickBooks record.

	Returns:
		bool
	"""
	from quickbooks_connector.core.settings import get_settings

	ref = record.get("DepositToAccountRef")
	if not ref:
		return False
	account = known_account(get_settings(), doc.company, ref, doc.currency)
	return account not in [p.account for p in doc.get("payments") or []]


def known_account(settings, company, ref, currency):
	"""
	The ERPNext account already linked to a QuickBooks account (Account
	Links, linked money account or Entity Map), without making one.

	Parameters:
		settings (Document, required): Quickbooks Setting.
		company (str, required): The company.
		ref (dict, required): QuickBooks AccountRef.
		currency (str, required): The record currency.

	Returns:
		str | None
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.payments import accounts as qb_payment_accounts

	linked = qb_payment_accounts.linked_account(settings, company, ref, currency)
	if linked:
		return linked
	return frappe.db.get_value(qb_entity_map.DOCTYPE, {"qbo_entity": "Account", "qbo_id": str(ref["value"]),
		"reference_doctype": "Account", "status": "Linked"}, "reference_name")
