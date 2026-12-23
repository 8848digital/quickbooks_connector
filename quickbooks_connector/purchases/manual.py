# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Buttons on a Purchase Invoice: send a debit note as a VendorCredit, void
or amend the QuickBooks bill."""

import frappe
from frappe.utils import cint

from quickbooks_connector.core import currency as qb_currency
from quickbooks_connector.core import issues as qb_issues
from quickbooks_connector.core import refs as qb_refs
from quickbooks_connector.masters import classes as qb_classes
from quickbooks_connector.masters import ensure as qb_masters
from quickbooks_connector.tax import payloads as qb_tax
from quickbooks_connector.tax import totals as qb_totals
from quickbooks_connector.purchases import expense_push as qb_purchase_push
from quickbooks_connector.core import client as core_client
from quickbooks_connector.core import push_state as push_state
from quickbooks_connector.core import settings as core_settings
from quickbooks_connector.purchases import bill_lines as bill_lines
from quickbooks_connector.purchases import bill_push as bill_push
from quickbooks_connector.core.constants import MINOR_VERSION
from quickbooks_connector.sales import manual as sales_manual


@frappe.whitelist()
@qb_issues.track_push("Purchase Invoice")
def manual_create_vendor_credit(purchase_invoice_name):
    """Manually create Vendor Credit in QB for a return Purchase Invoice"""
    try:
     
        
        pi = frappe.get_doc("Purchase Invoice", purchase_invoice_name)
        
        if not pi.is_return:
            return {"success": False, "error": "This is not a return invoice"}
        if cint(getattr(pi, "is_paid", 0)):  # money back into the account: a VendorCredit would leave a credit open
            try:
                qb_purchase_push.check(pi)
            except qb_purchase_push.NotSupported as e:
                bill_push._mark_purchase_invoice_sync_error(pi, str(e))
                return {"success": False, "error": str(e)}
        from quickbooks_connector.pull import deleted as qb_deleted

        qb_deleted.prepare_resend(pi)  # deleted in QuickBooks: sent again

        settings = core_settings.get_settings()

        qb_masters.ensure_purchase_masters(pi)
        qb_vendor_id = frappe.db.get_value("Supplier", pi.supplier, "quickbooks_id")
        if not qb_vendor_id:
            return {"success": False, "error": f"Supplier '{pi.supplier}' missing QB ID"}

        qb_account_id = bill_lines.get_qb_expense_account_id(settings)
        if not qb_account_id:
            return {"success": False, "error": "No expense account mapped to QuickBooks. Please sync accounts first via Quickbooks Setting → Sync Accounts."}

        # NOTE: looks like a bug - UK vendor credits always send TaxCodeRef "12"
        # and GlobalTaxCalculation "NotApplicable", ignoring the invoice's VAT
        # rate (create_qb_bill_from_purchase_invoice maps the rate). Kept as-is
        # so UK payloads do not change.
        tax_code_id = qb_tax.expense_line_tax_code(pi, settings, uk_fixed="12")

        classes = qb_classes.state(settings)
        lines = []
        for row in pi.items:
            amount = abs(qb_totals.purchase_amount(row, pi, settings))
            if amount <= 0:
                continue
            lines.append(qb_classes.add_line_class(bill_lines._purchase_row_line(row, str(qb_account_id), tax_code_id, amount,
                str(row.item_code), None, settings), row, None, classes))

        if not lines:
            return {"success": False, "error": "No valid lines found"}

        payload = {
            "VendorRef": {"value": str(qb_vendor_id)},
            "TxnDate": str(pi.posting_date),
            "DocNumber": qb_refs.doc_number(pi.name, "VendorCredit", "Purchase Invoice"),  # QuickBooks number = ERPNext debit note
            "Line": lines,
        }
        api_obj = core_client.QuickBooksAPI()
        qb_tax.apply_purchase_tax(
            payload, pi, settings, str(qb_account_id), uk_fixed_global="NotApplicable", api=api_obj, classes=classes
        )
        qb_totals.apply_purchase_charges(payload, pi, settings, api_obj, classes)
        qb_totals.apply_purchase_rounding(payload, pi, settings, api_obj, classes)
        qb_totals.apply_purchase_write_off(payload, pi, settings, api_obj, classes)
        qb_currency.apply_to_payload(payload, pi)
        qb_classes.apply_header(payload, pi, "VendorCredit", None, classes)

        push_state._reuse_earlier_push(api_obj, payload, "Purchase Invoice", purchase_invoice_name, "VendorCredit")
        data = api_obj.make_request("vendorcredit", method="POST", data=payload, params={"minorversion": MINOR_VERSION})
        vendor_credit_id = data.get("VendorCredit", {}).get("Id")

        if not vendor_credit_id:
            return {"success": False, "error": f"No ID in response: {data}"}
        push_state._remember_push("Purchase Invoice", purchase_invoice_name, "VendorCredit", data["VendorCredit"])

        frappe.db.set_value("Purchase Invoice", purchase_invoice_name, "quickbooks_id", vendor_credit_id)
        frappe.db.set_value("Purchase Invoice", purchase_invoice_name, "quickbooks_entity", "VendorCredit")
        push_state._store_sync_token("Purchase Invoice", purchase_invoice_name, data.get("VendorCredit"), "VendorCredit")
        frappe.db.set_value("Purchase Invoice", purchase_invoice_name, "quickbooks_sync_status", "Synced")
        frappe.db.set_value("Purchase Invoice", purchase_invoice_name, "quickbooks_sync_error", "")
        frappe.db.set_value("Purchase Invoice", purchase_invoice_name, "quickbooks_last_sync", frappe.utils.now_datetime())

        message = f"Vendor Credit created. ID: {vendor_credit_id}" + sales_manual._apply_pushed_credit(core_client.QuickBooksAPI(), pi, vendor_credit_id)
        return {"success": True, "message": message, "id": vendor_credit_id}

    except Exception as e:
        return {"success": False, "error": str(e)}


@frappe.whitelist()
def manual_void_bill(purchase_invoice_name):
    """Manually remove a Bill (or VendorCredit) in QB. QuickBooks can't void
    bills, so this deletes it (see QB_CANCEL_OPERATION)."""
    try:
        pi = frappe.get_doc("Purchase Invoice", purchase_invoice_name)
        from quickbooks_connector.purchases.invoice_hooks import on_purchase_invoice_cancel
        on_purchase_invoice_cancel(pi)
        error = frappe.db.get_value("Purchase Invoice", purchase_invoice_name, "quickbooks_sync_error")
        if error:
            return {"success": False, "error": error}
        return {"success": True, "message": "Bill removed from QuickBooks"}
    except Exception as e:
        return {"success": False, "error": str(e)}


@frappe.whitelist()
@qb_issues.track_push("Purchase Invoice")
def manual_amend_bill(purchase_invoice_name):
    """Manually update QB Bill for amended Purchase Invoice"""
    try:


        pi = frappe.get_doc("Purchase Invoice", purchase_invoice_name)

        if not pi.amended_from:
            return {"success": False, "error": "This is not an amended invoice"}

        settings = core_settings.get_settings()

        original_qb_id = frappe.db.get_value("Purchase Invoice", pi.amended_from, "quickbooks_id")
        original_entity = frappe.db.get_value("Purchase Invoice", pi.amended_from, "quickbooks_entity")
        if not original_qb_id:
            return {"success": False, "error": f"Original invoice '{pi.amended_from}' has no QB ID"}

        # Fetch SyncToken ({} when the Bill was deleted)
        api_obj = core_client.QuickBooksAPI()
        if "Purchase" in (original_entity, qb_purchase_push.entity_of(pi)):  # paid: an expense, not a Bill
            return qb_purchase_push.amend(pi, original_qb_id, original_entity or "Bill", api_obj,
                bill_push.create_qb_bill_from_purchase_invoice)
        found = api_obj.make_request(f"bill/{original_qb_id}", params={"minorversion": MINOR_VERSION}, missing_ok=True)
        bill_data = found.get("Bill", {})
        sync_token = bill_data.get("SyncToken")

        if not found:
            # Cancelling a Purchase Invoice deletes its Bill (QuickBooks can't
            # void bills), so the amendment is pushed as a new Bill.
            result = bill_push.create_qb_bill_from_purchase_invoice(pi)
            return {
                "success": True,
                "message": f"QB Bill {original_qb_id} was deleted on cancel; created QB Bill {result.get('qb_bill_id')}",
                "qb_bill_id": result.get("qb_bill_id"),
            }

        if not sync_token:
            return {"success": False, "error": f"No SyncToken for QB Bill: {original_qb_id}"}

        push_state._ensure_masters(qb_masters.ensure_purchase_masters, pi, bill_push._mark_purchase_invoice_sync_error)
        qb_vendor_id = frappe.db.get_value("Supplier", pi.supplier, "quickbooks_id")
        if not qb_vendor_id:
            return {"success": False, "error": f"Supplier '{pi.supplier}' missing QB ID"}

        qb_account_id = bill_lines.get_qb_expense_account_id(settings)
        if not qb_account_id:
            return {"success": False, "error": "No expense account mapped to QuickBooks. Please sync accounts first via Quickbooks Setting → Sync Accounts."}

        # NOTE: looks like a bug - UK amended bills always send TaxCodeRef "12"
        # and GlobalTaxCalculation "NotApplicable", ignoring the invoice's VAT
        # rate (create_qb_bill_from_purchase_invoice maps the rate). Kept as-is
        # so UK payloads do not change.
        tax_code_id = qb_tax.expense_line_tax_code(pi, settings, uk_fixed="12")

        classes = qb_classes.state(settings)
        lines = []
        for row in pi.items:  # every row, as the first push (a negative or zero row too)
            lines.append(qb_classes.add_line_class(bill_lines._purchase_row_line(row, str(qb_account_id), tax_code_id,
                qb_totals.purchase_amount(row, pi, settings), str(row.item_code), api_obj, settings),
                row, api_obj, classes))

        if not lines:
            return {"success": False, "error": "Purchase Invoice has no items. Cannot sync."}

        payload = {
            "Id": str(original_qb_id),
            "SyncToken": str(sync_token),
            "VendorRef": {"value": str(qb_vendor_id)},
            "TxnDate": str(pi.posting_date),
            "Line": lines,
        }
        qb_tax.apply_purchase_tax(
            payload, pi, settings, str(qb_account_id), uk_fixed_global="NotApplicable", api=api_obj, classes=classes
        )
        qb_totals.apply_purchase_charges(payload, pi, settings, api_obj, classes)
        qb_totals.apply_purchase_rounding(payload, pi, settings, api_obj, classes)
        qb_totals.apply_purchase_write_off(payload, pi, settings, api_obj, classes)
        qb_currency.apply_to_payload(payload, pi)
        qb_classes.apply_header(payload, pi, "Bill", api_obj, classes)

        if getattr(pi, "due_date", None):
            payload["DueDate"] = str(pi.due_date)

        saved = api_obj.make_request("bill", method="POST", data=payload, params={"minorversion": MINOR_VERSION})

        frappe.db.set_value("Purchase Invoice", purchase_invoice_name, "quickbooks_id", original_qb_id)
        frappe.db.set_value("Purchase Invoice", purchase_invoice_name, "quickbooks_entity", "Bill")
        push_state._store_sync_token("Purchase Invoice", purchase_invoice_name, saved.get("Bill"), "Bill")
        frappe.db.set_value("Purchase Invoice", purchase_invoice_name, "quickbooks_sync_status", "Synced")
        frappe.db.set_value("Purchase Invoice", purchase_invoice_name, "quickbooks_sync_error", "")
        frappe.db.set_value("Purchase Invoice", purchase_invoice_name, "quickbooks_last_sync", frappe.utils.now_datetime())

        return {"success": True, "message": f"QB Bill {original_qb_id} updated successfully"}

    except Exception as e:
        return {"success": False, "error": str(e)}
