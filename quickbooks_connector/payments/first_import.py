# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Older bulk imports of QuickBooks payments and bill payments (Sync
Payments, Sync Bill Payments), and payment methods."""

from datetime import timedelta

import frappe
from frappe.utils import now_datetime

from quickbooks_connector.core import client as core_client
from quickbooks_connector.core import sync_log as sync_log


@frappe.whitelist()
def sync_bill_payments():
    """Sync bill payments from QuickBooks to ERPNext - ENHANCED"""
    try:
        api = core_client.QuickBooksAPI()
        created = 0
        skipped = 0
        errors = 0
        submitted = 0
        drafts = 0
        
    
        start_position = 1
        max_results = 500 
        
        # Log start of sync
        sync_log.log_action(
            "Bill Payment Sync Started",
            {
                "timestamp": now_datetime(),
                "max_results_per_page": max_results
            }
        )
        
        while True:
            frappe.logger().info(f"Fetching bill payments batch: start_position={start_position}")
            
            response = api.get_bill_payments(start_position, max_results)
            query_response = response.get('QueryResponse', {})
            bill_payments = query_response.get('BillPayment', [])
            
            if not bill_payments:
                frappe.logger().info("No more bill payments found")
                break
            
            frappe.logger().info(f"Processing {len(bill_payments)} bill payments")
            
            # Process batch
            for qb_bill_payment in bill_payments:
                try:
                    result = create_or_update_bill_payment_entry(qb_bill_payment)
                    
                    if result == "created":
                        created += 1
                        
                    elif result == "skipped":
                        skipped += 1
                    elif result == "error":
                        errors += 1
                        
                except Exception as e:
                    errors += 1
                    frappe.log_error(
                        f"Bill Payment Processing Error - ID: {qb_bill_payment.get('Id')}",
                        str(e)
                    )
            
            if len(bill_payments) < max_results:
                break
            
            start_position += max_results
            
            import time
            time.sleep(1)
        
        recent_payments = frappe.get_all(
            "Payment Entry",
            filters={
                "quickbooks_bill_payment_id": ["!=", ""],
                "creation": [">", frappe.utils.add_to_date(now_datetime(), hours=-1)]
            },
            fields=["name", "docstatus"]
        )
        
        submitted = sum(1 for p in recent_payments if p.docstatus == 1)
        drafts = sum(1 for p in recent_payments if p.docstatus == 0)
        
        sync_log.log_action(
            "Bill Payments Synced - COMPLETE",
            {
                "created": created,
                "skipped": skipped,
                "errors": errors,
                "submitted": submitted,
                "drafts": drafts,
                "timestamp": now_datetime(),
                "total_processed": created + skipped + errors
            },
            entity_type="", 
            entity_id=f"BILL_PAYMENTS_SYNC_{now_datetime().strftime('%Y%m%d_%H%M%S')}"
        )
        
        message_parts = []
        if created > 0:
            message_parts.append(f"Created {created} payment entries")
        if submitted > 0:
            message_parts.append(f"{submitted} auto-submitted")
        if drafts > 0:
            message_parts.append(f"{drafts} kept as draft (need manual allocation)")
        if skipped > 0:
            message_parts.append(f"{skipped} skipped (already synced)")
        if errors > 0:
            message_parts.append(f"{errors} errors")
        
        full_message = f"Bill payment sync completed: " + ", ".join(message_parts)
        
        return {
            "success": True,
            "message": full_message,
            "created": created,
            "submitted": submitted,
            "drafts": drafts,
            "skipped": skipped,
            "errors": errors
        }
        
    except Exception as e:
        error_msg = str(e)
        sync_log.log_action(
            "Bill Payment Sync Failed",
            {
                "error": error_msg,
                "timestamp": now_datetime()
            }
        )
        return {
            "success": False,
            "error": error_msg,
            "created": 0,
            "submitted": 0,
            "drafts": 0,
            "skipped": 0,
            "errors": 1
        }


def create_or_update_bill_payment_entry(qb_bill_payment):
    """Pull one QuickBooks BillPayment into ERPNext (create, re-allocate or
    cancel the Payment Entry). Same code as the transaction pull."""
    from quickbooks_connector.pull import run as pull_run

    return pull_run.pull_one("BillPayment", qb_bill_payment)


def get_or_create_mode_of_payment(qb_payment_method, company):
    """
    Get existing Mode of Payment or create if doesn't exist - SAFE VERSION
    """
    try:
        # Default mapping
        erp_mode_name = "Bank"
        
        if qb_payment_method:
            qb_payment_method = str(qb_payment_method).strip()
            
            # Simple mapping
            if "cash" in qb_payment_method.lower():
                erp_mode_name = "Cash"
            elif "check" in qb_payment_method.lower() or "cheque" in qb_payment_method.lower():
                erp_mode_name = "Cheque"  
            elif "credit" in qb_payment_method.lower():
                erp_mode_name = "Credit Card"
            elif "debit" in qb_payment_method.lower():
                erp_mode_name = "Debit Card"
            elif "paypal" in qb_payment_method.lower():
                erp_mode_name = "PayPal"
        
     
        mode_exists = frappe.db.exists("Mode of Payment", erp_mode_name)
        
        if not mode_exists:
          
            alternative_names = {
                "Cheque": ["Check", "Bank"],
                "Check": ["Cheque", "Bank"],
                "Bank": ["Cash", "Cheque"],
                "Cash": ["Bank"]
            }
            
            if erp_mode_name in alternative_names:
                for alt_name in alternative_names[erp_mode_name]:
                    if frappe.db.exists("Mode of Payment", alt_name):
                        return alt_name
            
            
            if frappe.db.exists("Mode of Payment", "Cash"):
                return "Cash"
            
  
            try:
                mode_doc = frappe.get_doc({
                    "doctype": "Mode of Payment",
                    "mode_of_payment": erp_mode_name,
                    "enabled": 1,
                    "type": "Bank" if erp_mode_name in ["Cheque", "Check", "Bank"] else "Cash"
                })
                mode_doc.insert(ignore_permissions=True)
                frappe.db.commit()
            except Exception:
              
                erp_mode_name = "Cash"
        
        return erp_mode_name
        
    except Exception as e:
        frappe.log_error(
            "Mode of Payment Error",
            f"Payment Method: {qb_payment_method}, Error: {str(e)}"
        )
        return "Cash" 


@frappe.whitelist()
def sync_payments():
    """Sync payment entries from QuickBooks to ERPNext"""
    try:
        api = core_client.QuickBooksAPI()
        created = 0
        updated = 0
        skipped = 0
        errors = 0
        qb_payment_ids = set()

        start_position = 1
        max_results = 1000

        while True:
            response = api.get_payments(start_position, max_results)
            query_response = response.get('QueryResponse', {})
            payments = query_response.get('Payment', [])

            if not payments:
                break

            for qb_payment in payments:
                qb_payment_ids.add(str(qb_payment.get("Id", "")))
                result = create_or_update_payment_entry(qb_payment)
                if result == "created":
                    created += 1
                elif result == "updated":
                    updated += 1
                elif result == "skipped":
                    skipped += 1
                elif result == "error":
                    errors += 1

            if len(payments) < max_results:
                break

            start_position += max_results

        # QB mein deleted payments ko ERP mein flag karo
        try:
            erp_payments = frappe.get_all(
                "Payment Entry",
                filters={
                    "quickbooks_payment_id": ["!=", ""],
                    "docstatus": 1
                },
                fields=["name", "quickbooks_payment_id"]
            )
            for pe in erp_payments:
                if str(pe.quickbooks_payment_id) not in qb_payment_ids:
                    frappe.log_error(
                        "QB Payment Deleted",
                        f"Payment {pe.name} (QB ID: {pe.quickbooks_payment_id}) no longer exists in QB. Please review manually."
                    )
        except Exception:
            pass

        sync_log.log_action(
            "Payments Synced",
            {
                "created": created,
                "updated": updated,
                "skipped": skipped,
                "errors": errors,
                "timestamp": now_datetime()
            }
        )

        return {
            "success": True,
            "message": f"Synced {created} new, {updated} updated payments",
            "created": created,
            "updated": updated,
            "skipped": skipped,
            "errors": errors
        }

    except Exception as e:
        error_msg = str(e)
        sync_log.log_action(
            "Payment Sync Failed",
            {
                "error": error_msg,
                "timestamp": now_datetime()
            }
        )
        return {
            "success": False,
            "error": error_msg
        }


def create_or_update_payment_entry(qb_payment):
    """Pull one QuickBooks Payment into ERPNext (create, re-allocate or
    cancel the Payment Entry). Same code as the transaction pull."""
    from quickbooks_connector.pull import run as pull_run

    return pull_run.pull_one("Payment", qb_payment)


def map_payment_method(qb_payment_method):
    """Map QuickBooks payment method to ERPNext mode of payment"""
    payment_method_map = {
        "Cash": "Cash",
        "Check": "Check",
        "Cheque": "Check",
        "Credit Card": "Credit Card",
        "CreditCard": "Credit Card",
        "Bank Transfer": "Bank Transfer",
        "BankTransfer": "Bank Transfer",
        "Debit Card": "Debit Card",
        "DebitCard": "Debit Card",
        "PayPal": "PayPal",
        "ACH": "Bank Transfer",
        "Direct Debit": "Direct Debit"
    }
    
    
    if not qb_payment_method:
        return "Check"
    
    qb_payment_method = str(qb_payment_method).strip()
    

    if qb_payment_method in payment_method_map:
        return payment_method_map[qb_payment_method]
    

    for qb_method, erp_method in payment_method_map.items():
        if qb_payment_method.lower() == qb_method.lower():
            return erp_method
    
    
    qb_lower = qb_payment_method.lower()
    if "check" in qb_lower or "cheque" in qb_lower:
        return "Check"
    elif "cash" in qb_lower:
        return "Cash"
    elif "credit" in qb_lower:
        return "Credit Card"
    elif "debit" in qb_lower:
        return "Debit Card"
    elif "bank" in qb_lower or "transfer" in qb_lower or "ach" in qb_lower:
        return "Bank Transfer"
    elif "paypal" in qb_lower:
        return "PayPal"
    
    return "Check"  


@frappe.whitelist()
def sync_recent_payments(days=7):
    """Sync payments from last N days"""
    try:
        from datetime import datetime, timedelta
        
        end_date = datetime.now().date()
        start_date = end_date - timedelta(days=days)
        
        api = core_client.QuickBooksAPI()
        created = 0
        skipped = 0
        
        start_position = 1
        max_results = 1000
        
        while True:
            response = api.get_payments_by_date_range(
                start_date.strftime('%Y-%m-%d'),
                end_date.strftime('%Y-%m-%d'),
                start_position,
                max_results
            )
            
            query_response = response.get('QueryResponse', {})
            payments = query_response.get('Payment', [])
            
            if not payments:
                break
            
            for qb_payment in payments:
                result = create_or_update_payment_entry(qb_payment)
                if result == "created":
                    created += 1
                elif result == "skipped":
                    skipped += 1
            
            if len(payments) < max_results:
                break
            
            start_position += max_results
        
        return {
            "success": True,
            "message": f"Synced {created} payments from last {days} days",
            "created": created,
            "skipped": skipped
        }
        
    except Exception as e:
        return {
            "success": False,
            "error": str(e)
        }
