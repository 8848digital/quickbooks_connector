# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Purchase Invoice -> QuickBooks Bill (and Purchase, through
qb_purchase_push): the payload, the push and its status."""

import json
import requests

import frappe
from frappe import _
from frappe.utils import now_datetime, getdate

from quickbooks_connector.core import currency as qb_currency
from quickbooks_connector.core import issues as qb_issues
from quickbooks_connector.core import refs as qb_refs
from quickbooks_connector.masters import classes as qb_classes
from quickbooks_connector.masters import ensure as qb_masters
from quickbooks_connector.tax import payloads as qb_tax
from quickbooks_connector.tax import totals as qb_totals
from quickbooks_connector.purchases import expense_push as qb_purchase_push
from quickbooks_connector.core import push_registry as qb_push_registry
from quickbooks_connector.core import client as core_client
from quickbooks_connector.core import push_state as push_state
from quickbooks_connector.core import settings as core_settings
from quickbooks_connector.core import sync_log as sync_log
from quickbooks_connector.purchases import bill_lines as bill_lines
from quickbooks_connector.core.constants import MINOR_VERSION


@frappe.whitelist()
@qb_issues.track_push("Purchase Invoice")
def push_purchase_invoice_to_quickbooks(purchase_invoice_name: str):
    """
    Manual push button: ERPNext Purchase Invoice -> QuickBooks Bill
    """
    try:
        pi = frappe.get_doc("Purchase Invoice", purchase_invoice_name)

        if pi.docstatus != 1:
            frappe.throw(_("Purchase Invoice must be Submitted before syncing to QuickBooks."))

        result = create_qb_bill_from_purchase_invoice(pi)

        return {
            "success": True,
            "message": f"Bill synced to QuickBooks. QB Bill ID: {result.get('qb_bill_id')}",
            "qb_bill_id": result.get("qb_bill_id")
        }

    except Exception as e:
        frappe.log_error("QuickBooks Bill Push Error", f"{purchase_invoice_name}: {str(e)}")
        return {"success": False, "error": str(e)}


@qb_issues.track_push("Purchase Invoice")
def create_qb_bill_from_purchase_invoice(pi, update=None):
    """
    Purchase Invoice -> QuickBooks Bill, or a QuickBooks Purchase (expense)
    when it is paid (Is Paid, qb_purchase_push). With UK VAT tax handling.

    Parameters:
        pi (Document, required): The Purchase Invoice.
        update (dict, optional): The QuickBooks record to update (Id,
            SyncToken) instead of creating one: an amendment whose original
            still exists (qb_purchase_push.amend).

    Returns:
        dict: qb_bill_id (the QuickBooks id), entity; skipped when already synced.
    """

    from quickbooks_connector.pull import deleted as qb_deleted

    if not update:
        qb_deleted.prepare_resend(pi)  # deleted in QuickBooks: the id is cleared and the bill sent again
        if getattr(pi, "quickbooks_id", None):
            return {"qb_bill_id": pi.quickbooks_id, "skipped": True}
    # a paid invoice is a Purchase (expense): a Bill would show the supplier unpaid
    entity = qb_purchase_push.entity_of(pi)
    if entity == "Purchase":
        try:
            qb_purchase_push.check(pi)
        except qb_purchase_push.NotSupported as e:
            _mark_purchase_invoice_sync_error(pi, str(e))
            raise

    settings = core_settings.get_settings()
    api = core_client.QuickBooksAPI()
    classes = qb_classes.state(settings, api)


    push_state._ensure_masters(qb_masters.ensure_purchase_masters, pi, _mark_purchase_invoice_sync_error)
    qb_vendor_id = frappe.db.get_value("Supplier", pi.supplier, "quickbooks_id")
    if not qb_vendor_id:
        msg = f"Supplier '{pi.supplier}' does not have QuickBooks ID. Sync suppliers first."
        _mark_purchase_invoice_sync_error(pi, msg)
        frappe.throw(_(msg))

    frappe.logger().info(f"Supplier: {pi.supplier}, QB Vendor ID: {qb_vendor_id}")

    invoice_tax_rate = qb_tax.invoice_tax_rate(pi)

    qb_account_id = bill_lines.get_qb_expense_account_id(settings)


    if not qb_account_id:
        frappe.throw(_("No expense account mapped to QuickBooks. Please sync accounts first via Quickbooks Setting → Sync Accounts."))

    frappe.logger().info(f"Using QB account ID: {qb_account_id} for purchase invoice {pi.name}")

    # UK: VAT code from the invoice rate. US: None (bills take no line tax codes).
    tax_code_id = qb_tax.expense_line_tax_code(pi, settings)

    lines = []
    for idx, row in enumerate(pi.items):
        # item line when the row's item is in QuickBooks, else account line
        line = bill_lines._purchase_row_line(row, qb_account_id, tax_code_id, qb_totals.purchase_amount(row, pi, settings),
            f"{row.item_code}: {row.description or row.item_name or ''}", api, settings)
        lines.append(qb_classes.add_line_class(line, row, api, classes))

    if not lines:
        msg = "Purchase Invoice has no items. Cannot sync."
        _mark_purchase_invoice_sync_error(pi, msg)
        frappe.throw(_(msg))

    
    payload = {
        "VendorRef": {
            "value": qb_vendor_id
        },
        "TxnDate": getdate(pi.posting_date).strftime('%Y-%m-%d') if pi.posting_date else getdate(now_datetime()).strftime('%Y-%m-%d'),
        "Line": lines
    }

    # Tax handling per region (UK: GlobalTaxCalculation, US: extra tax line)
    qb_tax.apply_purchase_tax(payload, pi, settings, qb_account_id, api=api, classes=classes)
    qb_totals.apply_purchase_charges(payload, pi, settings, api, classes)
    qb_totals.apply_purchase_rounding(payload, pi, settings, api, classes)
    qb_totals.apply_purchase_write_off(payload, pi, settings, api, classes)
    qb_currency.apply_to_payload(payload, pi)
    qb_classes.apply_header(payload, pi, entity, api, classes)

    if pi.name:
        payload["DocNumber"] = qb_refs.doc_number(pi.name, entity, "Purchase Invoice")

    if getattr(pi, "due_date", None):
        payload["DueDate"] = getdate(pi.due_date).strftime('%Y-%m-%d')
    if entity == "Purchase":
        qb_purchase_push.apply_to_payload(payload, pi, api, settings)

    frappe.logger().debug(f"{entity} Payload: {frappe.as_json(payload)}")

    try:
        if update:
            payload.update({"Id": str(update["Id"]), "SyncToken": str(update["SyncToken"])})
        else:  # create (or update the record an earlier, failed push created)
            push_state._reuse_earlier_push(api, payload, "Purchase Invoice", pi.name, entity)
        if entity == "Purchase":  # registered first: the pull must not bring it back as an expense
            qb_response = {entity: qb_push_registry.post(api, entity, payload, "Purchase Invoice", pi.name,
                params={"minorversion": MINOR_VERSION})}
        else:
            qb_response = api.make_request("bill", method="POST", data=payload, params={"minorversion": MINOR_VERSION})

        qb_bill = qb_response.get(entity) or qb_response
        qb_bill_id = qb_bill.get("Id") if isinstance(qb_bill, dict) else None

        if not qb_bill_id:
            msg = f"QuickBooks {entity} creation failed. Response: {frappe.as_json(qb_response)}"
            _mark_purchase_invoice_sync_error(pi, msg)
            frappe.throw(_(msg))
        push_state._remember_push("Purchase Invoice", pi.name, entity, qb_bill)

        _mark_purchase_invoice_sync_success(pi, qb_bill_id, pi.name, entity)
        push_state._store_sync_token("Purchase Invoice", pi.name, qb_bill, entity)
        from quickbooks_connector.purchases import order_hooks as qb_purchase_order_hooks

        qb_purchase_order_hooks.after_invoice_change(pi)  # the QuickBooks PO's note names this bill

        sync_log.log_action(
            f"ERPNext Purchase Invoice -> QuickBooks {entity} {'Updated' if update else 'Created'}",
            {
                "purchase_invoice": pi.name,
                "qb_bill_id": qb_bill_id,
                "supplier": pi.supplier,
                "total": pi.grand_total,
                "tax_rate": invoice_tax_rate,
                "tax_code_id": tax_code_id,
                "qb_account_id": qb_account_id,
                "vendor_qb_id": qb_vendor_id
            },
            entity_type=entity,
            entity_id=qb_bill_id
        )

        return {"qb_bill_id": qb_bill_id, "entity": entity}

    except requests.exceptions.HTTPError as e:
        error_details = "Unknown error"
        try:
            if e.response and e.response.text:
                error_json = json.loads(e.response.text)
                fault = error_json.get("Fault", {})
                errors = fault.get("Error", [{}])
                if errors:
                    error_details = errors[0].get("Message", "Unknown error")
                    frappe.logger().error(f"QB Error: {error_details}")
                    frappe.logger().error(f"Full Error: {e.response.text}")
        except Exception:
            error_details = str(e)

        msg = f"QuickBooks API Error: {error_details}"
        _mark_purchase_invoice_sync_error(pi, msg)
        frappe.throw(_(msg))

    except Exception as e:
        error_msg = f"QuickBooks API Error: {str(e)}"
        _mark_purchase_invoice_sync_error(pi, error_msg)
        frappe.throw(_(error_msg))


def _mark_purchase_invoice_sync_success(pi, qb_bill_id=None, doc_number=None, entity="Bill"):
    """Mark purchase invoice as successfully synced - SAFE VERSION.
    entity: the QuickBooks entity pushed (Bill or Purchase)."""
    try:
        update_fields = {
            "quickbooks_last_sync": now_datetime(),
            "quickbooks_sync_error": ""
        }
        
    
        try:
            meta = frappe.get_meta("Purchase Invoice")
            if meta.has_field('quickbooks_sync_status'):  # hasattr(meta, ...) was always False
                update_fields["quickbooks_sync_status"] = "Synced"
        except Exception:
            pass
        
        if qb_bill_id:
            update_fields["quickbooks_id"] = qb_bill_id
            update_fields["quickbooks_entity"] = entity
        if doc_number:
            update_fields["quickbooks_doc_number"] = doc_number
        
        
        frappe.db.set_value("Purchase Invoice", pi.name, update_fields)
        frappe.db.commit()
        
    except Exception as e:
        frappe.log_error("Mark Purchase Invoice Sync Success Error", str(e))


def _mark_purchase_invoice_sync_error(pi, error_message: str):
    """Mark purchase invoice as sync error - SAFE VERSION"""
    try:
        update_fields = {
            "quickbooks_last_sync": now_datetime(),
            "quickbooks_sync_error": error_message
        }
        
    
        try:
            meta = frappe.get_meta("Purchase Invoice")
            if meta.has_field('quickbooks_sync_status'):  # hasattr(meta, ...) was always False
                update_fields["quickbooks_sync_status"] = "Error"
        except Exception:
            pass
        
        frappe.db.set_value("Purchase Invoice", pi.name, update_fields)
        frappe.db.commit()
    except Exception as e:
        frappe.log_error("Mark Purchase Invoice Sync Error", str(e))
