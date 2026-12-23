# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Shared push bookkeeping: an earlier push of the same document, the stored
SyncToken, the masters a document needs before it is sent."""

import frappe

from quickbooks_connector.core import entity_map as qb_entity_map
from quickbooks_connector.core.constants import MINOR_VERSION


def _earlier_push(api, doctype, name, entity):
    """
    The QuickBooks record an earlier push of this document created, when that
    push failed before the record was saved on the document (#31). The
    Entity Map row of a pushed record survives a rollback; the document's
    quickbooks_id doesn't.

    Parameters:
        api (QuickBooksAPI, required): The QuickBooks client.
        doctype (str, required): "Sales Invoice" or "Purchase Invoice".
        name (str, required): The document.
        entity (str, required): Invoice, Bill, CreditMemo or VendorCredit.

    Returns:
        dict: The QuickBooks record, or None to create one.
    """
    qbo_id = frappe.db.get_value("QuickBooks Entity Map", {"reference_doctype": doctype, "reference_name": name,
        "qbo_entity": entity, "status": "Linked", "origin": "ERPNext", "realm_id": qb_entity_map.realm_id()}, "qbo_id")
    if not qbo_id:
        return None
    return api.make_request(f"{entity.lower()}/{qbo_id}", params={"minorversion": MINOR_VERSION},
        missing_ok=True).get(entity) or None


def _reuse_earlier_push(api, payload, doctype, name, entity):
    """
    Turn the create into an update of the record an earlier, failed push of
    the document created, so a retry never makes a second one.

    Parameters:
        api (QuickBooksAPI, required): The QuickBooks client.
        payload (dict, required): The create payload; Id and SyncToken are added.
        doctype (str, required): The ERPNext doctype.
        name (str, required): The document.
        entity (str, required): The QuickBooks entity.

    Returns:
        None
    """
    earlier = _earlier_push(api, doctype, name, entity)
    if earlier:
        payload.update({"Id": str(earlier["Id"]), "SyncToken": str(earlier["SyncToken"])})


def _remember_push(doctype, name, entity, record):
    """
    Save a record the push has just created, before the next step runs:
    quickbooks_id on the document and its Entity Map row (kept on rollback).

    Parameters:
        doctype (str, required): The ERPNext doctype.
        name (str, required): The document.
        entity (str, required): The QuickBooks entity.
        record (dict, required): The record QuickBooks returned.

    Returns:
        None
    """
    frappe.db.set_value(doctype, name, "quickbooks_id", str(record["Id"]), update_modified=False)
    frappe.db.set_value(doctype, name, "quickbooks_entity", entity, update_modified=False)
    qb_entity_map.record(doctype, name, entity, record, "Push")


def _store_sync_token(doctype, name, qbo_entity, entity=None):
    """After a successful push: remember the SyncToken QuickBooks returned,
    so the pull doesn't take our change for an edit made in QuickBooks, and
    record the link in the QuickBooks Entity Map."""
    if entity and isinstance(qbo_entity, dict):
        qb_entity_map.record(doctype, name, entity, qbo_entity, "Push")
        from quickbooks_connector.pull import deleted as qb_deleted

        qb_deleted.after_push(doctype, name, entity, qbo_entity)  # comment + close the issue after a resend
    token = qbo_entity.get("SyncToken") if isinstance(qbo_entity, dict) else None
    if token is None:
        return
    try:
        frappe.db.set_value(doctype, name, "quickbooks_sync_token", str(token), update_modified=False)
    except Exception as e:
        # QuickBooks already has the document; a missing token only means the
        # next pull compares it once more (and finds nothing financial).
        frappe.log_error("QuickBooks SyncToken not stored", f"{doctype} {name}: {e}")


MASTER_DOCTYPES = ("Customer", "Supplier", "Item")


def _ensure_masters(ensure, doc, mark_error):
    """Link / create the invoice's missing masters in QuickBooks.
    On failure the invoice is marked with the reason and the error re-raised."""
    try:
        ensure(doc)
    except Exception as e:
        mark_error(doc, str(e))
        raise
