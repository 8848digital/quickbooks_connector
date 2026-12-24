# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Sales Invoice -> QuickBooks Invoice (and SalesReceipt, through
qb_sales_receipt_push): the payload, the push and its status."""

import frappe
from frappe import _
from frappe.utils import cint
from frappe.utils import now_datetime

from quickbooks_connector.core import address as qb_address
from quickbooks_connector.core import currency as qb_currency
from quickbooks_connector.core import issues as qb_issues
from quickbooks_connector.core import refs as qb_refs
from quickbooks_connector.masters import classes as qb_classes
from quickbooks_connector.masters import ensure as qb_masters
from quickbooks_connector.tax import payloads as qb_tax
from quickbooks_connector.tax import totals as qb_totals
from quickbooks_connector.sales import sales_receipt_push as qb_sales_receipt_push
from quickbooks_connector.core import client as core_client
from quickbooks_connector.core import push_state as push_state
from quickbooks_connector.core import settings as core_settings
from quickbooks_connector.core import sync_log as sync_log
from quickbooks_connector.core.constants import MINOR_VERSION


@frappe.whitelist()
@qb_issues.track_push("Sales Invoice")
def push_sales_invoice_to_quickbooks(sales_invoice_name: str):
    """
    Manual push button: ERPNext Sales Invoice -> QuickBooks Invoice
    """
    try:
        si = frappe.get_doc("Sales Invoice", sales_invoice_name)

        if si.docstatus != 1:
            frappe.throw(_("Sales Invoice must be Submitted before syncing to QuickBooks."))

        result = create_qb_invoice_from_sales_invoice(si)

        message = f"Invoice synced to QuickBooks. QB {result.get('entity') or 'Invoice'} ID: {result.get('qb_invoice_id')}"
        if result.get("warning"):
            message += f"<br><br>Warning: {result['warning']}"

        return {
            "success": True,
            "message": message,
            "qb_invoice_id": result.get("qb_invoice_id")
        }

    except Exception as e:
        frappe.log_error("QuickBooks Invoice Push Error", f"{sales_invoice_name}: {str(e)}")
        return {"success": False, "error": str(e)}


@qb_issues.track_push("Sales Invoice")
def create_qb_invoice_from_sales_invoice(si):
    """
    Core logic:
    - Prevent duplicates
    - Build payload
    - POST to QuickBooks /invoice endpoint
    - Save QB Invoice ID back on ERPNext Sales Invoice
    """

    from quickbooks_connector.pull import deleted as qb_deleted

    qb_deleted.prepare_resend(si)  # deleted in QuickBooks: the id is cleared and the invoice sent again
    if getattr(si, "quickbooks_id", None):
        return {"qb_invoice_id": si.quickbooks_id, "skipped": True}
    # a paid (POS) invoice is a SalesReceipt: an Invoice would show it unpaid
    entity = "SalesReceipt" if qb_sales_receipt_push.is_sales_receipt(si) else "Invoice"
    endpoint = entity.lower()
    if cint(getattr(si, "is_pos", 0)):
        try:
            qb_sales_receipt_push.check(si)
        except qb_sales_receipt_push.NotSupported as e:
            _mark_sales_invoice_sync_error(si, str(e))
            raise

    settings = core_settings.get_settings()
    api = core_client.QuickBooksAPI()
    classes = qb_classes.state(settings, api)


    push_state._ensure_masters(qb_masters.ensure_sales_masters, si, _mark_sales_invoice_sync_error)
    qb_customer_id = frappe.db.get_value("Customer", si.customer, "quickbooks_id")
    if not qb_customer_id:
        msg = f"Customer '{si.customer}' does not have QuickBooks ID. Sync customers first."
        _mark_sales_invoice_sync_error(si, msg)
        frappe.throw(_(msg))

    # UK: VAT code from the invoice rate. US: "TAX" / "NON".
    tax_code_id = qb_tax.sales_line_tax_code(si, settings)

    lines = []
    for row in si.items:
        qb_item_id = frappe.db.get_value("Item", row.item_code, "quickbooks_id")
        if not qb_item_id:
            msg = f"Item '{row.item_code}' missing QuickBooks ID. Sync items first."
            _mark_sales_invoice_sync_error(si, msg)
            frappe.throw(_(msg))

        line = {
            "DetailType": "SalesItemLineDetail",
            "Amount": float(row.amount),
            "Description": row.description or row.item_name or row.item_code,
            "SalesItemLineDetail": {
                "ItemRef": {"value": str(qb_item_id)},
                "Qty": float(row.qty),
                "UnitPrice": float(row.rate),
                "TaxCodeRef": {"value": tax_code_id}
            }
        }
        lines.append(qb_classes.add_line_class(line, row, api, classes))

    if not lines:
        msg = "Sales Invoice has no items. Cannot sync."
        _mark_sales_invoice_sync_error(si, msg)
        frappe.throw(_(msg))

    doc_number = qb_refs.doc_number(si.name, "Invoice", "Sales Invoice")

    payload = {
        "CustomerRef": {"value": str(qb_customer_id)},
        "DocNumber": doc_number,
        "TxnDate": str(si.posting_date),
        "DueDate": str(si.due_date),
        "Line": lines
    }

    if si.customer_address:
        try:
            addr = frappe.get_doc("Address", si.customer_address)
            bill_addr = {}
            if addr.address_line1:
                bill_addr["Line1"] = addr.address_line1
            if addr.address_line2:
                bill_addr["Line2"] = addr.address_line2
            if addr.city:
                bill_addr["City"] = addr.city
            if addr.state:
                bill_addr["CountrySubDivisionCode"] = qb_address.subdivision_code(addr.state, settings)
            if addr.pincode:
                bill_addr["PostalCode"] = addr.pincode
            if addr.country:
                bill_addr["Country"] = addr.country
            if bill_addr:
                payload["BillAddr"] = bill_addr
        except Exception:
            pass


    try:
        customer_email = None
        
        if si.customer_address:
            customer_email = frappe.db.get_value(
                "Address", si.customer_address, "email_id"
            )

        if not customer_email and getattr(si, 'contact_email', None):
            customer_email = si.contact_email
    
        if not customer_email:
            customer_email = frappe.db.get_value(
                "Customer", si.customer, "email_id"
            )
        if customer_email:
            payload["BillEmail"] = {"Address": customer_email}
    except Exception:
        pass

    if si.payment_terms_template and entity == "Invoice":
        try:
            terms_response = api.make_request(
                "query?query=SELECT * FROM Term",
                params={"minorversion": MINOR_VERSION}
            )
            terms_list = terms_response.get('QueryResponse', {}).get('Term', [])
            template_name = si.payment_terms_template.lower().strip()
            matched_term = None
            for term in terms_list:
                qb_term_name = term.get('Name', '').lower().strip()
    
                if qb_term_name == template_name:
                    matched_term = term
                    break
                if template_name.replace(' ', '') == qb_term_name.replace(' ', ''):
                    matched_term = term
                    break
                import re
                erp_numbers = re.findall(r'\d+', template_name)
                qb_numbers = re.findall(r'\d+', qb_term_name)
                if erp_numbers and qb_numbers and erp_numbers[0] == qb_numbers[0]:
                    matched_term = term
                    break
            if matched_term:
                payload["SalesTermRef"] = {"value": str(matched_term.get('Id'))}
        except Exception:
            pass
    elif si.due_date:
        payload["DueDate"] = str(si.due_date)

    # Tax handling per region (UK: GlobalTaxCalculation, US: TxnTaxDetail)
    qb_tax.apply_sales_tax(payload, si, settings, api=api)
    qb_totals.apply_sales_discount(payload, si, settings, api)
    qb_totals.apply_sales_charges(payload, si, settings, api, classes)
    qb_totals.apply_sales_rounding(payload, si, settings, api, classes)
    qb_currency.apply_to_payload(payload, si)
    qb_classes.apply_header(payload, si, entity, api, classes)
    if entity == "SalesReceipt":
        qb_sales_receipt_push.apply_to_payload(payload, si, api, settings)

    # Create invoice in QB (or update the one an earlier, failed push created)
    push_state._reuse_earlier_push(api, payload, "Sales Invoice", si.name, entity)
    qb_response = api.make_request(endpoint, method="POST", data=payload, params={"minorversion": MINOR_VERSION})

    qb_invoice = qb_response.get(entity) or qb_response
    qb_invoice_id = None

    if isinstance(qb_invoice, dict):
        qb_invoice_id = qb_invoice.get("Id")

    if not qb_invoice_id:
        msg = f"QuickBooks {entity} creation failed. Response: {frappe.as_json(qb_response)}"
        _mark_sales_invoice_sync_error(si, msg)
        frappe.throw(_(msg))
    push_state._remember_push("Sales Invoice", si.name, entity, qb_invoice)

    qb_invoice = _complete_us_ast_override(
        payload, qb_invoice, si, settings,
        lambda update: api.make_request(
            endpoint, method="POST", data=update, params={"minorversion": MINOR_VERSION}
        ).get(entity)
    )
    tax_warning = _us_sales_tax_warning(qb_invoice, si, settings, entity)

    si.db_set("quickbooks_id", qb_invoice_id)
    si.db_set("quickbooks_entity", entity)
    push_state._store_sync_token("Sales Invoice", si.name, qb_invoice, entity)
    si.db_set("quickbooks_doc_number", doc_number)
    si.db_set("quickbooks_last_sync", now_datetime())
    si.db_set("quickbooks_sync_status", SYNC_STATUS_WARNING if tax_warning else "Synced")
    si.db_set("quickbooks_sync_error", tax_warning or "")

    sync_log.log_action(
        f"ERPNext Invoice -> QuickBooks {entity} Created",
        {
            "sales_invoice": si.name,
            "qb_invoice_id": qb_invoice_id,
            "qb_doc_number": doc_number
        },
        entity_type=entity,
        entity_id=qb_invoice_id
    )

    result = {"qb_invoice_id": qb_invoice_id}
    if entity != "Invoice":
        result["entity"] = entity
    if tax_warning:
        result["warning"] = tax_warning
    return result


def _complete_us_ast_override(sent_payload, entity, doc, settings, post_update):
    """Finish Intuit's AST override when the TaxCode was only known after the
    Invoice / CreditMemo was created (US, AST on, no us_sales_tax_code).

    post_update(update) sends the sparse update and returns the updated entity.
    Never raises, since the document already exists in QuickBooks. Returns the
    latest entity.
    """
    try:
        update = qb_tax.ast_override_update(sent_payload, entity, doc, settings)
        if not update:
            return entity
        return post_update(update) or entity
    except Exception as e:
        frappe.log_error(
            title="QuickBooks AST Override Error",
            message=f"{doc.name}: {str(e)}"
        )
        return entity


SYNC_STATUS_WARNING = "Synced with Warning"


def _us_sales_tax_warning(entity, doc, settings, entity_type):
    """US only: warning text if QuickBooks' TotalTax differs from ERPNext's
    sales tax by more than 0.01, else None. The sync itself is kept; the
    mismatch is logged so it can be reviewed in QuickBooks.
    """
    mismatch = qb_tax.tax_mismatch(entity, doc, settings)
    if not mismatch:
        return None
    qb_total, erp_total = mismatch
    message = (
        f"Sales tax mismatch: QuickBooks TotalTax {qb_total:.2f}, "
        f"ERPNext sales tax {erp_total:.2f}. Synced; please review the "
        f"tax in QuickBooks."
    )
    qb_id = entity.get("Id")
    frappe.logger().warning(f"QuickBooks sales tax mismatch for {doc.name}: {message}")
    sync_log.log_action(
        "QuickBooks Sales Tax Mismatch",
        {
            "document": doc.name,
            "qb_id": qb_id,
            "qb_total_tax": qb_total,
            "erpnext_total_tax": erp_total,
        },
        status="Info",
        entity_type=entity_type,
        entity_id=qb_id,
        error=message
    )
    return message


def _mark_sales_invoice_sync_error(si, error_message: str):
    try:
        si.db_set("quickbooks_last_sync", now_datetime())
        si.db_set("quickbooks_sync_status", "Error")
        si.db_set("quickbooks_sync_error", error_message)
    except Exception:
        pass
