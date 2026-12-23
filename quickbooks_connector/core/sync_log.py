# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""The QuickBooks Sync Log: log_action, and the log entries kept when a
request rolls back."""

import copy
import json

import frappe
from frappe.utils import now_datetime

from quickbooks_connector.core import settings as core_settings


def log_action(action, details, status="Info", settings_name=None, entity_type=None, entity_id=None, error=None):
    """Log actions to Quickbooks Sync Log"""
    try:
        if not settings_name:
            try:
                settings = frappe.get_all(
                    "Quickbooks Setting",
                    limit=1,
                    ignore_permissions=True
                )
                settings_name = settings[0].name if settings else None
            except Exception:
                settings_name = None

        log_entry = {
            "doctype": "Quickbooks Sync Log",
            "action": action,
            # the doctype's field for details is "long_text"; "details" was
            # never stored
            "long_text": json.dumps(details, indent=2, default=str),
            "timestamp": now_datetime(),
            "status": status,
            "quickbook_settings": settings_name,
            "entity_type": entity_type or "",
            "entity_id": entity_id,
            "error": error
        }

        # No commit here: committing made the caller's half-done work permanent
        # (e.g. a push that failed after logging). The entry is part of the
        # caller's transaction; if that is rolled back, it is written again.
        _keep_log_on_rollback(copy.deepcopy(log_entry))
        frappe.get_doc(log_entry).insert(ignore_permissions=True)

    except Exception as e:
        frappe.log_error(title="QuickBooks Logging Error", message=str(e))


_PENDING_LOGS = "quickbooks_sync_logs_pending"


def _keep_log_on_rollback(log_entry):
    """Remember a Sync Log entry until the current transaction ends.

    Commit: forgotten (it is already saved). Rollback: inserted again and
    committed on its own, so failures stay visible in the audit trail.
    """
    pending = getattr(frappe.local, _PENDING_LOGS, None)
    if pending is None:
        pending = []
        setattr(frappe.local, _PENDING_LOGS, pending)
        frappe.db.after_commit.add(_forget_pending_logs)
        frappe.db.after_rollback.add(_restore_logs_last)
    pending.append(log_entry)


def _forget_pending_logs():
    setattr(frappe.local, _PENDING_LOGS, None)


def _restore_logs_last():
    # We are inside after_rollback.run(). _restore_logs commits, and a commit
    # clears the callbacks still queued, so queue it behind Frappe's own.
    frappe.db.after_rollback.add(_restore_logs)


def _restore_logs():
    entries = getattr(frappe.local, _PENDING_LOGS, None) or []
    setattr(frappe.local, _PENDING_LOGS, None)
    if not entries:
        return
    try:
        for entry in entries:
            frappe.get_doc(entry).insert(ignore_permissions=True)
        frappe.db.commit()
    except Exception as e:
        frappe.log_error(title="QuickBooks Logging Error", message=f"Restoring sync logs: {e}")


@frappe.whitelist()
def get_sync_status():
    """Get sync status"""
    try:
        settings = core_settings.get_settings()
        return {
            "success": True,
            "is_connected": settings.is_connected,
            "last_sync": settings.last_sync,
            "company_name": settings.company_name,
            "realm_id": settings.realm_id_company_id
        }
    except Exception as e:
        return {
            "success": False,
            "error": str(e)
        }


@frappe.whitelist()
def clear_sync_logs(settings_name=None):
    settings = frappe.get_doc("Quickbooks Setting", settings_name) if settings_name else core_settings.get_settings()
    frappe.db.delete("Quickbooks Sync Log", {"quickbooks_setting": settings.name})
    frappe.db.commit()  # nosemgrep
    return {"success": True, "message": "Sync logs cleared"}


@frappe.whitelist()
def get_sync_settings():
    """Get sync configuration"""
    try:
        settings = core_settings.get_settings()
        return {
            "success": True,
            "sync_customers": getattr(settings, 'sync_customers', False),
            "sync_items": getattr(settings, 'sync_items', False),
            "sync_payments": getattr(settings, 'sync_payments', True),
            "enable_auto_sync": getattr(settings, 'enable_auto_sync', False)
        }
    except Exception as e:
        return {
            "success": False,
            "error": str(e)
        }


def initialize():
    """Initialize the QuickBooks integration"""
    try:
        # Check if settings exist
        settings = core_settings.get_settings()
        log_action(
            "Integration Initialized",
            {
                "version": "1.0",
                "timestamp": now_datetime()
            }
        )
        return True
    except Exception:
        return False
