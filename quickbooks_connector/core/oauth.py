# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Connecting to QuickBooks: the OAuth 2.0 flow, token storage and refresh,
disconnect. The redirect URI registered with Intuit stays
`quickbooks_connector.api.oauth_callback`: api.py keeps only that name (#102)."""

import base64
import requests
import secrets
from datetime import timedelta
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils import cint
from frappe.utils import now_datetime, get_datetime

from quickbooks_connector.core import client as core_client
from quickbooks_connector.core import oauth_pages as oauth_pages
from quickbooks_connector.core import settings as core_settings
from quickbooks_connector.core import sync_log as sync_log


STATE_TIMEOUT = 300  # 5 minutes


TOKEN_REFRESH_BUFFER = 300  # 5 minutes


@frappe.whitelist()
def get_authorization_url():
    """Generate QuickBooks OAuth 2.0 authorization URL"""
    try:
        settings = core_settings.get_settings()
        
        # Validate required fields
        required_fields = ['client_id', 'redirect_uri']
        for field in required_fields:
            if not getattr(settings, field, None):
                frappe.throw(_(f"{field.replace('_', ' ').title()} is required"))

        scopes = [
            "com.intuit.quickbooks.accounting",
            "openid",
            "profile",
            "email",
            "phone",
            "address"
        ]

      
        state = secrets.token_urlsafe(16)

        state_data = {
            "timestamp": now_datetime(),
            "redirect_uri": settings.redirect_uri
        }
        frappe.cache().set_value(
            f"quickbooks_state:{state}",
            state_data,
            expires_in_sec=STATE_TIMEOUT
        )

        
        params = {
            'client_id': settings.client_id,
            'response_type': 'code',
            'scope': ' '.join(scopes),
            'redirect_uri': settings.redirect_uri,
            'state': state
        }

        auth_url = settings.authorization_endpoint or "https://appcenter.intuit.com/connect/oauth2"
        authorization_url = f"{auth_url}?{urlencode(params)}"

   
        frappe.logger().debug(
            f"QuickBooks Auth URL generated with state: {state}"
        )

        return {
            "success": True,
            "authorization_url": authorization_url,
            "state": state
        }

    except Exception as e:
        frappe.log_error(
            title="QuickBooks Authorization Error",
            message=f"Error generating authorization URL: {str(e)}"
        )
        return {
            "success": False,
            "error": f"Failed to generate authorization URL: {str(e)}"
        }


@frappe.whitelist(allow_guest=True)
def oauth_callback(code=None, state=None, realmId=None, error=None):
    """Handle OAuth 2.0 callback from QuickBooks"""
    

    
    try:
        if error:
            error_msg = f"OAuth Error: {error}"
            frappe.log_error("QuickBooks OAuth Error", error_msg)
            return oauth_pages.render_error_page("OAuth Error", error)

        if not code:
            return oauth_pages.render_error_page("Missing Code", "No authorization code received")

        if not state:
            return oauth_pages.render_error_page("Missing State", "No state parameter received")

        stored_state = frappe.cache().get_value(f"quickbooks_state:{state}")
        if not stored_state:
            return oauth_pages.render_error_page("Invalid State", "State parameter verification failed or expired")

        frappe.cache().delete_key(f"quickbooks_state:{state}")

        frappe.logger().debug(f"QuickBooks Callback - Code: {code[:10]}..., RealmId: {realmId}")

        settings = core_settings.get_settings()

        token_data = exchange_code_for_tokens(code, settings)
        if not token_data:
            return oauth_pages.render_error_page("Token Exchange Failed", "Failed to exchange authorization code for tokens")

        save_tokens(settings, token_data, realmId)

        test_result = core_client.test_connection()
        if test_result.get("success"):
            # test_connection() saved its own copy of the settings (including
            # us_uses_ast); reload so this save doesn't fail with "Document has
            # been modified after you have opened it".
            settings.reload()
            settings.is_connected = 1
            settings.company_name = test_result.get("company_name", "")
            settings.save(ignore_permissions=True)
            frappe.db.commit()

            sync_log.log_action("Connection Established", {
                "company": settings.company_name,
                "realm_id": realmId,
                "timestamp": now_datetime()
            })

            return oauth_pages.render_success_page()
        else:
            return oauth_pages.render_error_page("Connection Test Failed", test_result.get('error', 'Unknown error'))

    except Exception as e:
        frappe.log_error(title="QuickBooks OAuth Callback Error", message=str(e))
        return oauth_pages.render_error_page("Connection Error", str(e))


def exchange_code_for_tokens(code, settings):
    """Exchange authorization code for tokens"""
    try:
        token_url = settings.token_endpoint
        
     
        client_secret = settings.get_password('client_secret')
        if not client_secret:
            frappe.throw(_("Client secret not found in settings"))

        auth_string = f"{settings.client_id}:{client_secret}"
        encoded_auth = base64.b64encode(auth_string.encode()).decode()

        headers = {
            'Accept': 'application/json',
            'Content-Type': 'application/x-www-form-urlencoded',
            'Authorization': f'Basic {encoded_auth}'
        }

        data = {
            'grant_type': 'authorization_code',
            'code': code,
            'redirect_uri': settings.redirect_uri
        }

        response = requests.post(token_url, headers=headers, data=data, timeout=30)
        response.raise_for_status()
        
        token_data = response.json()
        
      
        required_token_fields = ['access_token', 'refresh_token', 'expires_in']
        for field in required_token_fields:
            if field not in token_data:
                frappe.throw(_(f"Missing required token field: {field}"))

        return token_data

    except requests.exceptions.RequestException as e:
        frappe.log_error(
            title="Token Exchange HTTP Error",
            message=f"HTTP Error: {str(e)}"
        )
        frappe.throw(_(f"Token exchange failed: {str(e)}"))
    except Exception as e:
        frappe.log_error(
            title="Token Exchange Error",
            message=str(e)
        )
        frappe.throw(_(f"Token exchange failed: {str(e)}"))


def save_tokens(settings, token_data, realm_id=None):
    """Save tokens to settings"""
    try:
      
        settings.access_token = token_data.get("access_token")
        settings.refresh_token = token_data.get("refresh_token")
        
        expires_in = token_data.get('expires_in', 3600)
        settings.token_expiry = now_datetime() + timedelta(
            seconds=expires_in - TOKEN_REFRESH_BUFFER
        )

        if realm_id:
            settings.realm_id_company_id = realm_id

        settings.save(ignore_permissions=True)
        frappe.db.commit()
        _cache_token(token_data.get("access_token"), settings.token_expiry)
        clear_legacy_token_cache()

        sync_log.log_action(
            "Tokens Saved",
            {
                "realm_id": realm_id,
                "expires_at": settings.token_expiry
            }
        )

    except Exception as e:
        frappe.log_error("Save Tokens Error", str(e))
        frappe.throw(_(f"Failed to save tokens: {str(e)}"))


TOKEN_LOCK = "quickbooks_token_refresh"


@frappe.whitelist()
def refresh_tokens(force=True, min_valid_seconds=0):
    """Refresh the access token, one process at a time.

    Redis holds only the lock. After acquiring it, the latest committed
    tokens are re-read from the database (see _latest_tokens).
    Unless force, a token still valid for min_valid_seconds is kept: another
    process already refreshed it. QuickBooks rotates refresh tokens, so two
    parallel refreshes could lose the new one.
    """
    lock = frappe.cache().lock(TOKEN_LOCK, timeout=120, blocking_timeout=45)
    if not lock.acquire(blocking=True):
        return {"success": False, "error": "Another token refresh did not finish in time"}
    try:
        clear_legacy_token_cache()
        settings = core_settings.get_settings()
        latest = _latest_tokens(settings.name)
        if not cint(force) and latest.expiry and latest.access_token and \
                (latest.expiry - now_datetime()).total_seconds() > max(cint(min_valid_seconds), 60):
            _cache_token(latest.access_token, latest.expiry)
            return {"success": True, "message": "Token already refreshed", "refreshed": False}
        if not latest.refresh_token:
            return {"success": False, "error": "No refresh token available"}

        client_secret = settings.get_password('client_secret')
        if not client_secret:
            return {"success": False, "error": "Missing client secret"}
        encoded_auth = base64.b64encode(f"{settings.client_id}:{client_secret}".encode()).decode()
        response = requests.post(
            settings.token_endpoint,
            headers={
                'Accept': 'application/json',
                'Content-Type': 'application/x-www-form-urlencoded',
                'Authorization': f'Basic {encoded_auth}'
            },
            data={'grant_type': 'refresh_token', 'refresh_token': latest.refresh_token},
            timeout=30,
        )
        response.raise_for_status()
        _store_tokens(settings.name, response.json())
        sync_log.log_action("Tokens Refreshed", {"success": True})
        return {"success": True, "message": "Tokens refreshed successfully", "refreshed": True}

    except requests.exceptions.RequestException as e:
        error_msg = f"Token refresh failed: {str(e)}"
        sync_log.log_action("Token Refresh Failed", {"error": error_msg}, status="Failed")
        return {"success": False, "error": error_msg}
    except Exception as e:
        error_msg = f"Token refresh error: {str(e)}"
        sync_log.log_action("Token Refresh Failed", {"error": error_msg}, status="Failed")
        return {"success": False, "error": error_msg}
    finally:
        try:
            lock.release()
        except Exception:
            pass


# Redis keys used by earlier versions to share tokens; tokens are no longer
# kept in Redis (only the refresh lock is). Deleted on refresh and by a patch.
LEGACY_TOKEN_KEYS = ("quickbooks_access_token", "quickbooks_refresh_token")


def clear_legacy_token_cache():
    for key in LEGACY_TOKEN_KEYS:
        frappe.cache().delete_value(key)


def _latest_tokens(settings_name):
    """Latest committed tokens from the Quickbooks Setting Password fields.

    Read on a separate, short-lived database connection: the caller's own
    connection may be inside a transaction that started before another
    process committed its refresh, and a consistent read there would return
    the old (already rotated) refresh token. Committing the caller's work to
    get a fresh view is not an option (half a submit or pull would be saved),
    and locking reads deadlocked against the refreshing process. A plain read
    on a new connection sees the latest commit and takes no locks."""
    from frappe.database import get_db
    from frappe.utils.password import get_decrypted_password

    conf = frappe.local.conf
    fresh = get_db(socket=conf.db_socket, host=conf.db_host, port=conf.db_port, user=conf.db_name,
        password=conf.db_password, cur_db_name=conf.db_name)
    own = frappe.local.db
    frappe.local.db = fresh
    try:
        expiry = frappe.db.get_value("Quickbooks Setting", settings_name, "token_expiry")
        return frappe._dict(
            expiry=get_datetime(expiry) if expiry else None,
            access_token=get_decrypted_password("Quickbooks Setting", settings_name, "access_token", raise_exception=False),
            refresh_token=get_decrypted_password("Quickbooks Setting", settings_name, "refresh_token", raise_exception=False),
        )
    finally:
        frappe.local.db = own
        try:
            fresh.rollback()
            fresh.close()
        except Exception:
            pass


def _store_tokens(settings_name, token_data):
    """Save refreshed tokens in the Password fields with direct writes (no
    Document.save, so no "Document has been modified" when another process
    touched the settings) and commit at once: QuickBooks has already rotated
    the refresh token."""
    from frappe.utils.password import set_encrypted_password

    expiry = now_datetime() + timedelta(seconds=token_data.get("expires_in", 3600) - TOKEN_REFRESH_BUFFER)
    set_encrypted_password("Quickbooks Setting", settings_name, token_data.get("access_token"), "access_token")
    if token_data.get("refresh_token"):
        set_encrypted_password("Quickbooks Setting", settings_name, token_data["refresh_token"], "refresh_token")
    frappe.db.set_value("Quickbooks Setting", settings_name, "token_expiry", expiry, update_modified=False)
    frappe.db.commit()
    _cache_token(token_data.get("access_token"), expiry)
    sync_log.log_action("Tokens Saved", {"expires_at": expiry})


def _cache_token(token, expiry):
    """Keep the token for the rest of this request / job only (process
    memory, never Redis)."""
    if token and expiry:
        frappe.local.qb_access_token = (token, get_datetime(expiry))


def _cached_token(min_valid_seconds=60):
    cached = getattr(frappe.local, "qb_access_token", None)
    if cached and (cached[1] - now_datetime()).total_seconds() > min_valid_seconds:
        return cached[0]
    return None


def get_valid_access_token():
    """A valid access token: the one this request already used, else the
    latest committed one, else refreshed (under the lock, see refresh_tokens)."""
    try:
        token = _cached_token()
        if token:
            return token
        settings = core_settings.get_settings()
        if not settings.access_token:
            frappe.throw(_("Not connected to QuickBooks"))
        latest = _latest_tokens(settings.name)
        if latest.access_token and latest.expiry and (latest.expiry - now_datetime()).total_seconds() > 60:
            _cache_token(latest.access_token, latest.expiry)
            return latest.access_token
        result = refresh_tokens(force=False)
        if not result.get("success"):
            frappe.throw(_("Failed to refresh token: {0}").format(result.get("error")))
        token = _cached_token(min_valid_seconds=0) or _latest_tokens(settings.name).access_token
        if not token:
            frappe.throw(_("Access token not found"))
        return token

    except Exception as e:
        frappe.log_error(
            title="Get Access Token Error",
            message=str(e)
        )
        raise


@frappe.whitelist()
def disconnect():
    """Disconnect from QuickBooks"""
    try:
        settings = core_settings.get_settings()
        
       
        settings.access_token = ""
        settings.refresh_token = ""
        settings.realm_id_company_id = ""
        settings.token_expiry = None
        settings.is_connected = 0
        settings.company_name = ""
        settings.save()
        frappe.db.commit()

        sync_log.log_action("Disconnected", {"timestamp": now_datetime()})
        
        return {
            "success": True,
            "message": "Disconnected from QuickBooks successfully"
        }

    except Exception as e:
        error_msg = str(e)
        sync_log.log_action("Disconnect Failed", {"error": error_msg})
