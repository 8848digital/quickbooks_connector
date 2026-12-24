# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""ERPNext refund Payment Entries → QuickBooks (push).

| ERPNext Payment Entry          | QuickBooks                                          |
|--------------------------------|-----------------------------------------------------|
| Pay, Customer (refund paid to  | Check (Purchase, PaymentType Check / CreditCard)    |
| a customer)                    | from the bank, one line Dr A/R with the customer;   |
|                                | each credit note it pays: a $0 Payment linking the  |
|                                | CreditMemo and the Check                            |
| Receive, Supplier (refund      | Deposit to the bank, one line Cr A/P with the       |
| received from a supplier)      | vendor; each debit note it settles: a $0 BillPayment|
|                                | linking the VendorCredit and the Deposit            |

Sandbox, 16 Dec: a RefundReceipt needs item lines (it is a sales form), so
a refund of a credit balance is a Check; QuickBooks accepts the A/R line
with a customer on a Check, the A/P line with a vendor on a Deposit, and
both $0 links. Cancel deletes the links first, then the Check / Deposit
(qb_payment_push.remove_from_quickbooks); an amendment is pushed again.
Allocations changed after the push are not sent again (a Sync Issue
would be needed); cancel and amend instead.
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate

from quickbooks_connector.core import refs as qb_refs

DOCTYPE = "Payment Entry"
# (payment type, party type) -> what the refund is
REFUNDS = {
	("Pay", "Customer"): {"entity": "Purchase", "credit_doctype": "Sales Invoice", "credit_entity": "CreditMemo",
		"link": "Payment", "link_txn": "Check", "party_entity": "Customer"},
	("Receive", "Supplier"): {"entity": "Deposit", "credit_doctype": "Purchase Invoice", "credit_entity": "VendorCredit",
		"link": "BillPayment", "link_txn": "Deposit", "party_entity": "Vendor"},
}


def is_refund(pe):
	"""
	Whether the Payment Entry refunds money to a customer or from a supplier.

	Parameters:
		pe (Document, required): The Payment Entry.

	Returns:
		bool
	"""
	return (pe.payment_type, pe.party_type) in REFUNDS


def push_refund(pe, api, settings):
	"""
	Send a submitted refund Payment Entry to QuickBooks, once.

	Parameters:
		pe (Document, required): The Payment Entry.
		api (QuickBooksAPI, required): The QuickBooks client.
		settings (Document, required): Quickbooks Setting.

	Returns:
		dict: status, entity, qb_id, message.
	"""
	from quickbooks_connector.masters import ensure as qb_masters
	from quickbooks_connector.payments import push

	from quickbooks_connector.pull import deleted as qb_deleted

	row = push.main_row(pe.name)
	if row and row.status not in qb_deleted.REMOVED:  # deleted or voided in QuickBooks: made again
		relinked = resend_link(pe, api, settings, row)
		if relinked:
			return relinked
		return {"status": "skipped", "entity": row.qbo_entity, "qb_id": row.qbo_id,
			"message": _("Already in QuickBooks as {0} {1}").format(row.qbo_entity, row.qbo_id)}
	if pe.get("taxes") or push.deductions(pe):
		push.not_supported(_("taxes or deductions on a refund"))
	spec = REFUNDS[(pe.payment_type, pe.party_type)]
	party_id = qb_masters.ensure_master(pe.party_type, pe.party, api)
	credits = credit_lines(pe, spec, api)
	payload = refund_payload(pe, spec, api, settings, party_id)
	saved = push._post(api, spec["entity"], payload, pe)
	push._saved(pe, spec["entity"], saved, "Main")  # recorded before the link (#31)
	try:
		link = push_link(pe, spec, api, payload, party_id, saved, credits) if credits else None
	except Exception:
		# nothing links it yet: take it out again; if that fails, the retry makes the link only
		push._take_back(api, spec["entity"], saved["Id"])
		raise
	if link:
		from quickbooks_connector.core import entity_map as qb_entity_map

		qb_entity_map.record(DOCTYPE, pe.name, spec["link"], link, "Push", origin="ERPNext", role="Credit Link")
	label = _("Check") if spec["entity"] == "Purchase" else _("Deposit")
	message = _("QuickBooks {0} {1} created").format(label, saved["Id"])
	if link:
		message += _("; linked to {0} by {1} {2}").format(", ".join(c[1] for c in credits), spec["link"], link["Id"])
	pe.add_comment("Comment", message)
	push._log(f"ERPNext refund Payment Entry -> QuickBooks {spec['entity']} created", pe, spec["entity"], saved,
		{"credits": credits})
	return {"status": "synced", "entity": spec["entity"], "qb_id": saved["Id"], "message": message}


def resend_link(pe, api, settings, row):
	"""
	The $0 link of a refund was deleted in QuickBooks, or never made (an
	earlier push failed after the Check / Deposit was created): make it.

	Parameters:
		pe (Document, required): The Payment Entry.
		api (QuickBooksAPI, required): The QuickBooks client.
		settings (Document, required): Quickbooks Setting.
		row (frappe._dict, required): The Entity Map row of the Check / Deposit.

	Returns:
		dict: The push result, or None when the link is still there.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.pull import deleted as qb_deleted
	from quickbooks_connector.masters import ensure as qb_masters
	from quickbooks_connector.payments import push

	old = qb_entity_map.for_document(DOCTYPE, pe.name, role="Credit Link")
	if old and old.status not in qb_deleted.REMOVED:
		return None
	if not old and row.origin != "ERPNext":  # a refund pulled from QuickBooks keeps its own links
		return None
	spec = REFUNDS[(pe.payment_type, pe.party_type)]
	credits = credit_lines(pe, spec, api)
	if not credits:
		return None
	party_id = qb_masters.ensure_master(pe.party_type, pe.party, api)
	saved = push._get(api, spec["entity"], row.qbo_id)
	link = push_link(pe, spec, api, refund_payload(pe, spec, api, settings, party_id), party_id, saved, credits)
	qb_entity_map.record(DOCTYPE, pe.name, spec["link"], link, "Push", origin="ERPNext", role="Credit Link")
	if old:
		message = _("QuickBooks {0} {1} (link to the credit notes) was deleted in QuickBooks; sent again as {0} {2}.").format(
			spec["link"], old.qbo_id, link["Id"])
		qb_deleted.close_issue(DOCTYPE, pe.name, message)
	else:
		message = _("QuickBooks {0} {1} linked to {2} by {3} {4}").format(
			row.qbo_entity, row.qbo_id, ", ".join(c[1] for c in credits), spec["link"], link["Id"])
	pe.add_comment("Comment", message)
	push._mark_synced(pe)
	return {"status": "synced", "entity": spec["link"], "qb_id": link["Id"], "message": message}


def refund_payload(pe, spec, api, settings, party_id):
	"""
	The QuickBooks Check (refund to a customer) or Deposit (refund from a
	supplier).

	Parameters:
		pe (Document, required): The Payment Entry.
		spec (dict, required): REFUNDS entry.
		api (QuickBooksAPI, required): The QuickBooks client.
		settings (Document, required): Quickbooks Setting.
		party_id (str, required): QuickBooks customer / vendor id.

	Returns:
		dict
	"""
	from quickbooks_connector.masters import accounts as qb_accounts
	from quickbooks_connector.payments import push

	customer = spec["entity"] == "Purchase"
	bank = qb_accounts.qbo_account_for(api, settings, pe.paid_from if customer else pe.paid_to)
	party_account = qb_accounts.qbo_account_for(api, settings, pe.paid_to if customer else pe.paid_from)
	currency, rate, amount = party_side(pe, customer)
	common = {"TxnDate": str(getdate(pe.posting_date)), "PrivateNote": qb_refs.private_note(pe.name, pe.get("remarks")),
		**push._currency_fields(pe, currency, rate)}
	if not customer:
		return {**common, "DepositToAccountRef": {"value": str(bank["Id"])}, "Line": [{"DetailType": "DepositLineDetail",
			"Amount": amount, "DepositLineDetail": {"AccountRef": {"value": str(party_account["Id"])},
			"Entity": {"value": str(party_id), "type": "Vendor"}}}]}
	pay_type = {"Bank": "Check", "Credit Card": "CreditCard"}.get(bank.get("AccountType"))
	if not pay_type:
		frappe.throw(_("QuickBooks pays a refund only from a Bank or Credit Card account; {0} is linked to {1} ({2}). "
			"Link it in Quickbooks Setting → Account Links.").format(pe.paid_from, bank.get("Name"), bank.get("AccountType")))
	return {**common, "PaymentType": pay_type, "AccountRef": {"value": str(bank["Id"])},
		"EntityRef": {"value": str(party_id), "type": "Customer"}, "DocNumber": push.reference_number(pe, "Purchase"),
		"Line": [{"DetailType": "AccountBasedExpenseLineDetail", "Amount": amount, "AccountBasedExpenseLineDetail": {
			"AccountRef": {"value": str(party_account["Id"])}, "CustomerRef": {"value": str(party_id)}}}]}


def party_side(pe, customer):
	"""
	Currency, exchange rate and amount on the party account side.

	Parameters:
		pe (Document, required): The Payment Entry.
		customer (bool, required): True for a refund paid to a customer.

	Returns:
		tuple: (currency, rate, amount)
	"""
	home = frappe.get_cached_value("Company", pe.company, "default_currency")
	if customer:  # Pay: the party account is paid_to
		return pe.paid_to_account_currency or home, flt(pe.target_exchange_rate) or 1, flt(pe.received_amount, 2)
	return pe.paid_from_account_currency or home, flt(pe.source_exchange_rate) or 1, flt(pe.paid_amount, 2)


def credit_lines(pe, spec, api):
	"""
	The credit notes (customer) or debit notes (supplier) the refund settles,
	pushed first when they are not in QuickBooks yet.

	Parameters:
		pe (Document, required): The Payment Entry.
		spec (dict, required): REFUNDS entry.
		api (QuickBooksAPI, required): The QuickBooks client.

	Returns:
		list: (qbo id, ERPNext name, amount).
	"""
	from quickbooks_connector.payments import push

	out = []
	for ref in pe.get("references") or []:
		amount = abs(flt(ref.allocated_amount, 2))
		if not amount:
			continue
		if ref.reference_doctype != spec["credit_doctype"]:
			push.not_supported(_("a refund allocated to {0} {1}").format(ref.reference_doctype, ref.reference_name))
		entity, qbo_id = push.ensure_reference(ref.reference_doctype, ref.reference_name, api)
		if entity != spec["credit_entity"]:
			push.not_supported(_("a refund allocated to {0} {1}, which is not a return").format(
				ref.reference_doctype, ref.reference_name))
		out.append((str(qbo_id), ref.reference_name, amount))
	return out


def push_link(pe, spec, api, payload, party_id, saved, credits):
	"""
	The $0 Payment / BillPayment that applies the credit notes to the refund.

	Parameters:
		pe (Document, required): The Payment Entry.
		spec (dict, required): REFUNDS entry.
		api (QuickBooksAPI, required): The QuickBooks client.
		payload (dict, required): The Check / Deposit payload (accounts, currency).
		party_id (str, required): QuickBooks customer / vendor id.
		saved (dict, required): The saved Check / Deposit.
		credits (list, required): credit_lines().

	Returns:
		dict: The saved link record.
	"""
	from quickbooks_connector.payments import push

	lines = [{"Amount": amount, "LinkedTxn": [{"TxnId": qbo_id, "TxnType": spec["credit_entity"]}]} for qbo_id, _n, amount in credits]
	lines.append({"Amount": flt(sum(c[2] for c in credits), 2), "LinkedTxn": [{"TxnId": str(saved["Id"]), "TxnType": spec["link_txn"]}]})
	body = {"TotalAmt": 0, "TxnDate": payload["TxnDate"], "Line": lines,
		"PrivateNote": qb_refs.private_note(pe.name, _("links the refund to its credit notes")),
		**{k: payload[k] for k in ("CurrencyRef", "ExchangeRate") if k in payload}}
	if spec["link"] == "Payment":
		body["CustomerRef"] = {"value": str(party_id)}
	else:
		body.update({"VendorRef": {"value": str(party_id)}, "PayType": "Check",
			"CheckPayment": {"BankAccountRef": payload["DepositToAccountRef"]}})
	return push._post(api, spec["link"], body, pe)
