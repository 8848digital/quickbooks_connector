"""$0 QuickBooks payments that link records, the way QuickBooks' own "apply
credit" does.

A $0 Payment (customer) or $0 BillPayment (vendor) holds the charges
(Invoice / Bill, or a JournalEntry that adds to what the party owes) and the
credits (CreditMemo / VendorCredit, or a JournalEntry that lowers it); the two
totals are equal, no money moves. Sandbox: F1 (CreditMemo + Invoice), F2
(JournalEntry + Bill) and the Day 2 check (JournalEntry + Invoice, Invoice 10
-> 6). Used for:

- a credit / debit note allocated in ERPNext (Payment Reconciliation makes a
  system Journal Entry): role "Credit Link" on that Journal Entry;
- a pushed Journal Entry whose rows reference invoices or bills: role
  "Reference Link" on the Journal Entry.

One link per ERPNext document and role (its Entity Map row). sync_link()
makes QuickBooks hold exactly the wanted lines: it creates, updates or
deletes the $0 payment.
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate

from quickbooks_connector.core import entity_map as qb_entity_map
from quickbooks_connector.core import push_registry as qb_push_registry
from quickbooks_connector.core import refs as qb_refs
from quickbooks_connector.core.constants import MINOR_VERSION

PARAMS = {"minorversion": MINOR_VERSION}
# ERPNext party type -> (QuickBooks payment entity, its party reference)
LINK_ENTITY = {"Customer": ("Payment", "CustomerRef"), "Supplier": ("BillPayment", "VendorRef")}
# QuickBooks records that lower what the party owes when linked in a payment
CREDIT_TYPES = ("CreditMemo", "VendorCredit")


def sync_link(doc, role, party_type, party, records, api, currency=None, rate=None):
	"""
	Make the document's $0 link in QuickBooks hold exactly these records.

	Parameters:
		doc (Document, required): The ERPNext document that owns the link.
		role (str, required): Entity Map role, "Credit Link" or "Reference Link".
		party_type (str, required): "Customer" or "Supplier".
		party (str, required): The ERPNext party.
		records (list, required): (QuickBooks entity, id, amount) to link; an
			empty list removes the link.
		api (QuickBooksAPI, required): QuickBooks client.
		currency (str, optional): A foreign currency, when not the home one.
		rate (float, optional): Its exchange rate.

	Returns:
		str: The $0 payment's QuickBooks id, or None when there is no link.
	"""
	entity, party_ref = LINK_ENTITY[party_type]
	row = linked_row(doc, role)
	wanted = [payment_line(amount, txn_id, txn_type) for txn_type, txn_id, amount in records if flt(amount, 2) > 0]
	if not wanted:
		remove_link(doc, role, api, _("nothing to apply any more"))
		return None

	current = __get(api, row.qbo_entity, row.qbo_id) if row and row.qbo_entity == entity else None
	if current and same_lines(current.get("Line") or [], wanted):
		return str(row.qbo_id)

	from quickbooks_connector.masters import ensure as qb_masters

	payload = {
		party_ref: {"value": qb_masters.ensure_master(party_type, party, api)},
		"TxnDate": str(getdate(doc.get("posting_date"))),
		"TotalAmt": 0,
		"PrivateNote": qb_refs.private_note(doc.name, _("links records applied to each other in ERPNext")),
		"Line": wanted,
	}
	if currency:
		payload.update({"CurrencyRef": {"value": currency}, "ExchangeRate": flt(rate) or 1})
	if entity == "BillPayment":
		payload.update(__no_money_source(api))
	if current:
		payload.update({"Id": str(current["Id"]), "SyncToken": str(current["SyncToken"])})
	elif row:
		remove_link(doc, role, api, _("replaced by a link for another party"))
	saved = qb_push_registry.post(api, entity, payload, doc.doctype, doc.name, PARAMS)
	if not saved.get("Id"):
		frappe.throw(_("QuickBooks returned no {0}").format(entity))
	qb_entity_map.record(doc.doctype, doc.name, entity, saved, "Push", origin="ERPNext", role=role)
	return str(saved["Id"])


def remove_link(doc, role, api, reason):
	"""
	Delete the document's $0 link in QuickBooks, with a comment and Sync Log
	entry saying why (QuickBooks accepts delete on a $0 Payment and a
	BillPayment).

	Parameters:
		doc (Document, required): The ERPNext document that owns the link.
		role (str, required): Entity Map role.
		api (QuickBooksAPI, required): QuickBooks client.
		reason (str, required): Why it is removed, for the comment.

	Returns:
		bool: True when a link was deleted.
	"""
	from quickbooks_connector.core.sync_log import log_action

	row = linked_row(doc, role)
	if not row:
		return False
	current = __get(api, row.qbo_entity, row.qbo_id)
	if current:
		doc.add_comment("Comment", _("Deleted the $0 QuickBooks {0} {1} that applied records to each other: {2}.").format(
			row.qbo_entity, row.qbo_id, reason))
		log_action(f"QuickBooks $0 {row.qbo_entity} link deleted", {"document": doc.name, "qb_id": row.qbo_id,
			"reason": str(reason), "lines": current.get("Line")}, status="Info", entity_type=row.qbo_entity, entity_id=row.qbo_id)
		api.make_request(row.qbo_entity.lower(), method="POST", data={"Id": str(row.qbo_id),
			"SyncToken": str(current["SyncToken"])}, params={**PARAMS, "operation": "delete"})
	qb_entity_map.set_status(row.qbo_entity, row.qbo_id, "Deleted in QuickBooks")
	return True


def linked_row(doc, role):
	"""
	The document's live Entity Map row for a link role.

	Parameters:
		doc (Document, required): The ERPNext document.
		role (str, required): Entity Map role.

	Returns:
		frappe._dict: The row, or None.
	"""
	row = qb_entity_map.for_document(doc.doctype, doc.name, role=role)
	return row if row and row.status == "Linked" else None


def payment_line(amount, txn_id, txn_type):
	"""
	A QuickBooks payment line applying one record.

	Parameters:
		amount (float, required): Amount applied.
		txn_id (str, required): The record's QuickBooks id.
		txn_type (str, required): Its entity (Invoice, CreditMemo, JournalEntry...).

	Returns:
		dict: The line.
	"""
	return {"Amount": flt(amount, 2), "LinkedTxn": [{"TxnId": str(txn_id), "TxnType": txn_type}]}


def same_lines(current, wanted):
	"""
	Whether two lists of payment lines apply the same records by the same amounts.

	Parameters:
		current (list, required): Lines as QuickBooks returns them.
		wanted (list, required): Lines as payment_line() builds them.

	Returns:
		bool: True when equal.
	"""
	def key(lines):
		return sorted((__txn(line), flt(line.get("Amount"), 2)) for line in lines)

	return key(current) == key(wanted)


def __txn(line):
	"""
	The (type, id) a payment line applies.

	Parameters:
		line (dict, required): A QuickBooks payment line.

	Returns:
		tuple: (TxnType, TxnId).
	"""
	txn = (line.get("LinkedTxn") or [{}])[0]
	return txn.get("TxnType"), str(txn.get("TxnId"))


def __get(api, entity, qbo_id):
	"""
	A QuickBooks record, or None when it no longer exists.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		entity (str, required): Its entity.
		qbo_id (str, required): Its id.

	Returns:
		dict: The record, or None.
	"""
	return api.make_request(f"{entity.lower()}/{qbo_id}", params=PARAMS, missing_ok=True).get(entity)


def __no_money_source(api):
	"""
	BillPayment needs a pay type and account even at $0: a bank account
	(nothing is paid from it).

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.

	Returns:
		dict: PayType and CheckPayment fields.
	"""
	from quickbooks_connector.payments import credits as qb_credits

	return {"PayType": "Check", "CheckPayment": {"BankAccountRef": {"value": qb_credits._bank_account_id(api)}}}
