# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""The QuickBooks HTTP client: every call goes through
QuickBooksAPI.make_request (token, requestid, retries, Fault handling),
and the connection checks built on it."""

import json
import requests
from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import now_datetime

from quickbooks_connector.tax import payloads as qb_tax
from quickbooks_connector.core import oauth as core_oauth
from quickbooks_connector.core import settings as core_settings
from quickbooks_connector.core import sync_log as sync_log
from quickbooks_connector.core.constants import MINOR_VERSION


@frappe.whitelist()
def get_company_info():
    api = QuickBooksAPI()
    return api.get_company_info()


def new_request_id():
    import uuid

    return uuid.uuid4().hex


def _fault_errors(body):
    """
    The error list of a QuickBooks fault body. Most endpoints write
    {"Fault": {"Error": [{"Message", "Detail", "code"}]}}; some (a GET of a
    deleted Transfer) write the same keys in lower case.

    Parameters:
        body (str, optional): The response text.

    Returns:
        list: Error dicts with Message, Detail and code keys; [] when the body is not a fault.
    """
    try:
        data = json.loads(body or "")
        fault = data.get("Fault") or data.get("fault") or {}
        errors = fault.get("Error") or fault.get("error") or []
    except (ValueError, AttributeError):
        return []
    return [{"Message": e.get("Message") or e.get("message"), "Detail": e.get("Detail") or e.get("detail"),
        "code": e.get("code")} for e in errors if isinstance(e, dict)]


def _fault_codes(body):
    return {str(err.get("code")) for err in _fault_errors(body)}


def qb_fault_message(body):
    """'QuickBooks error 6240: Duplicate Name Exists Error - The name ...' from
    a QuickBooks Fault JSON body, or None when the body is not a Fault."""
    parts = []
    for err in _fault_errors(body):
        text = err.get("Message") or ""
        if err.get("Detail"):
            text = f"{text} - {err['Detail']}" if text else err["Detail"]
        parts.append(f"QuickBooks error {err.get('code')}: {text}")
    return "; ".join(parts) or None


class QuickBooksAPI:
    """QuickBooks API Client"""
    
    def __init__(self):
        self.settings = core_settings.get_settings()
        self.max_retries = 3
        self.timeout = 60

    def get_api_endpoint(self):
        """Get correct API endpoint"""
        if self.settings.environment == "Sandbox":
            return self.settings.api_endpoint_sandbox or "https://sandbox-quickbooks.api.intuit.com/v3"
        else:
            return self.settings.api_endpoint_production or "https://quickbooks.api.intuit.com/v3"

    def make_request(self, endpoint, method='GET', data=None, params=None, retry_count=0, missing_ok=False):
        """missing_ok: a GET answered with error 610 (Object Not Found, e.g. a
        deleted transaction) returns {} instead of raising."""
        if method.upper() != "GET":
            # Idempotency: QuickBooks applies a write with the same requestid
            # only once. Set on the first try, reused by every retry below.
            params = dict(params or {})
            params.setdefault("requestid", new_request_id())
        try:
            access_token = core_oauth.get_valid_access_token()

            if not self.settings.realm_id_company_id:
                frappe.throw(_("Realm ID not found. Please connect first."))

            base_url = self.get_api_endpoint()
            url = f"{base_url}/company/{self.settings.realm_id_company_id}/{endpoint}"

            headers = {
                'Authorization': f'Bearer {access_token}',
                'Accept': 'application/json',
                'Content-Type': 'application/json',
                'User-Agent': 'ERPNext-QuickBooks-Integration/1.0'
            }

            response = requests.request(
                method=method,
                url=url,
                headers=headers,
                json=data,
                params=params,
                timeout=self.timeout
            )

            if response.status_code == 429 and retry_count < self.max_retries:
                import time
                time.sleep(60)
                return self.make_request(endpoint, method, data, params, retry_count + 1, missing_ok)

            response.raise_for_status()
            data = response.json()
            # QuickBooks reports some failures inside an HTTP 200, e.g. "void"
            # on a Bill returns {"Fault": {... "code": "10000"}} with status 200.
            if isinstance(data, dict) and data.get("Fault"):
                frappe.log_error("QuickBooks Fault in HTTP 200", f"{url}\n{response.text}")
                frappe.throw(_(qb_fault_message(response.text) or response.text))
            return data

        except requests.exceptions.HTTPError as e:
            # A requests Response is falsy for 4xx/5xx, so `if e.response`
            # always dropped QuickBooks' error body.
            details = e.response.text if e.response is not None else ""
            if missing_ok and _fault_codes(details) & {"610"}:
                return {}
            fresh = self._refresh_stale(endpoint, method, data, details, retry_count)
            if fresh is not None:
                # 5010 Stale Object: re-read the record, retry once with its
                # current SyncToken (a different write, so a new requestid)
                params = {**(params or {}), "requestid": new_request_id()}
                return self.make_request(endpoint, method, fresh, params, retry_count=99)
            frappe.log_error("QuickBooks HTTP Error", f"{url}\n{details}")
            frappe.throw(_(qb_fault_message(details) or details or str(e)))
        except requests.exceptions.RequestException as e:
            # A slow or dropped QuickBooks reply (seen on the sandbox: 60 s
            # read timeout) is retried twice before giving up.
            if isinstance(e, (requests.exceptions.Timeout, requests.exceptions.ConnectionError)) and retry_count < 2:
                import time
                time.sleep(2 * (retry_count + 1))
                return self.make_request(endpoint, method, data, params, retry_count + 1)
            frappe.log_error("QuickBooks Network Error", f"{endpoint}: {e}")
            frappe.throw(_("Network error while calling QuickBooks: {0}").format(str(e)[:200]))
        except frappe.ValidationError:
            raise
        except Exception as e:
            frappe.log_error("QuickBooks API Error", str(e))
            frappe.throw(_("Unexpected QuickBooks API error"))


    def _refresh_stale(self, endpoint, method, data, details, retry_count):
        """For a 5010 (Stale Object) on an update: the payload with the
        record's current SyncToken, else None. Only once per write."""
        if retry_count == 99 or method.upper() != "POST" or not isinstance(data, dict) or not data.get("Id"):
            return None
        try:
            errors = (json.loads(details or "{}").get("Fault") or {}).get("Error", [])
        except ValueError:
            return None
        # the sandbox sends {"Message": "StaleObjectError", "code": ""}; the docs say code 5010
        if not any(str(err.get("code")) == "5010" or err.get("Message") == "StaleObjectError" for err in errors):
            return None
        current = self.make_request(f"{endpoint.split('?')[0]}/{data['Id']}", params={"minorversion": MINOR_VERSION})
        record = next((v for v in current.values() if isinstance(v, dict) and "SyncToken" in v), None)
        if not record:
            return None
        frappe.logger("quickbooks").info(f"Stale Object retried: {endpoint} {data['Id']}: SyncToken {data.get('SyncToken')} -> {record['SyncToken']}")
        return {**data, "SyncToken": record["SyncToken"]}

    def get_accounts(self, start_position=1, max_results=1000):
        """Get accounts with pagination"""
        query = f"SELECT * FROM Account STARTPOSITION {start_position} MAXRESULTS {max_results}"
        return self.make_request(f'query?query={quote(query)}')
    
    # ============ QUICKBOOKS BILL PAYMENT SYNC ============

    def get_bills(self, start_position=1, max_results=1000):
        """Get bills from QuickBooks with pagination"""
        query = f"SELECT * FROM Bill STARTPOSITION {start_position} MAXRESULTS {max_results}"
        return self.make_request(f'query?query={quote(query)}')

   

    def get_bill_payments(self, start_position=1, max_results=1000):
        """Get bill payments from QuickBooks"""
        query = f"SELECT * FROM BillPayment STARTPOSITION {start_position} MAXRESULTS {max_results}"
        return self.make_request(f'query?query={quote(query)}')

    # ============ API Methods ============
    
    def get_company_info(self):
        """Get company info"""
        realm_id = self.settings.realm_id_company_id
        if not realm_id:
            frappe.throw(_("Realm ID not found"))
        
        return self.make_request(
            f"companyinfo/{realm_id}",
            params={"minorversion": MINOR_VERSION}
        )

    def get_customers(self, start_position=1, max_results=1000):
        """Get customers with pagination"""
        query = f"SELECT * FROM Customer STARTPOSITION {start_position} MAXRESULTS {max_results}"
        return self.make_request(f'query?query={quote(query)}')

    def get_items(self, start_position=1, max_results=1000):
        """Get items with pagination"""
        query = f"SELECT * FROM Item STARTPOSITION {start_position} MAXRESULTS {max_results}"
        return self.make_request(f'query?query={quote(query)}')

    def get_payments(self, start_position=1, max_results=1000):
        """Get payments from QuickBooks with pagination"""
        query = f"SELECT * FROM Payment STARTPOSITION {start_position} MAXRESULTS {max_results}"
        return self.make_request(f'query?query={quote(query)}')

    def get_payment_by_id(self, payment_id):
        """Get specific payment by ID"""
        return self.make_request(f'payment/{payment_id}')

    def get_payments_by_date_range(self, start_date, end_date, start_position=1, max_results=1000):
        """Get payments within date range"""
        query = f"SELECT * FROM Payment WHERE TxnDate >= '{start_date}' AND TxnDate <= '{end_date}' STARTPOSITION {start_position} MAXRESULTS {max_results}"
        return self.make_request(f'query?query={quote(query)}')

    def query_all(self, entity, conditions=None):
        """Query all records of an entity with optional conditions"""
        query = f"SELECT * FROM {entity}"
        if conditions:
            query += f" WHERE {conditions}"
        query += f" STARTPOSITION 1 MAXRESULTS 1000"
        return self.make_request(f'query?query={quote(query)}')
    
    def get_vendors(self, start_position=1, max_results=1000):
        query = f"SELECT * FROM Vendor STARTPOSITION {start_position} MAXRESULTS {max_results}"
        return self.make_request(f'query?query={quote(query)}')


@frappe.whitelist()
def test_connection():
    """Test QuickBooks connection"""
    try:
        settings = core_settings.get_settings()
        
        if not settings.access_token:
            return {
                "success": False,
                "error": "Not connected to QuickBooks"
            }

        api = QuickBooksAPI()
        company_info = api.get_company_info()

        if not isinstance(company_info, dict):
            frappe.throw(_("Invalid response from QuickBooks (not JSON)"))
        
        if "CompanyInfo" not in company_info:
            frappe.throw(_("CompanyInfo missing in QuickBooks response"))

        company_name = company_info.get('CompanyInfo', {}).get('CompanyName', 'Unknown')
        region_warning = qb_tax.region_country_warning(
            settings, company_info.get('CompanyInfo', {}).get('Country')
        )

        # Update settings
        settings.is_connected = 1
        settings.company_name = company_name

        us_uses_ast = None
        if qb_tax.is_us(settings):
            us_uses_ast = fetch_us_uses_ast(api)
            if us_uses_ast is not None:
                settings.us_uses_ast = us_uses_ast

        settings.save()
        frappe.db.commit()

        log_details = {
            "company": company_name,
            "timestamp": now_datetime()
        }
        if region_warning:
            log_details["warning"] = region_warning
        sync_log.log_action("Connection Test Success", log_details)

        result = {
            "success": True,
            "company_name": company_name,
            "message": "Successfully connected to QuickBooks"
        }
        if region_warning:
            result["warning"] = region_warning
            result["message"] += f". Warning: {region_warning}"
        if us_uses_ast is not None:
            result["us_uses_ast"] = us_uses_ast
        return result

    except Exception as e:
        error_msg = str(e)
        sync_log.log_action(
            "Connection Test Failed",
            {
                "error": error_msg,
                "timestamp": now_datetime()
            }
        )
        
        if 'settings' in locals():
            settings.is_connected = 0
            settings.save()
            frappe.db.commit()

        return {
            "success": False,
            "error": error_msg
        }


def fetch_us_uses_ast(api):
    """Read Preferences.TaxPrefs.PartnerTaxEnabled (Automated Sales Tax).

    Returns 1/0, or None if Preferences could not be read. A failure here is
    logged but never fails the connection test.
    """
    try:
        prefs = api.make_request("preferences", params={"minorversion": MINOR_VERSION})
        tax_prefs = (prefs or {}).get("Preferences", {}).get("TaxPrefs", {})
        return 1 if tax_prefs.get("PartnerTaxEnabled") else 0
    except Exception as e:
        frappe.log_error(
            title="QuickBooks Preferences Error",
            message=f"Could not read TaxPrefs.PartnerTaxEnabled: {str(e)}"
        )
        return None


@frappe.whitelist()
def get_us_tax_codes():
    """List QuickBooks TaxCodes so a US Sales Tax Code ID can be picked."""
    frappe.only_for("System Manager")
    api = QuickBooksAPI()
    response = api.make_request(
        f"query?query={quote('SELECT * FROM TaxCode MAXRESULTS 1000')}",
        params={"minorversion": MINOR_VERSION}
    )
    codes = (response or {}).get("QueryResponse", {}).get("TaxCode", [])
    return [
        {
            "Id": c.get("Id"),
            "Name": c.get("Name"),
            "Active": c.get("Active"),
            "Taxable": c.get("Taxable"),
        }
        for c in codes
    ]
