# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Bill / VendorCredit lines of Purchase Invoice rows: the QuickBooks item
or expense account of each row."""

import frappe
from frappe.utils import flt
from frappe.utils import strip_html

from quickbooks_connector.tax import payloads as qb_tax
from quickbooks_connector.core import client as core_client
from quickbooks_connector.core.constants import MINOR_VERSION


def _purchase_item_id(row):
    """QuickBooks id of the row's item when QuickBooks can put it on a bill
    (the item has an expense account), else None: QuickBooks rejects item
    lines for sales-only items ("There is no account ..."), so those rows
    go as account lines. Looked up once per item per request."""
    item_id = _qbo_item_id(row)
    return str(item_id) if item_id and _qbo_item_expense_account(item_id) else None


def _qbo_item_id(row):
    """QuickBooks id of the row's item, or None (no item, the generic expense
    item, or not in QuickBooks)."""
    if not row.item_code or row.item_code == qb_tax.GENERIC_EXPENSE_ITEM:
        return None
    return frappe.db.get_value("Item", row.item_code, "quickbooks_id") or None


def _qbo_item_expense_account(item_id):
    """
    Id of the QuickBooks account an item line of this item is booked to (the
    item's ExpenseAccountRef), or None when the item can't be purchased.
    Looked up once per item per request.

    Parameters:
        item_id (str, required): QuickBooks Item Id.

    Returns:
        str: The QuickBooks account Id, or None.
    """
    cache = getattr(frappe.local, "qb_purchasable_items", None)
    if cache is None:
        cache = frappe.local.qb_purchasable_items = {}
    if item_id not in cache:
        try:
            qbo_item = core_client.QuickBooksAPI().make_request(f"item/{item_id}", params={"minorversion": MINOR_VERSION}).get("Item") or {}
        except Exception:
            qbo_item = {}
        cache[item_id] = str((qbo_item.get("ExpenseAccountRef") or {}).get("value") or "") or None
    return cache[item_id]


# Stock and clearing accounts: rows on them are sent as before (ERPNext owns stock).
STOCK_ACCOUNT_TYPES = ("Stock Received But Not Billed", "Asset Received But Not Billed", "Stock")


STOCK_COMPANY_ACCOUNTS = ("stock_received_but_not_billed", "default_inventory_account", "asset_received_but_not_billed")


def _row_expense_account_id(row, api, settings):
    """
    QuickBooks account of the row's Expense Account, or None and the line
    is sent as before. Stock and clearing accounts (account type Stock,
    Stock / Asset Received But Not Billed, and the company's inventory and
    received-but-not-billed accounts) are left alone: ERPNext owns stock and
    Purchase Receipts are not synced. Every other account follows the row,
    assets included, so an asset is never booked as an expense.

    Example: a laptop on "Office Equipment - UTC" -> that account's
    QuickBooks id; a stock item on "Stock Received But Not Billed - UTC" -> None.

    Parameters:
        row (Document, required): Purchase Invoice / Purchase Order item row.
        api (QuickBooksAPI, required): QuickBooks client.
        settings (Document, required): Quickbooks Setting.

    Returns:
        str: The QuickBooks account Id, or None.
    """
    from quickbooks_connector.masters import accounts as qb_accounts

    account = row.get("expense_account") if hasattr(row, "get") else getattr(row, "expense_account", None)
    if not account or _is_stock_account(account, settings.company):
        return None
    return str(qb_accounts.qbo_account_for(api, settings, account, create=True)["Id"])


def _is_stock_account(account, company):
    """
    Whether an account is a stock or clearing account whose purchase rows
    are sent as before.

    Parameters:
        account (str, required): ERPNext account.
        company (str, required): The company linked to QuickBooks.

    Returns:
        bool: True for a stock / clearing account.
    """
    if frappe.get_cached_value("Account", account, "account_type") in STOCK_ACCOUNT_TYPES:
        return True
    return any(frappe.get_cached_value("Company", company, field) == account for field in STOCK_COMPANY_ACCOUNTS)


def _purchase_row_line(row, default_account_id, tax_code, amount, description, api, settings):
    """
    The Bill / VendorCredit / Expense / PurchaseOrder line of an item row,
    booked to the same account as in ERPNext.

    - The row's Expense Account is mapped to QuickBooks. An item line is kept
      only when the QuickBooks item books to that account (QuickBooks takes
      an item line's account from the item, not the line).
    - Otherwise an account line on the row's account (an asset account too),
      with qty x rate in the description.
    - Rows on a stock / clearing account, or without an account, keep the
      item line, else default_account_id.

    Example: item Pump booked in QuickBooks to Cost of Goods Sold, row on
    Repairs - UTC -> account line on Repairs, "Pump: Garden pump (4 x 10.00)".

    Parameters:
        row (Document, required): The item row.
        default_account_id (str, required): QuickBooks account when the row has none.
        tax_code (str, optional): TaxCodeRef value, or None.
        amount (float, required): The line amount.
        description (str, required): The line description of an item line.
        api (QuickBooksAPI, optional): QuickBooks client.
        settings (Document, required): Quickbooks Setting.

    Returns:
        dict: The QuickBooks line.
    """
    item_id = _purchase_item_id(row)
    account_id = _row_expense_account_id(row, api or core_client.QuickBooksAPI(), settings)
    if not account_id:
        return qb_tax.purchase_line(row, default_account_id, tax_code, amount, description, item_id)
    if item_id and _qbo_item_expense_account(item_id) == account_id:
        return qb_tax.purchase_line(row, account_id, tax_code, amount, description, item_id)
    if item_id:  # the item books elsewhere: say what was bought on the account line
        description = _row_line_description(row)
    return qb_tax.purchase_line(row, account_id, tax_code, amount, description)


def _row_line_description(row):
    """
    Description of an account line that replaces an item line: item name,
    description and qty x rate, at most 4000 characters.

    Example: "Pump: Garden pump (4 x 10.00)".
    """
    name = row.item_name or row.item_code or ""
    text = strip_html(row.description or "").strip()
    head = name if not text or text == name else f"{name}: {text}"
    return f"{head} ({flt(row.qty):g} x {flt(row.rate):.2f})"[:4000]


def get_qb_expense_account_id(settings):
    """QuickBooks Id of the expense account used on Bill / VendorCredit lines.

    The previous filter combined ["quickbooks_id", "!=", ""] with
    ["quickbooks_id", "!=", None]. frappe.db.get_value keeps one condition per
    field, and "!= NULL" matches no row, so no account was ever found.
    """
    return frappe.db.get_value(
        "Account",
        [
            ["company", "=", settings.company],
            ["quickbooks_id", "is", "set"],
            ["account_type", "in", ["Expense Account", "Cost of Goods Sold"]]
        ],
        "quickbooks_id"
    )
