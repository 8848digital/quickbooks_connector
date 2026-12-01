import frappe

from quickbooks_connector.qb_constants import MINOR_VERSION
from quickbooks_connector.api import create_qb_bill_from_purchase_invoice, get_settings


def on_purchase_invoice_submit(doc, method=None):
    """Push a submitted Purchase Invoice to QuickBooks.

    Amendment of a synced invoice: always synced, whatever the auto-sync
    setting. Anything else: only when "auto_sync_purchase_invoice" is on.
    """
    if doc.get("amended_from") and frappe.db.get_value("Purchase Invoice", doc.amended_from, "quickbooks_id"):
        sync_amended_purchase_invoice(doc)
        return

    settings = get_settings()
    auto = getattr(settings, "auto_sync_purchase_invoice", 0)
    if not auto:
        return
    try:
        if getattr(doc, "is_return", 0):
            from quickbooks_connector.api import manual_create_vendor_credit
            manual_create_vendor_credit(doc.name)
        else:
            create_qb_bill_from_purchase_invoice(doc)
    except Exception as e:
        frappe.log_error("QB Auto Purchase Invoice Sync Error", f"{doc.name}: {str(e)}")


def sync_amended_purchase_invoice(doc):
    """Bill: update the original QuickBooks Bill. Debit note: the original
    VendorCredit was removed on cancel, so create a new one."""
    from quickbooks_connector.api import manual_amend_bill, manual_create_vendor_credit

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
    """Void Purchase Invoice Bill in QB — never blocks cancel"""

    try:
        settings = get_settings()
        if not settings.is_connected:
            return
        if not doc.quickbooks_id:
            return
        
        from quickbooks_connector.api import QuickBooksAPI
        api = QuickBooksAPI()
        
        qb_response = api.make_request(
            f"bill/{doc.quickbooks_id}",
            params={"minorversion": MINOR_VERSION}
        )
        bill_data = qb_response.get("Bill", {})
        sync_token = bill_data.get("SyncToken")
        
        if not sync_token:
            frappe.log_error("QB Bill Void", f"No SyncToken for {doc.quickbooks_id}")
            return
            
        api.make_request(
            "bill",
            method="POST",
            data={
                "Id": str(doc.quickbooks_id),
                "SyncToken": str(sync_token),
                "sparse": True
            },
            params={"minorversion": MINOR_VERSION, "operation": "void"}
        )
        
        frappe.db.set_value("Purchase Invoice", doc.name, "quickbooks_sync_status", "Voided")
        frappe.db.commit()
        
    except Exception as e:
        frappe.log_error(
            "QB Bill Void Error",
            f"PI: {doc.name}, QB ID: {doc.quickbooks_id}, Error: {str(e)}"
        )
