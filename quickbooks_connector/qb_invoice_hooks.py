import frappe

from quickbooks_connector.api import create_qb_invoice_from_sales_invoice, get_settings


def on_sales_invoice_submit(doc, method=None):
    """Push a submitted Sales Invoice to QuickBooks.

    Amendment of a synced invoice: always synced (the cancel already voided
    the original in QuickBooks), whatever the auto-sync setting.
    Anything else: only when "auto_sync_sales_invoice" is on.
    """
    from quickbooks_connector.qb_doc_hooks import pull_in_progress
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
            from quickbooks_connector.api import manual_create_credit_memo
            manual_create_credit_memo(doc.name)
        else:
            create_qb_invoice_from_sales_invoice(doc)
    except Exception as e:
        frappe.log_error("QB Auto Invoice Sync Error", f"{doc.name}: {str(e)}")


def sync_amended_sales_invoice(doc):
    """Invoice: update the original QuickBooks Invoice in place.
    Return: the original CreditMemo was removed on cancel, so create a new one."""
    from quickbooks_connector.api import manual_amend_invoice, manual_create_credit_memo
    _clear_copied_quickbooks_fields(doc)

    if getattr(doc, "is_return", 0):
        result = manual_create_credit_memo(doc.name)
    else:
        result = manual_amend_invoice(doc.name)
    if not result.get("success"):
        frappe.db.set_value(
            "Sales Invoice", doc.name,
            {"quickbooks_sync_status": "Error", "quickbooks_sync_error": result.get("error")},
        )
        frappe.log_error("QB Invoice Amend Error", f"{doc.name}: {result.get('error')}")


def on_sales_invoice_cancel(doc, method=None):
    """Remove the Sales Invoice's QuickBooks record when it is cancelled: the
    right entity (quickbooks_entity) with the operation QuickBooks accepts
    (api.QB_CANCEL_OPERATION). Never blocks the cancel."""
    from quickbooks_connector.qb_doc_hooks import pull_in_progress
    if pull_in_progress(doc):
        return
    from quickbooks_connector.api import on_cancel_remove_from_qb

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
