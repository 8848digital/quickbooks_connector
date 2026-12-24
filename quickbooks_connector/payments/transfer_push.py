# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""ERPNext Payment Entry (Internal Transfer) → QuickBooks Transfer.

| ERPNext                                  | QuickBooks Transfer                            |
|------------------------------------------|------------------------------------------------|
| paid from / paid to                      | FromAccountRef / ToAccountRef                  |
| both accounts in the company currency    | Amount = paid amount                           |
| one account in a foreign currency        | CurrencyRef = that currency, Amount in it,     |
|                                          | ExchangeRate = its rate (sandbox: accepted)    |
| two different foreign currencies         | refused by QuickBooks ("one foreign currency   |
|                                          | per transaction"): Sync Issue, use a Journal   |
|                                          | Entry                                          |

Cancel deletes the Transfer (qb_payment_push.remove_from_quickbooks); an
amendment is pushed as a new Transfer. The Entity Map row (origin ERPNext)
and the push registry keep the pull from bringing it back.
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate

from quickbooks_connector.core import refs as qb_refs

ENTITY = "Transfer"
CURRENCY_REFUSED = _("QuickBooks doesn't allow transfers between currencies — use a Journal Entry")


def push_transfer(pe, api, settings):
	"""
	Send a submitted Internal Transfer to QuickBooks as a Transfer, once.

	Parameters:
		pe (Document, required): The Payment Entry (Internal Transfer).
		api (QuickBooksAPI, required): The QuickBooks client.
		settings (Document, required): Quickbooks Setting.

	Returns:
		dict: status, entity, qb_id, message.
	"""
	from quickbooks_connector.payments import push

	from quickbooks_connector.pull import deleted as qb_deleted

	row = push.main_row(pe.name)
	if row and row.status not in qb_deleted.REMOVED:  # deleted or voided in QuickBooks: made again
		return {"status": "skipped", "entity": row.qbo_entity, "qb_id": row.qbo_id,
			"message": _("Already in QuickBooks as {0} {1}").format(row.qbo_entity, row.qbo_id)}
	payload = transfer_payload(pe, api, settings)
	try:
		saved = push._post(api, ENTITY, payload, pe)
	except frappe.ValidationError as e:
		if payload.get("CurrencyRef") and "currency" in str(e).lower():
			frappe.clear_messages()
			frappe.throw(f"{CURRENCY_REFUSED} ({e})")
		raise
	push._saved(pe, ENTITY, saved, "Main")
	message = _("QuickBooks Transfer {0} created").format(saved["Id"])
	pe.add_comment("Comment", message)
	push._log("ERPNext Payment Entry -> QuickBooks Transfer created", pe, ENTITY, saved, {"payload": payload})
	return {"status": "synced", "entity": ENTITY, "qb_id": saved["Id"], "message": message}


def transfer_payload(pe, api, settings):
	"""
	The QuickBooks Transfer for an Internal Transfer.

	Parameters:
		pe (Document, required): The Payment Entry.
		api (QuickBooksAPI, required): The QuickBooks client.
		settings (Document, required): Quickbooks Setting.

	Returns:
		dict
	"""
	from quickbooks_connector.masters import accounts as qb_accounts

	source = qb_accounts.qbo_account_for(api, settings, pe.paid_from)
	target = qb_accounts.qbo_account_for(api, settings, pe.paid_to)
	payload = {
		"FromAccountRef": {"value": str(source["Id"])},
		"ToAccountRef": {"value": str(target["Id"])},
		"TxnDate": str(getdate(pe.posting_date)),
		"PrivateNote": qb_refs.private_note(pe.name, pe.get("remarks")),
		**amount_fields(pe),
	}
	return payload


def amount_fields(pe):
	"""
	Amount and currency of the Transfer. QuickBooks takes the amount in the
	foreign currency of the transfer, with that currency's rate.

	Parameters:
		pe (Document, required): The Payment Entry.

	Returns:
		dict: Amount, and CurrencyRef + ExchangeRate when an account is foreign.
	"""
	home = frappe.get_cached_value("Company", pe.company, "default_currency")
	source_currency = pe.paid_from_account_currency or home
	target_currency = pe.paid_to_account_currency or home
	if source_currency != home:
		return {"Amount": flt(pe.paid_amount, 2), "CurrencyRef": {"value": source_currency},
			"ExchangeRate": flt(pe.source_exchange_rate) or 1}
	if target_currency != home:
		return {"Amount": flt(pe.received_amount, 2), "CurrencyRef": {"value": target_currency},
			"ExchangeRate": flt(pe.target_exchange_rate) or 1}
	return {"Amount": flt(pe.paid_amount, 2)}
