# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Paid (POS) ERPNext Sales Invoice → QuickBooks SalesReceipt (push).

A Sales Invoice with is_pos = 1 is paid in the invoice itself: its payment
rows move the money to a bank or cash account. In QuickBooks that is a
SalesReceipt: the invoice lines, tax and currency of an Invoice, plus the
account the money went to (DepositToAccountRef). An Invoice would show the
sale unpaid.

| ERPNext Sales Invoice (is_pos)          | QuickBooks SalesReceipt                     |
|-----------------------------------------|---------------------------------------------|
| items, taxes, currency, customer        | as for an Invoice (api.create_qb_invoice…)  |
| payment row account                     | DepositToAccountRef (Cash → Undeposited     |
|                                         | Funds, qb_accounts.qbo_account_for)         |
| payment row Mode of Payment             | PaymentMethodRef (when QuickBooks has it)   |
| Cancel                                  | void (api.QB_CANCEL_OPERATION)              |
| Amend                                   | a new SalesReceipt (the original is voided) |

Not supported yet (Sync Issue, nothing sent): a POS return (QuickBooks
RefundReceipt), a POS invoice not fully paid, a write-off, payment rows on
more than one account, a payment account in a third currency.

The pull reads a SalesReceipt back through qb_sales_receipts; the stored
SyncToken and the Entity Map row stop it from coming back as an edit.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

ENTITY = "SalesReceipt"


class NotSupported(frappe.ValidationError):
	"""A POS Sales Invoice the SalesReceipt push can't send yet."""


def is_sales_receipt(si):
	"""
	Whether the Sales Invoice goes to QuickBooks as a SalesReceipt.

	Parameters:
		si (Document, required): The Sales Invoice.

	Returns:
		bool: True for a paid (POS) invoice that is not a return.
	"""
	return bool(cint(getattr(si, "is_pos", 0)) and not cint(getattr(si, "is_return", 0)))


def deposit_account(si):
	"""
	The one ERPNext account the POS invoice was paid into.

	Parameters:
		si (Document, required): The Sales Invoice (is_pos).

	Returns:
		str: The account. Raises NotSupported when the invoice can't be a
			SalesReceipt (see check).
	"""
	check(si)
	return _paid_rows(si)[0].account


def check(si):
	"""
	Raise NotSupported with the reason when the POS invoice can't be sent as
	one QuickBooks SalesReceipt.

	Parameters:
		si (Document, required): The Sales Invoice (is_pos).

	Returns:
		None
	"""
	if cint(getattr(si, "is_return", 0)):
		_refuse(_("a paid (POS) return; QuickBooks needs a RefundReceipt. Make the return against an unpaid "
			"invoice, or record the refund in QuickBooks"))
	if abs(flt(getattr(si, "outstanding_amount", 0))) > 0.01:
		_refuse(_("a POS invoice that is not fully paid (outstanding {0}). Add the rest to the payments, or make "
			"it an unpaid invoice").format(flt(getattr(si, "outstanding_amount", 0), 2)))
	if abs(flt(getattr(si, "write_off_amount", 0))) > 0.01:
		_refuse(_("a write-off on a POS invoice"))
	rows = _paid_rows(si)
	if not rows:
		_refuse(_("a POS invoice without a payment"))
	if len({r.account for r in rows}) > 1:
		_refuse(_("a POS invoice paid into more than one account ({0}). QuickBooks puts a sales receipt into "
			"one account").format(", ".join(sorted({r.account for r in rows}))))
	_check_currency(si, rows[0].account)


def apply_to_payload(payload, si, api, settings):
	"""
	Turn an Invoice payload into a SalesReceipt payload: no due date or
	terms, plus the deposit account and the payment method.

	Parameters:
		payload (dict, required): The Invoice payload; changed in place.
		si (Document, required): The Sales Invoice (is_pos).
		api (QuickBooksAPI, required): The QuickBooks client.
		settings (Document, required): Quickbooks Setting.

	Returns:
		dict: The payload.
	"""
	from quickbooks_connector.masters import accounts as qb_accounts

	account = deposit_account(si)
	for key in ("DueDate", "SalesTermRef"):
		payload.pop(key, None)
	payload["DepositToAccountRef"] = {"value": str(qb_accounts.qbo_account_for(api, settings, account)["Id"])}
	method = qb_accounts.payment_method_for(api, _paid_rows(si)[0].mode_of_payment)
	if method:
		payload["PaymentMethodRef"] = {"value": str(method)}
	return payload


def _paid_rows(si):
	"""
	The payment rows that carry money.

	Parameters:
		si (Document, required): The Sales Invoice.

	Returns:
		list: Payment rows with an amount.
	"""
	return [r for r in getattr(si, "payments", None) or [] if abs(flt(r.amount)) > 0.001 and r.account]


def _check_currency(si, account):
	"""
	QuickBooks rule: the deposit account is in the company currency or the
	invoice currency (one foreign currency per transaction).

	Parameters:
		si (Document, required): The Sales Invoice.
		account (str, required): The deposit account.

	Returns:
		None
	"""
	home = frappe.get_cached_value("Company", si.company, "default_currency")
	currency = frappe.get_cached_value("Account", account, "account_currency") or home
	if currency not in (home, si.currency):
		_refuse(_("a {0} POS invoice paid into {1}, which is in {2}. QuickBooks accepts only one foreign currency "
			"per transaction: use an account in {3} or {0}").format(si.currency, account, currency, home))


def _refuse(what):
	"""
	Raise NotSupported for the POS invoice.

	Parameters:
		what (str, required): What is not supported, translated.

	Returns:
		None. Always raises.
	"""
	raise NotSupported(_("Not supported yet: {0}.").format(what))
