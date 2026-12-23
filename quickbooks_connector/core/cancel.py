# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Cancelling an ERPNext document removes (voids or deletes) its QuickBooks
record, after recording what it was."""

import frappe
from frappe import _

from quickbooks_connector.core import entity_map as qb_entity_map
from quickbooks_connector.core import issues as qb_issues
from quickbooks_connector.core import push_registry as qb_push_registry
from quickbooks_connector.core import client as core_client
from quickbooks_connector.core import settings as core_settings
from quickbooks_connector.core import sync_log as sync_log
from quickbooks_connector.core.constants import MINOR_VERSION


QB_ENTITY_ENDPOINT = {
    "Invoice": "invoice",
    "SalesReceipt": "salesreceipt",
    "CreditMemo": "creditmemo",
    "Bill": "bill",
    "VendorCredit": "vendorcredit",
    "Purchase": "purchase",
}


# What QuickBooks accepts when the ERPNext document is cancelled. Tested on
# the US sandbox (docs/TWO_WAY_SYNC_PLAN.md §8): Bill, VendorCredit and
# CreditMemo reject "void", so they are deleted. Invoices are voided, and so
# are SalesReceipts (the pull already reads voided SalesReceipts:
# qb_pull.VOIDABLE_ENTITIES). A Purchase (paid Purchase Invoice) is deleted,
# as the Bill it replaces.
QB_CANCEL_OPERATION = {
    "Invoice": "void",
    "SalesReceipt": "void",
    "CreditMemo": "delete",
    "Bill": "delete",
    "VendorCredit": "delete",
    "Purchase": "delete",
}


def qb_entity_of(doc):
    """QuickBooks entity behind doc.quickbooks_id.

    Documents synced before quickbooks_entity existed fall back to the
    document type: a return is a CreditMemo / VendorCredit.
    """
    if doc.get("quickbooks_entity"):
        return doc.quickbooks_entity
    if doc.doctype == "Sales Invoice":
        return "CreditMemo" if doc.get("is_return") else "Invoice"
    return "VendorCredit" if doc.get("is_return") else "Bill"


# How QuickBooks takes a void, when it is not "operation=void". A SalesReceipt
# is voided by a sparse update with include=void: "operation=void" on a
# SalesReceipt voids a card charge, and QuickBooks refuses it for a cash
# receipt (error 6000 "You can't void this credit card amount", site1 live
# test of #37, receipt 1074).
QB_VOID_PARAMS = {
    "SalesReceipt": {"operation": "update", "include": "void"},
}


def remove_qb_transaction(api, entity, qb_id, before_remove=None):
    """Void or delete a QuickBooks transaction; returns the operation used.

    before_remove(operation, current_qbo_record) runs after the record is
    read and before it is voided / deleted.
    """
    endpoint = QB_ENTITY_ENDPOINT[entity]
    current = api.make_request(f"{endpoint}/{qb_id}", params={"minorversion": MINOR_VERSION}).get(entity) or {}
    if current.get("SyncToken") is None:
        frappe.throw(_("QuickBooks {0} {1} not found").format(entity, qb_id))

    operation = QB_CANCEL_OPERATION[entity]
    if before_remove:
        before_remove(operation, current)
    body = {"Id": str(qb_id), "SyncToken": str(current["SyncToken"])}
    if operation == "void":
        body["sparse"] = True
    params = {"minorversion": MINOR_VERSION, "operation": operation}
    if operation == "void":
        params.update(QB_VOID_PARAMS.get(entity, {}))
    api.make_request(endpoint, method="POST", data=body, params=params)
    return operation


def _record_qb_deletion(doc, entity, operation, qbo):
    """Before a QuickBooks record is deleted (it can't be voided), keep what
    it was: a Comment on the ERPNext document and a Sync Log entry."""
    if operation != "delete":
        return
    details = {
        "document": doc.name,
        "qb_entity": entity,
        "qb_id": qbo.get("Id"),
        "doc_number": qbo.get("DocNumber"),
        "amount": qbo.get("TotalAmt"),
        "currency": (qbo.get("CurrencyRef") or {}).get("value"),
        "txn_date": qbo.get("TxnDate"),
    }
    doc.add_comment(
        "Comment",
        _("Deleting QuickBooks {0} {1} (DocNumber {2}, amount {3} {4}, dated {5}) because this document was cancelled. "
          "QuickBooks can't void a {0}, so it is deleted.").format(
            entity, details["qb_id"], details["doc_number"] or "-", details["amount"],
            details["currency"] or "", details["txn_date"] or "-"),
    )
    sync_log.log_action(
        f"QuickBooks {entity} deleted (ERPNext {doc.doctype} cancelled)",
        details, status="Info", entity_type=entity, entity_id=details["qb_id"],
    )


def on_cancel_remove_from_qb(doc):
    """Cancel hook for Sales and Purchase Invoices. Never blocks the cancel:
    a failure is stored on the document and in the Error Log."""
    settings = core_settings.get_settings()
    if not settings.is_connected or not doc.get("quickbooks_id"):
        return
    from quickbooks_connector.pull import deleted as qb_deleted

    if qb_deleted.own_record_gone(doc):  # deleted or voided in QuickBooks already: nothing to remove
        return
    entity = qb_entity_of(doc)
    # the pull must not take our own void / delete for one made in QuickBooks (not committed yet)
    qb_push_registry.remember_deleted(entity, doc.quickbooks_id, doc.doctype, doc.name)
    try:
        operation = remove_qb_transaction(
            core_client.QuickBooksAPI(), entity, doc.quickbooks_id,
            before_remove=lambda op, qbo: _record_qb_deletion(doc, entity, op, qbo),
        )
    except Exception as e:
        frappe.db.set_value(doc.doctype, doc.name, "quickbooks_sync_error", f"{entity} {doc.quickbooks_id}: {e}")
        frappe.log_error(f"QB {entity} Cancel Error", f"{doc.doctype} {doc.name}, QB ID {doc.quickbooks_id}: {e}")
        qb_issues.record_failure("Push", f"Could not remove QuickBooks {entity} {doc.quickbooks_id}: {e}", entity=entity,
            qbo_id=doc.quickbooks_id, reference_doctype=doc.doctype, reference_name=doc.name, operation="Cancel",
            details={"error": str(e), "traceback": frappe.get_traceback()})
        return
    qb_issues.resolve("Push", reference_doctype=doc.doctype, reference_name=doc.name)
    frappe.db.set_value(
        doc.doctype, doc.name,
        {"quickbooks_sync_status": "Voided" if operation == "void" else "Deleted", "quickbooks_sync_error": ""},
    )
    qb_entity_map.set_status(entity, doc.quickbooks_id, "Cancelled" if operation == "void" else "Deleted in QuickBooks")
    sync_log.log_action(
        f"ERPNext {doc.doctype} Cancelled -> QuickBooks {entity} {operation}",
        {"document": doc.name, "qb_id": doc.quickbooks_id, "entity": entity, "operation": operation},
        status="Success", entity_type=entity, entity_id=doc.quickbooks_id,
    )
