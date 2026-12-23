# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Buttons on a Sales Invoice: send a credit note as a CreditMemo, amend the
QuickBooks invoice."""

import frappe
from frappe.utils import cint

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
from quickbooks_connector.core.constants import MINOR_VERSION
from quickbooks_connector.sales import invoice_push as invoice_push


@frappe.whitelist()
@qb_issues.track_push("Sales Invoice")
def manual_create_credit_memo(sales_invoice_name):
    """Manually create Credit Memo in QB for a return Sales Invoice"""
    try:
        

        si = frappe.get_doc("Sales Invoice", sales_invoice_name)

        if not si.is_return:
            return {"success": False, "error": "This is not a return invoice"}
        if cint(getattr(si, "is_pos", 0)):  # a paid return refunds money: a CreditMemo would leave a customer credit
            try:
                qb_sales_receipt_push.check(si)
            except qb_sales_receipt_push.NotSupported as e:
                invoice_push._mark_sales_invoice_sync_error(si, str(e))
                return {"success": False, "error": str(e)}
        from quickbooks_connector.pull import deleted as qb_deleted

        qb_deleted.prepare_resend(si)  # deleted in QuickBooks: sent again

        settings = core_settings.get_settings()

        qb_masters.ensure_sales_masters(si)
        qb_customer_id = frappe.db.get_value("Customer", si.customer, "quickbooks_id")
        if not qb_customer_id:
            return {"success": False, "error": f"Customer '{si.customer}' missing QB ID"}

        tax_code_id = qb_tax.sales_line_tax_code(si, settings)
        classes = qb_classes.state(settings)
        api_obj = core_client.QuickBooksAPI()

        lines = []
        for row in si.items:
            qb_item_id = frappe.db.get_value("Item", row.item_code, "quickbooks_id")
            if not qb_item_id:
                return {"success": False, "error": f"Item '{row.item_code}' missing QB ID"}
            lines.append(qb_classes.add_line_class({
                "DetailType": "SalesItemLineDetail",
                "Amount": abs(float(row.amount)),
                "Description": row.description or row.item_name or row.item_code,
                "SalesItemLineDetail": {
                    "ItemRef": {"value": str(qb_item_id)},
                    "Qty": abs(float(row.qty)),
                    "UnitPrice": float(row.rate),
                    "TaxCodeRef": {"value": tax_code_id}
                }
            }, row, None, classes))

        payload = {
            "CustomerRef": {"value": str(qb_customer_id)},
            "DocNumber": qb_refs.doc_number(si.name, "CreditMemo", "Sales Invoice"),
            "TxnDate": str(si.posting_date),
            "Line": lines,
        }
        qb_tax.apply_sales_tax(payload, si, settings, api=api_obj)
        qb_totals.apply_sales_discount(payload, si, settings, api_obj)
        qb_totals.apply_sales_charges(payload, si, settings, api_obj, classes)
        qb_totals.apply_sales_rounding(payload, si, settings, api_obj, classes)
        qb_currency.apply_to_payload(payload, si)
        qb_classes.apply_header(payload, si, "CreditMemo", None, classes)

        push_state._reuse_earlier_push(api_obj, payload, "Sales Invoice", sales_invoice_name, "CreditMemo")
        credit_memo = api_obj.make_request("creditmemo", method="POST", data=payload, params={"minorversion": MINOR_VERSION}).get("CreditMemo", {})
        credit_memo_id = credit_memo.get("Id")
        if not credit_memo_id:
            return {"success": False, "error": "No ID in response"}
        push_state._remember_push("Sales Invoice", sales_invoice_name, "CreditMemo", credit_memo)

        def post_credit_memo_update(update):
            return api_obj.make_request("creditmemo", method="POST", data=update, params={"minorversion": MINOR_VERSION}).get("CreditMemo")

        credit_memo = invoice_push._complete_us_ast_override(
            payload, credit_memo, si, settings, post_credit_memo_update
        )
        tax_warning = invoice_push._us_sales_tax_warning(credit_memo, si, settings, "CreditMemo")

        frappe.db.set_value("Sales Invoice", sales_invoice_name, "quickbooks_id", credit_memo_id)
        frappe.db.set_value("Sales Invoice", sales_invoice_name, "quickbooks_entity", "CreditMemo")
        push_state._store_sync_token("Sales Invoice", sales_invoice_name, credit_memo, "CreditMemo")
        frappe.db.set_value("Sales Invoice", sales_invoice_name, "quickbooks_sync_status", invoice_push.SYNC_STATUS_WARNING if tax_warning else "Synced")
        frappe.db.set_value("Sales Invoice", sales_invoice_name, "quickbooks_sync_error", tax_warning or "")
        frappe.db.set_value("Sales Invoice", sales_invoice_name, "quickbooks_last_sync", frappe.utils.now_datetime())

        message = f"Credit Memo created in QB. ID: {credit_memo_id}"
        message += _apply_pushed_credit(api_obj, si, credit_memo_id)
        if tax_warning:
            message += f"<br><br>Warning: {tax_warning}"
        return {"success": True, "message": message}

    except Exception as e:
        return {"success": False, "error": str(e)}


def _apply_pushed_credit(api_obj, doc, credit_id):
    """Apply the pushed credit to the original in QuickBooks when ERPNext
    applied it there; a failure is reported, the credit itself is kept."""
    from quickbooks_connector.payments import credits as qb_credits

    try:
        payment_id = qb_credits.apply_pushed_credit(api_obj, doc, credit_id)
    except Exception as e:
        frappe.log_error("QuickBooks credit apply failed", f"{doc.name}: {e}")
        return f"<br><br>Warning: could not apply it to {doc.return_against} in QuickBooks: {e}"
    return f"; applied to {doc.return_against} in QuickBooks" if payment_id else ""


@frappe.whitelist()
@qb_issues.track_push("Sales Invoice")
def manual_amend_invoice(sales_invoice_name):
    """Manually update QB Invoice for amended Sales Invoice"""
    try:
        
        
        si = frappe.get_doc("Sales Invoice", sales_invoice_name)
        
        if not si.amended_from:
            return {"success": False, "error": "This is not an amended invoice"}

        settings = core_settings.get_settings()

        # Original QB ID from amended_from
        original_qb_id = frappe.db.get_value("Sales Invoice", si.amended_from, "quickbooks_id")
        if not original_qb_id:
            return {"success": False, "error": f"Original invoice '{si.amended_from}' has no QB ID"}

        # Fetch SyncToken
        api_obj = core_client.QuickBooksAPI()
        invoice_data = api_obj.make_request(f"invoice/{original_qb_id}", params={"minorversion": MINOR_VERSION}).get("Invoice", {})
        sync_token = invoice_data.get("SyncToken")

        if not sync_token:
            return {"success": False, "error": f"No SyncToken for QB Invoice: {original_qb_id}. Invoice may be voided."}

        # as the first push: missing customer / items are created in QuickBooks first
        push_state._ensure_masters(qb_masters.ensure_sales_masters, si, invoice_push._mark_sales_invoice_sync_error)
        qb_customer_id = frappe.db.get_value("Customer", si.customer, "quickbooks_id")
        if not qb_customer_id:
            return {"success": False, "error": f"Customer '{si.customer}' missing QB ID"}

        tax_code_id = qb_tax.sales_line_tax_code(si, settings)
        classes = qb_classes.state(settings)

        lines = []
        for row in si.items:
            qb_item_id = frappe.db.get_value("Item", row.item_code, "quickbooks_id")
            if not qb_item_id:  # never drop a line: the QuickBooks invoice would be short
                msg = (f"Item '{row.item_code}' missing QuickBooks ID, so the amendment was not sent. Push the item "
                    "(or turn on Create missing masters in QuickBooks), then click Update in QuickBooks.")
                invoice_push._mark_sales_invoice_sync_error(si, msg)
                return {"success": False, "error": msg}
            lines.append(qb_classes.add_line_class({
                "DetailType": "SalesItemLineDetail",
                "Amount": float(row.amount),
                "Description": row.description or row.item_name or row.item_code,
                "SalesItemLineDetail": {
                    "ItemRef": {"value": str(qb_item_id)},
                    "Qty": float(row.qty),
                    "UnitPrice": float(row.rate),
                    "TaxCodeRef": {"value": tax_code_id}
                }
            }, row, api_obj, classes))

        payload = {
            "Id": str(original_qb_id),
            "SyncToken": str(sync_token),
            "CustomerRef": {"value": str(qb_customer_id)},
            "TxnDate": str(si.posting_date),
            "DueDate": str(si.due_date),
            "Line": lines
        }

        # AST: reuse the TaxCode QuickBooks already put on this invoice
        qb_tax.apply_sales_tax(
            payload, si, settings, qb_tax_code=qb_tax.returned_tax_code(invoice_data), api=api_obj
        )
        qb_totals.apply_sales_discount(payload, si, settings, api_obj)
        qb_totals.apply_sales_charges(payload, si, settings, api_obj, classes)
        qb_totals.apply_sales_rounding(payload, si, settings, api_obj, classes)
        qb_currency.apply_to_payload(payload, si)
        qb_classes.apply_header(payload, si, "Invoice", api_obj, classes)

        saved = api_obj.make_request("invoice", method="POST", data=payload, params={"minorversion": MINOR_VERSION})

        def post_invoice_update(update):
            return api_obj.make_request("invoice", method="POST", data=update, params={"minorversion": MINOR_VERSION}).get("Invoice")

        updated_invoice = invoice_push._complete_us_ast_override(
            payload, saved.get("Invoice", {}), si, settings, post_invoice_update
        )
        tax_warning = invoice_push._us_sales_tax_warning(updated_invoice, si, settings, "Invoice")

        frappe.db.set_value("Sales Invoice", sales_invoice_name, "quickbooks_id", original_qb_id)
        frappe.db.set_value("Sales Invoice", sales_invoice_name, "quickbooks_entity", "Invoice")
        push_state._store_sync_token("Sales Invoice", sales_invoice_name, updated_invoice, "Invoice")
        frappe.db.set_value("Sales Invoice", sales_invoice_name, "quickbooks_sync_status", invoice_push.SYNC_STATUS_WARNING if tax_warning else "Synced")
        frappe.db.set_value("Sales Invoice", sales_invoice_name, "quickbooks_sync_error", tax_warning or "")
        frappe.db.set_value("Sales Invoice", sales_invoice_name, "quickbooks_last_sync", frappe.utils.now_datetime())

        message = f"QB Invoice {original_qb_id} updated successfully"
        if tax_warning:
            message += f"<br><br>Warning: {tax_warning}"
        return {"success": True, "message": message}

    except Exception as e:
        return {"success": False, "error": str(e)}
