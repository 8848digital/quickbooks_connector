# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Quickbooks Setting access for the whole app."""

import frappe
from frappe import _


def get_settings():
    """Get QuickBooks Settings document"""
    try:
        settings = frappe.get_all(
            "Quickbooks Setting",
            filters={"name": ["!=", ""]},
            limit=1,
            ignore_permissions=True
        )
        if not settings:
            frappe.throw(
                _("Please create a Quickbooks Setting record first.")
            )
        return frappe.get_doc(
            "Quickbooks Setting",
            settings[0].name,
            ignore_permissions=True
        )
    except Exception as e:
        frappe.log_error(
            title="QuickBooks Settings Error",
            message=f"Failed to get settings: {str(e)}"
        )
        raise
