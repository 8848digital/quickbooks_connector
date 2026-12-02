import frappe
from quickbooks_connector.api import get_settings
from quickbooks_connector.qb_constants import MINOR_VERSION


def on_payment_entry_cancel(doc, method=None):
    """Void the QuickBooks Payment / BillPayment when its Payment Entry is
    cancelled. This is the only way ERPNext voids a QuickBooks payment:
    there is no separate "void payment" action, so QuickBooks and ERPNext
    can't end up with a voided payment on one side and a live one on the
    other. Never blocks the cancel."""
    from quickbooks_connector.qb_doc_hooks import pull_in_progress
    if pull_in_progress(doc):
        return
    try:
        settings = get_settings()
        if not settings.is_connected:
            return
        if not (getattr(doc, "quickbooks_payment_id", None) or getattr(doc, "quickbooks_bill_payment_id", None)):
            return
        _void_in_quickbooks(doc)
    except Exception as e:
        frappe.log_error("QB Payment Void Error", f"{doc.name}: {str(e)}")


def _void_in_quickbooks(doc):
    from quickbooks_connector.api import QuickBooksAPI

    api = QuickBooksAPI()
    if doc.get("quickbooks_payment_id"):
        entity, field, qb_id = "Payment", "quickbooks_payment_id", str(doc.quickbooks_payment_id)
    else:
        entity, field, qb_id = "BillPayment", "quickbooks_bill_payment_id", str(doc.quickbooks_bill_payment_id)
    endpoint = entity.lower()
    current = api.make_request(f"{endpoint}/{qb_id}", params={"minorversion": MINOR_VERSION}).get(entity, {})
    sync_token = current.get("SyncToken")
    if sync_token is None:
        frappe.throw(f"No SyncToken for QuickBooks {entity} {qb_id}")
    body = {"Id": qb_id, "SyncToken": str(sync_token), "sparse": True}
    try:
        api.make_request(endpoint, method="POST", data=body, params={"minorversion": MINOR_VERSION, "operation": "void"})
    except frappe.ValidationError:
        if entity != "Payment":
            raise
        # void refused: zero the payment instead
        api.make_request(endpoint, method="POST", data={**body, "TotalAmt": 0, "Line": []},
            params={"minorversion": MINOR_VERSION})
    frappe.db.set_value("Payment Entry", doc.name, field, "")
