# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""QuickBooks Account -> ERPNext Account."""

import frappe

from quickbooks_connector.core import settings as core_settings


def create_or_update_account(qb_account):
    """Map QuickBooks accounts to ERPNext accounts"""
    try:
        account_id = qb_account.get('Id')
        account_name = qb_account.get('Name')
        account_type = qb_account.get('AccountType', '')

        if not account_id or not account_name:
            return "skipped"

        company = core_settings.get_settings().company
        if not company:
            return "skipped"

        type_mapping = {
            'Bank': ['Bank', 'Cash'],
            'Accounts Receivable': ['Receivable'],
            'Accounts Payable': ['Payable'],
            'Credit Card': ['Bank'],
            'Income': ['Income Account'],
            'Expense': ['Expense Account'],
            'Cost of Goods Sold': ['Cost of Goods Sold'],
            'Other Income': ['Income Account'],
            'Other Expense': ['Expense Account'],
            'Equity': ['Equity'],
            'Fixed Asset': ['Fixed Asset'],
            'Other Current Asset': ['Current Asset'],
            'Other Asset': ['Current Asset', 'Stock'],
            'Other Current Liability': ['Current Liability'],
            'Long Term Liability': ['Current Liability']
        }

        erp_account_types = type_mapping.get(account_type, [])
        matched_account = None

        for erp_type in erp_account_types:
            type_accounts = frappe.get_all(
                "Account",
                filters={
                    "account_type": erp_type,
                    "company": company,
                    "is_group": 0,
                    "quickbooks_id": ["in", ["", None]]
                },
                fields=["name", "account_name", "account_type"],
                limit=10
            )

            if type_accounts:
                for acc in type_accounts:
                    if not acc.get('quickbooks_id'):
                        matched_account = acc
                        break
                if matched_account:
                    break

        if matched_account:
            account = frappe.get_doc("Account", matched_account.name)
            account.quickbooks_id = account_id

            qb_info = f"QB: {account_name} ({account_type})"
            if hasattr(account, "remarks"):
                if not account.remarks:
                    account.remarks = qb_info
                elif qb_info not in account.remarks:
                    account.remarks = f"{account.remarks} | {qb_info}"

            account.save(ignore_permissions=True)
            frappe.db.commit()

            frappe.logger().info(
                f"Mapped: QB '{account_name}' ({account_type}, ID: {account_id}) -> "
                f"ERP '{account.account_name}' ({account.account_type})"
            )
            return "updated"
        else:
            frappe.logger().debug(
                f"No match for QB Account: '{account_name}' (Type: {account_type}, ID: {account_id})"
            )
            return "skipped"

    except Exception as e:
        frappe.log_error(
            title="Account Mapping Error",
            message=f"QB Account: {account_name}, Error: {str(e)}"
        )
        return "error"
