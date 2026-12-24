# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Scheduled jobs that are not pulls: the token refresh and the optional
auto sync of masters."""

from frappe.utils import now_datetime, get_datetime

from quickbooks_connector.core import oauth as core_oauth
from quickbooks_connector.core import settings as core_settings
from quickbooks_connector.core import sync_log as sync_log
from quickbooks_connector.masters import first_import as masters_import


def scheduled_token_refresh():
    """Auto refresh tokens"""
    try:
        settings = core_settings.get_settings()
        if settings.is_connected and settings.token_expiry:
            expiry_time = get_datetime(settings.token_expiry)
            current_time = now_datetime()
            
            # Refresh if expires in less than 1 hour
            if (expiry_time - current_time).total_seconds() < 3600:
                refresh_result = core_oauth.refresh_tokens(force=False, min_valid_seconds=3600)
                if refresh_result.get("success"):
                    sync_log.log_action("Scheduled Token Refresh", {"success": True})
                else:
                    sync_log.log_action("Scheduled Token Refresh Failed", refresh_result)
    except Exception as e:
        sync_log.log_action(
            "Scheduled Refresh Error",
            {"error": str(e)}
        )


def scheduled_sync():
    """Auto sync data"""
    try:
        settings = core_settings.get_settings()
        if settings.is_connected and getattr(settings, 'enable_auto_sync', False):
            sync_result = masters_import.sync_all()
            sync_log.log_action(
                "Scheduled Sync Completed",
                sync_result
            )
    except Exception as e:
        sync_log.log_action(
            "Scheduled Sync Error",
            {"error": str(e)}
        )
