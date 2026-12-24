import frappe

from quickbooks_connector.core.settings import get_settings
from quickbooks_connector.sales.invoice_push import create_qb_invoice_from_sales_invoice


def on_sales_invoice_submit(doc, method=None):
    """Push a submitted Sales Invoice to QuickBooks.

    Amendment of a synced invoice: always synced (the cancel already voided
    the original in QuickBooks), whatever the auto-sync setting.
    Anything else: only when "auto_sync_sales_invoice" is on.
    """
    from quickbooks_connector.core.doc_hooks import pull_in_progress
    if pull_in_progress(doc):
        return
    if doc.get("amended_from") and frappe.db.get_value("Sales Invoice", doc.amended_from, "quickbooks_id"):
        sync_amended_sales_invoice(doc)
        return

    settings = get_settings()
    auto = getattr(settings, "auto_sync_sales_invoice", 0)
    if not auto:
        return
    try:
        if getattr(doc, "is_return", 0):
            from quickbooks_connector.sales.manual import manual_create_credit_memo
            manual_create_credit_memo(doc.name)
        else:
            create_qb_invoice_from_sales_invoice(doc)
    except Exception as e:
        frappe.log_error("QB Auto Invoice Sync Error", f"{doc.name}: {str(e)}")


def sync_amended_sales_invoice(doc):
    """Invoice: update the original QuickBooks Invoice in place.
    Return: the original CreditMemo was removed on cancel, so create a new one."""
    from quickbooks_connector.sales.manual import manual_amend_invoice, manual_create_credit_memo
    _clear_copied_quickbooks_fields(doc)

    if getattr(doc, "is_return", 0):
        result = manual_create_credit_memo(doc.name)
    elif _new_record_on_amend(doc):
        result = _create_again(doc)
    else:
        result = manual_amend_invoice(doc.name)
    if not result.get("success"):
        frappe.db.set_value(
            "Sales Invoice", doc.name,
            {"quickbooks_sync_status": "Error", "quickbooks_sync_error": result.get("error")},
        )
        frappe.log_error("QB Invoice Amend Error", f"{doc.name}: {result.get('error')}")


def _new_record_on_amend(doc):
    """
    Whether the amendment gets a new QuickBooks record instead of updating
    the original Invoice: a paid (POS) amendment is a SalesReceipt, an
    original SalesReceipt can't be updated as an Invoice (the cancel voided
    it), and an original deleted or voided in QuickBooks is not reused.

    Parameters:
        doc (Document, required): The amended Sales Invoice.

    Returns:
        bool
    """
    from quickbooks_connector.pull import deleted as qb_deleted
    from quickbooks_connector.sales import sales_receipt_push as qb_sales_receipt_push

    original = frappe.db.get_value("Sales Invoice", doc.amended_from, "quickbooks_entity")
    return (qb_sales_receipt_push.is_sales_receipt(doc) or original == qb_sales_receipt_push.ENTITY
        or qb_deleted.removed_in_quickbooks("Sales Invoice", doc.amended_from))


def _create_again(doc):
    """
    Push the amendment as a new QuickBooks record.

    Parameters:
        doc (Document, required): The amended Sales Invoice.

    Returns:
        dict: success, and error when it failed.
    """
    try:
        create_qb_invoice_from_sales_invoice(frappe.get_doc("Sales Invoice", doc.name))
    except Exception as e:
        return {"success": False, "error": str(e)}
    return {"success": True}


def on_sales_invoice_cancel(doc, method=None):
    """Remove the Sales Invoice's QuickBooks record when it is cancelled: the
    right entity (quickbooks_entity) with the operation QuickBooks accepts
    (api.QB_CANCEL_OPERATION). Never blocks the cancel."""
    from quickbooks_connector.core.doc_hooks import pull_in_progress
    if pull_in_progress(doc):
        return
    from quickbooks_connector.core.cancel import on_cancel_remove_from_qb

    on_cancel_remove_from_qb(doc)


def _clear_copied_quickbooks_fields(doc):
    """An amendment must start without QuickBooks fields. The UI amend skips
    no_copy fields, but a server-side frappe.copy_doc() copies them, and a
    copied quickbooks_id made the push think it was already synced."""
    fields = ("quickbooks_id", "quickbooks_entity", "quickbooks_sync_status", "quickbooks_sync_error")
    if any(doc.get(f) for f in fields):
        frappe.db.set_value("Sales Invoice", doc.name, {f: None for f in fields})
        for f in fields:
            doc.set(f, None)
