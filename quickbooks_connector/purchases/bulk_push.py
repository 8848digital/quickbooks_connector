# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Bulk push of Purchase Invoices."""

import json

import frappe
from frappe.utils import now_datetime

from quickbooks_connector.masters import ensure as qb_masters
from quickbooks_connector.core import settings as core_settings
from quickbooks_connector.core import sync_log as sync_log
from quickbooks_connector.purchases import bill_push as bill_push


@frappe.whitelist()
def bulk_push_purchase_invoices(invoice_names=None, force_sync=False):
    """
    Bulk push purchase invoices to QuickBooks
    """
    try:
        settings = core_settings.get_settings()
        if not settings.is_connected:
            return {
                "success": False,
                "error": "Not connected to QuickBooks"
            }


        if isinstance(invoice_names, str):
            try:
                invoice_names = json.loads(invoice_names)
            except Exception:
                if ',' in invoice_names:
                    invoice_names = [name.strip() for name in invoice_names.split(',') if name.strip()]
                else:
                    invoice_names = [invoice_names] if invoice_names else []
        
        if not isinstance(invoice_names, list):
            invoice_names = []
        
        
        if not invoice_names:
            invoice_names = get_unsynced_purchase_invoices()
        
        if not invoice_names:
            return {
                "success": True,
                "message": "No unsynced invoices found",
                "synced": 0,
                "skipped": 0,
                "failed": 0
            }

        
        batch_size = 10
        batches = [invoice_names[i:i + batch_size] for i in range(0, len(invoice_names), batch_size)]
        
        total_success = 0
        total_skipped = 0
        total_failed = 0
        success_list = []
        failed_list = []
        skipped_list = []

        for batch_index, batch in enumerate(batches):
            frappe.publish_progress(
                batch_index * 100 / len(batches),
                title="Pushing purchase invoices to QuickBooks",
                description=f"Processing batch {batch_index + 1} of {len(batches)}"
            )
            
            for invoice_name in batch:
                try:
                    result = process_single_purchase_invoice_push(invoice_name, force_sync)
                    
                    if result["status"] == "success":
                        total_success += 1
                        success_list.append({
                            "name": invoice_name,
                            "qb_id": result.get("qb_bill_id")
                        })
                    elif result["status"] == "skipped":
                        total_skipped += 1
                        skipped_list.append({
                            "name": invoice_name,
                            "reason": result.get("reason")
                        })
                    else:
                        total_failed += 1
                        failed_list.append({
                            "name": invoice_name,
                            "error": result.get("error")
                        })
                        
                except Exception as e:
                    total_failed += 1
                    failed_list.append({
                        "name": invoice_name,
                        "error": str(e)
                    })
                    frappe.log_error(
                        title="Bulk Push Purchase Invoice Error",
                        message=f"Purchase Invoice {invoice_name}: {str(e)}"
                    )
            
    
            if batch_index < len(batches) - 1:
                import time
                time.sleep(1)

    
        sync_log.log_action(
            "Bulk Purchase Invoice Push Completed",
            {
                "total_processed": len(invoice_names),
                "success": total_success,
                "skipped": total_skipped,
                "failed": total_failed,
                "timestamp": now_datetime()
            },
            entity_type="Bill",
            entity_id=f"PURCHASE_BATCH_{len(invoice_names)}"
        )

        return {
            "success": True,
            "message": f"Processed {len(invoice_names)} purchase invoices",
            "total": len(invoice_names),
            "synced": total_success,
            "skipped": total_skipped,
            "failed": total_failed,
            "success_list": success_list[:20],
            "failed_list": failed_list[:20],
            "skipped_list": skipped_list[:20]
        }

    except Exception as e:
        error_msg = str(e)
        sync_log.log_action(
            "Bulk Purchase Invoice Push Failed",
            {
                "error": error_msg,
                "timestamp": now_datetime()
            }
        )
        return {
            "success": False,
            "error": error_msg,
            "synced": 0,
            "skipped": 0,
            "failed": 0
        }


def get_unsynced_purchase_invoices(limit=1000):
    """
    Get all unsynced purchase invoices ready for QuickBooks
    """
    try:
        invoices = frappe.get_all(
            "Purchase Invoice",
            filters={
                "docstatus": 1,
                "quickbooks_id": ["in", ["", None]]
            },
            fields=["name"],
            limit=limit,
            order_by="posting_date desc"
        )
        return [invoice.name for invoice in invoices]
    except Exception as e:
        frappe.log_error("Get Unsynced Purchase Invoices Error", str(e))
        return []


def process_single_purchase_invoice_push(invoice_name, force_sync=False):
    """
    Process single purchase invoice push with validation
    """
    try:
    
        pi = frappe.get_doc("Purchase Invoice", invoice_name)
        
        
        if pi.docstatus != 1:
            return {
                "status": "skipped",
                "reason": "Invoice not submitted"
            }
        
    
        if pi.quickbooks_id and not force_sync:
            return {
                "status": "skipped", 
                "reason": "Already synced",
                "qb_id": pi.quickbooks_id
            }
        
    
        if not pi.supplier:
            return {
                "status": "failed",
                "error": "Supplier not specified"
            }
        
    
        qb_masters.ensure_purchase_masters(pi)
        qb_vendor_id = frappe.db.get_value("Supplier", pi.supplier, "quickbooks_id")
        if not qb_vendor_id:
            return {
                "status": "failed",
                "error": f"Supplier '{pi.supplier}' not synced to QuickBooks"
            }
        

        for item in pi.items:
            qb_item_id = frappe.db.get_value("Item", item.item_code, "quickbooks_id")
            if not qb_item_id:
                return {
                    "status": "failed",
                    "error": f"Item '{item.item_code}' not synced to QuickBooks"
                }
        
        
        result = bill_push.create_qb_bill_from_purchase_invoice(pi)
        
        if result.get("qb_bill_id"):
            return {
                "status": "success",
                "qb_bill_id": result.get("qb_bill_id")
            }
        else:
            return {
                "status": "failed",
                "error": result.get("error", "Unknown error")
            }
            
    except Exception as e:
        return {
            "status": "failed",
            "error": str(e)
        }
