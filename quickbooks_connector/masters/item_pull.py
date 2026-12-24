# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""QuickBooks Item -> ERPNext Item (new or linked by name)."""

import frappe

from quickbooks_connector.core import entity_map as qb_entity_map
from quickbooks_connector.masters import ensure as qb_masters
from quickbooks_connector.core import client as core_client
from quickbooks_connector.core import settings as core_settings


DEFAULT_ITEM_GROUP = "All Item Groups"


DEFAULT_STOCK_UOM = "Nos"


def _pulled_item_income_account(qb_item, settings):
    """
    Income account of a new item pulled from QuickBooks: the ERPNext account
    of its IncomeAccountRef (#91), else the setting's income account for
    pulled invoices. A charge item gets the setting's account.

    Parameters:
        qb_item (dict, required): The QuickBooks Item.
        settings (Document, required): Quickbooks Setting.

    Returns:
        str: The account, or None.
    """
    from types import SimpleNamespace

    from quickbooks_connector.masters import item_accounts as qb_item_accounts

    ref = (qb_item.get("IncomeAccountRef") or {}).get("value")
    account = None
    if ref and settings.company and not qb_item_accounts.is_charge_item(qb_item.get("Name")):
        try:
            account = qb_item_accounts.erpnext_account_for(
                SimpleNamespace(company=settings.company, api=core_client.QuickBooksAPI()), ref)
        except Exception:
            frappe.clear_messages()
            account = None
    return account or getattr(settings, "default_income_account", None)


def create_or_update_item(qb_item):
    """Create or update item in ERPNext"""
    try:
        item_id = qb_item.get('Id')
        item_name = qb_item.get('Name')
        if not item_id or not item_name:
            return "skipped"
        # Categories only group products in QuickBooks; they can't be sold
        # or bought and must not become ERPNext Items.
        if qb_item.get('Type') == "Category":
            return "skipped"
        
        settings = core_settings.get_settings()

      
        existing = frappe.db.get_value(
            "Item",
            {"quickbooks_id": item_id},
            ["name", "item_name"]
        )
        if existing:
            from quickbooks_connector.masters import sync_pull as qb_master_pull

            return qb_master_pull.update_existing("Item", qb_item, existing[0])
        if not existing:
            # Same item_code in ERPNext not linked yet: link, don't duplicate.
            linked = qb_masters.find_unlinked("Item", item_name[:140])
            if linked:
                existing = (linked, None)

        item_data = {
            "item_code": item_name[:140], 
            "item_name": item_name,
            "description": qb_item.get('Description', '')[:255],
            "item_group": DEFAULT_ITEM_GROUP,
            "stock_uom": DEFAULT_STOCK_UOM,
            "is_stock_item": 0,
            "quickbooks_id": item_id,
            "disabled": qb_item.get('Active') == False,
            "custom_company": settings.company
        }

        item_type = qb_item.get('Type', '').lower()
        if item_type == 'inventory':
            item_data["is_stock_item"] = 1
        elif item_type == 'service':
            item_data["is_stock_item"] = 0

        unit_price = qb_item.get('UnitPrice')
        if unit_price is not None:
            item_data["standard_rate"] = float(unit_price)

        income = _pulled_item_income_account(qb_item, settings)
        if income:
            item_data["item_defaults"] = [{"company": settings.company, "income_account": income}]

        if existing:
            # Only the link and Active flag. Group, UOM, stock flag, name and
            # description belong to ERPNext: items pushed from ERPNext go to
            # QuickBooks as NonInventory, and resetting is_stock_item / UOM
            # fails on items that already have transactions.
            item = frappe.get_doc("Item", existing[0])
            item.update({"quickbooks_id": item_id, "disabled": item_data["disabled"]})
            item.save(ignore_permissions=True)
            qb_entity_map.record("Item", item.name, "Item", qb_item, "Pull")
            return "updated"
        else:
            item = frappe.get_doc({
                "doctype": "Item",
                **item_data
            })
            item.insert(ignore_permissions=True)
            qb_entity_map.record("Item", item.name, "Item", qb_item, "Pull")
            return "created"

    except Exception as e:
        frappe.log_error(
            title="Item Processing Error",
            message=f"Item ID: {qb_item.get('Id')}, Error: {str(e)}"
        )
        return "error"
