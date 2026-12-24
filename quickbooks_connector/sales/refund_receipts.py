# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""QuickBooks RefundReceipt → ERPNext credit note + refund Payment Entry (pull).

A RefundReceipt gives money back for goods or services. It is pulled as:

1. a credit note: Sales Invoice, is_return = 1, through the invoice path
   (customer, items, discount, tax per jurisdiction);
2. a refund Payment Entry: Pay, Customer, from the ERPNext account of
   DepositToAccountRef (the account the refund is paid from), allocated
   to that credit note (ERPNext's own get_payment_entry).

Both carry quickbooks_entity = RefundReceipt and the QuickBooks id. Edits:
a financial change (lines, tax, total, date, customer, refund account)
cancels the payment and the credit note and makes both again as
amendments; a memo change updates the remark; a void or delete cancels
both (the payment is not kept as an advance).
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate, now_datetime

from quickbooks_connector.journals import bank_journals as bj

ENTITY = "RefundReceipt"
REFUND_ENTITIES = (ENTITY,)


def make_refund_payment(ctx, credit_note, record, amended_from=None):
	"""
	Pay the credit note's amount back to the customer from the refund account.

	Parameters:
		ctx (PullContext, required): The running pull.
		credit_note (Document, required): The submitted credit note (Sales Invoice return).
		record (dict, required): The QuickBooks RefundReceipt.
		amended_from (str, optional): The refund Payment Entry it replaces.

	Returns:
		Document: The submitted Payment Entry.
	"""
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

	ref = record.get("DepositToAccountRef")
	if not ref:
		frappe.throw(_("Missing account: QuickBooks refund receipt {0} has no refund account").format(record.get("Id")))
	account = bj.account_for(ctx, ref, credit_note.currency)
	posting = getdate(record.get("TxnDate"))
	pe = get_payment_entry("Sales Invoice", credit_note.name)
	pe.flags.from_quickbooks = True
	pe.flags.ignore_permissions = True
	pe.update({
		"posting_date": posting, "paid_from": account, "reference_no": record.get("DocNumber") or f"QB-{ENTITY}-{record['Id']}",
		"reference_date": posting, "custom_remarks": 1,
		"remarks": " · ".join(x for x in (f"QuickBooks refund receipt {record.get('DocNumber') or record['Id']}",
			record.get("PrivateNote")) if x),
		"quickbooks_id": str(record["Id"]), "quickbooks_entity": ENTITY, "quickbooks_sync_token": str(record.get("SyncToken")),
		"quickbooks_doc_number": record.get("DocNumber"), "quickbooks_sync_status": "Synced",
		"quickbooks_sync_timestamp": now_datetime(),
	})
	pe.paid_from_account_currency = frappe.get_cached_value("Account", account, "account_currency")
	if amended_from:
		pe.amended_from = amended_from
	pe.insert(ignore_permissions=True)
	pe.submit()
	credit_note.add_comment("Comment", _("Refunded by {0} (QuickBooks refund receipt {1}).").format(pe.name, record.get("Id")))
	return pe


def refund_payments(credit_note_name):
	"""
	The submitted refund Payment Entries pulled for a credit note.

	Parameters:
		credit_note_name (str, required): The Sales Invoice return.

	Returns:
		list: Payment Entry names.
	"""
	from quickbooks_connector.payments import pull as qb_payments

	return [p for p in qb_payments.payments_of("Sales Invoice", credit_note_name)
		if frappe.db.get_value("Payment Entry", p, "quickbooks_entity") == ENTITY]


def cancel_refunds(credit_note_name):
	"""
	Cancel the refund payments of a credit note (before the credit note).

	Parameters:
		credit_note_name (str, required): The Sales Invoice return.

	Returns:
		list: Names of the cancelled Payment Entries.
	"""
	from quickbooks_connector.payments import pull as qb_payments

	return [pe.name for pe in qb_payments.cancel_payments(refund_payments(credit_note_name))]


def amend(ctx, spec, doc, record, changes):
	"""
	Financial edit in QuickBooks: cancel the refund payment, amend the credit
	note from QuickBooks, then pay it again from the refund account.

	Parameters:
		ctx (PullContext, required): The running pull.
		spec (Spec, required): qb_pull.SPECS["RefundReceipt"].
		doc (Document, required): The credit note.
		record (dict, required): The QuickBooks RefundReceipt.
		changes (list, required): Names of the financial changes.

	Returns:
		None
	"""
	from quickbooks_connector.pull import documents as pull_docs

	cancelled = cancel_refunds(doc.name)
	doc.reload()
	ctx.amend_from_qbo(spec, doc, record, changes)
	new = pull_docs.linked_doc(spec, str(record["Id"]))
	make_refund_payment(ctx, frappe.get_doc(spec.doctype, new.name), record, amended_from=cancelled[0] if cancelled else None)


def refund_account_changed(doc, record):
	"""
	Whether the refund is now paid from another account than its Payment Entry.

	Parameters:
		doc (Document, required): The credit note.
		record (dict, required): The QuickBooks RefundReceipt.

	Returns:
		bool
	"""
	from quickbooks_connector.sales import sales_receipt_pull as qb_sales_receipts
	from quickbooks_connector.core.settings import get_settings

	ref = record.get("DepositToAccountRef")
	payments = refund_payments(doc.name)
	if not ref or not payments:
		return bool(ref) != bool(payments)
	account = qb_sales_receipts.known_account(get_settings(), doc.company, ref, doc.currency)
	return account != frappe.db.get_value("Payment Entry", payments[0], "paid_from")
