import frappe

from quickbooks_connector.core.settings import get_settings
from quickbooks_connector.purchases.bill_push import create_qb_bill_from_purchase_invoice


def on_purchase_invoice_submit(doc, method=None):
    """Push a submitted Purchase Invoice to QuickBooks.

    Amendment of a synced invoice: always synced, whatever the auto-sync
    setting. Anything else: only when "auto_sync_purchase_invoice" is on.
    """
    from quickbooks_connector.core.doc_hooks import pull_in_progress
    if pull_in_progress(doc):
        return
    if doc.get("amended_from") and frappe.db.get_value("Purchase Invoice", doc.amended_from, "quickbooks_id"):
        sync_amended_purchase_invoice(doc)
        return

    settings = get_settings()
    auto = getattr(settings, "auto_sync_purchase_invoice", 0)
    if not auto:
        return
    try:
        if getattr(doc, "is_return", 0):
            from quickbooks_connector.purchases.manual import manual_create_vendor_credit
            manual_create_vendor_credit(doc.name)
        else:
            create_qb_bill_from_purchase_invoice(doc)
    except Exception as e:
        frappe.log_error("QB Auto Purchase Invoice Sync Error", f"{doc.name}: {str(e)}")


def sync_amended_purchase_invoice(doc):
    """Bill: update the original QuickBooks Bill. Debit note: the original
    VendorCredit was removed on cancel, so create a new one."""
    from quickbooks_connector.purchases.manual import manual_amend_bill, manual_create_vendor_credit
    _clear_copied_quickbooks_fields(doc)

    if getattr(doc, "is_return", 0):
        result = manual_create_vendor_credit(doc.name)
    else:
        result = manual_amend_bill(doc.name)
    if not result.get("success"):
        frappe.db.set_value(
            "Purchase Invoice", doc.name,
            {"quickbooks_sync_status": "Error", "quickbooks_sync_error": result.get("error")},
        )
        frappe.log_error("QB Bill Amend Error", f"{doc.name}: {result.get('error')}")


def on_purchase_invoice_cancel(doc, method=None):
    """Remove the Purchase Invoice's QuickBooks record when it is cancelled: the
    right entity (quickbooks_entity) with the operation QuickBooks accepts
    (api.QB_CANCEL_OPERATION). Never blocks the cancel."""
    from quickbooks_connector.core.doc_hooks import pull_in_progress
    if pull_in_progress(doc):
        return
    from quickbooks_connector.core.cancel import on_cancel_remove_from_qb
    from quickbooks_connector.purchases.order_hooks import after_invoice_change

    on_cancel_remove_from_qb(doc)
    after_invoice_change(doc)  # the QuickBooks PO's note and status follow the bills


def _clear_copied_quickbooks_fields(doc):
    """An amendment must start without QuickBooks fields. The UI amend skips
    no_copy fields, but a server-side frappe.copy_doc() copies them, and a
    copied quickbooks_id made the push think it was already synced."""
    fields = ("quickbooks_id", "quickbooks_entity", "quickbooks_sync_status", "quickbooks_sync_error")
    if any(doc.get(f) for f in fields):
        frappe.db.set_value("Purchase Invoice", doc.name, {f: None for f in fields})
        for f in fields:
            doc.set(f, None)
