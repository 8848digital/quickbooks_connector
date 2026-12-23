# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Sync All and the per-type master imports (customers, suppliers, items,
accounts), and the two-way master sync."""

import frappe
from frappe import _
from frappe.utils import cint
from frappe.utils import now_datetime

from quickbooks_connector.masters import ensure as qb_masters
from quickbooks_connector.core import client as core_client
from quickbooks_connector.core import push_state as push_state
from quickbooks_connector.core import settings as core_settings
from quickbooks_connector.core import sync_log as sync_log
from quickbooks_connector.masters import account_pull as account_pull
from quickbooks_connector.masters import item_pull as item_pull
from quickbooks_connector.masters import party_pull as party_pull
from quickbooks_connector.payments import first_import as payment_import


@frappe.whitelist()
def sync_all():
    """Sync all data based on settings"""
    try:
        settings = core_settings.get_settings()
        if not settings.is_connected:
            return {
                "success": False,
                "error": "Not connected to QuickBooks"
            }

        results = {
            "accounts": {"success": False},
            "customers": {"success": False},
            "items": {"success": False},
            "suppliers": {"success": False},
            "payments": {"success": False},
            "bill_payments": {"success": False}
        }

    
        if getattr(settings, 'sync_accounts', True):
            results["accounts"] = sync_accounts()

        
        if getattr(settings, 'sync_customers', False):
            results["customers"] = sync_customers()

        if getattr(settings, 'sync_items', False):
            results["items"] = sync_items()

    
        if getattr(settings, 'sync_suppliers', False):
            results["suppliers"] = sync_suppliers()

        # After the pulls, so same-named records are linked before creating.
        if cint(settings.get("push_masters_in_sync_all")):
            pushed = qb_masters.push_missing(push_state.MASTER_DOCTYPES)
            results["masters_push"] = {
                "success": not any(r["failed"] for r in pushed.values()),
                **pushed,
            }

        if getattr(settings, 'sync_payments', True):
            results["payments"] = payment_import.sync_payments()

        
        if getattr(settings, 'sync_bill_payments', True):
            results["bill_payments"] = payment_import.sync_bill_payments()


        settings.last_sync = now_datetime()
        settings.save()
        frappe.db.commit()

      
        all_success = all(
            result.get("success", False) for result in results.values()
            if isinstance(result, dict)
        )

        sync_log.log_action(
            "Full Sync Completed",
            {
                "results": results,
                "timestamp": now_datetime()
            }
        )

        return {
            "success": all_success,
            "results": results,
            "message": "Sync completed"
        }

    except Exception as e:
        error_msg = str(e)
        sync_log.log_action(
            "Full Sync Failed",
            {
                "error": error_msg,
                "timestamp": now_datetime()
            }
        )
        return {
            "success": False,
            "error": error_msg
        }


def sync_with_pagination(api_method, process_func, entity_name):
    """Generic sync function with pagination"""
    try:
        start_position = 1
        max_results = 1000
        total_created = 0
        total_updated = 0
        total_processed = 0

        while True:
         
            response = api_method(start_position, max_results)
            query_response = response.get('QueryResponse', {})
            entities = query_response.get(entity_name, [])

            if not entities:
                break

 
            created, updated = process_func(entities)
            total_created += created
            total_updated += updated
            total_processed += len(entities)

            if len(entities) < max_results:
                break

            start_position += max_results

        return total_created, total_updated, total_processed

    except Exception as e:
        frappe.log_error(
            title=f"Pagination Sync Error - {entity_name}",
            message=str(e)
        )
        raise


@frappe.whitelist()
def sync_customers():
    """Sync customers from QuickBooks"""
    try:
        api = core_client.QuickBooksAPI()

        def process_customers_batch(customers_batch):
            created = 0
            updated = 0
            for qb_customer in customers_batch:
                result = party_pull.create_or_update_customer(qb_customer)
                if result == "created":
                    created += 1
                elif result == "updated":
                    updated += 1
            return created, updated

        total_created, total_updated, total_processed = sync_with_pagination(
            api.get_customers,
            process_customers_batch,
            "Customer"
        )

        sync_log.log_action(
            "Customers Synced",
            {
                "created": total_created,
                "updated": total_updated,
                "processed": total_processed,
                "timestamp": now_datetime()
            }
        )

        return {
            "success": True,
            "message": f"Synced {total_created} new, {total_updated} updated customers",
            "created": total_created,
            "updated": total_updated,
            "processed": total_processed
        }

    except Exception as e:
        error_msg = str(e)
        sync_log.log_action(
            "Customer Sync Failed",
            {
                "error": error_msg,
                "timestamp": now_datetime()
            }
        )
        return {
            "success": False,
            "error": error_msg
        }


@frappe.whitelist()
def sync_items():
    """Sync items from QuickBooks"""
    try:
        api = core_client.QuickBooksAPI()

        def process_items_batch(items_batch):
            created = 0
            updated = 0
            for qb_item in items_batch:
                result = item_pull.create_or_update_item(qb_item)
                if result == "created":
                    created += 1
                elif result == "updated":
                    updated += 1
            return created, updated

        total_created, total_updated, total_processed = sync_with_pagination(
            api.get_items,
            process_items_batch,
            "Item"
        )

        sync_log.log_action(
            "Items Synced",
            {
                "created": total_created,
                "updated": total_updated,
                "processed": total_processed,
                "timestamp": now_datetime()
            }
        )

        return {
            "success": True,
            "message": f"Synced {total_created} new, {total_updated} updated items",
            "created": total_created,
            "updated": total_updated,
            "processed": total_processed
        }

    except Exception as e:
        error_msg = str(e)
        sync_log.log_action(
            "Item Sync Failed",
            {
                "error": error_msg,
                "timestamp": now_datetime()
            }
        )
        return {
            "success": False,
            "error": error_msg
        }


@frappe.whitelist()
def sync_suppliers():
    try:
        api = core_client.QuickBooksAPI()

        def process_batch(vendors):
            created = updated = 0
            for v in vendors:
                res = party_pull.create_or_update_supplier(v)
                if res == "created":
                    created += 1
                elif res == "updated":
                    updated += 1
            return created, updated

        total_created, total_updated, total_processed = sync_with_pagination(
            api.get_vendors,
            process_batch,
            "Vendor"
        )

        sync_log.log_action(
            "Suppliers Synced",
            {
                "created": total_created,
                "updated": total_updated,
                "processed": total_processed
            }
        )

        return {
            "success": True,
            "message": f"Suppliers synced: {total_created} created, {total_updated} updated"
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


MASTER_SYNC_ROLES = ("System Manager", "Accounts Manager")


@frappe.whitelist()
def get_master_sync_counts():
    """ERPNext Customers / Suppliers / Items that have no QuickBooks Id yet."""
    frappe.only_for(MASTER_SYNC_ROLES)
    return {doctype: len(qb_masters.unlinked_names(doctype)) for doctype in push_state.MASTER_DOCTYPES}


@frappe.whitelist()
def two_way_master_sync(pull=1, push=1):
    """Queue a two-way master sync: pull QuickBooks customers, vendors and
    items into ERPNext, then push ERPNext ones missing in QuickBooks.
    Runs as a background job: a full pull timed out as a web request."""
    frappe.only_for(MASTER_SYNC_ROLES)
    if not core_settings.get_settings().is_connected:
        frappe.throw(_("Not connected to QuickBooks"))
    frappe.enqueue(
        "quickbooks_connector.masters.first_import.run_two_way_master_sync",
        queue="long",
        timeout=3600,
        job_id="quickbooks_two_way_master_sync",
        deduplicate=True,
        pull=cint(pull),
        push=cint(push),
        user=frappe.session.user,
    )
    return {"queued": True}


def run_two_way_master_sync(pull=1, push=1, user=None):
    result = {}
    if pull:
        result["pull"] = {
            "customers": sync_customers(),
            "suppliers": sync_suppliers(),
            "items": sync_items(),
        }
    if push:
        result["push"] = qb_masters.push_missing(push_state.MASTER_DOCTYPES)

    failed = any(not r.get("success") for r in result.get("pull", {}).values()) or any(
        r["failed"] for r in result.get("push", {}).values()
    )
    sync_log.log_action(
        "Two-way Master Sync Completed",
        result,
        status="Failed" if failed else "Success",
        entity_type="Master Data",
    )
    if user:
        frappe.publish_realtime("quickbooks_master_sync_done", result, user=user)
    return result


@frappe.whitelist()
def sync_accounts():
    """Sync accounts from QuickBooks"""
    try:
        api = core_client.QuickBooksAPI()

        def process_accounts_batch(accounts_batch):
            created = 0
            updated = 0
            for qb_account in accounts_batch:
                result = account_pull.create_or_update_account(qb_account)
                if result == "created":
                    created += 1
                elif result == "updated":
                    updated += 1
            return created, updated

        total_created, total_updated, total_processed = sync_with_pagination(
            api.get_accounts,
            process_accounts_batch,
            "Account"
        )

        sync_log.log_action(
            "Accounts Synced",
            {
                "created": total_created,
                "updated": total_updated,
                "processed": total_processed,
                "timestamp": now_datetime()
            }
        )

        return {
            "success": True,
            "message": f"Synced {total_created} new, {total_updated} updated accounts",
            "created": total_created,
            "updated": total_updated,
            "processed": total_processed
        }

    except Exception as e:
        error_msg = str(e)
        sync_log.log_action(
            "Account Sync Failed",
            {
                "error": error_msg,
                "timestamp": now_datetime()
            }
        )
        return {
            "success": False,
            "error": error_msg
        }
