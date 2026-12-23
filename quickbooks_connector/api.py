# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Old home of the connector's main functions, now split into sub-packages
(#99): core/ (client, OAuth, settings, sync log, cancel), masters/, sales/,
purchases/ and payments/. Every name stays importable from here, so old
dotted paths keep working: hooks, scheduled jobs, frappe.call methods,
saved links, and the OAuth redirect URI registered with Intuit
(quickbooks_connector.api.oauth_callback)."""

import frappe  # noqa: F401
from quickbooks_connector.core.constants import MINOR_VERSION  # noqa: F401
import requests  # noqa: F401
import copy  # noqa: F401
import json  # noqa: F401
import base64  # noqa: F401
from frappe import _  # noqa: F401
from frappe.utils import now_datetime, get_datetime, getdate, cstr, strip_html  # noqa: F401
from urllib.parse import urlencode, quote  # noqa: F401
import secrets  # noqa: F401
from datetime import timedelta  # noqa: F401
from frappe.utils import cint, flt  # noqa: F401
from quickbooks_connector.core import address as qb_address
from quickbooks_connector.core import currency as qb_currency
from quickbooks_connector.core import entity_map as qb_entity_map
from quickbooks_connector.core import issues as qb_issues
from quickbooks_connector.core import refs as qb_refs
from quickbooks_connector.masters import classes as qb_classes
from quickbooks_connector.masters import ensure as qb_masters
from quickbooks_connector.tax import payloads as qb_tax
from quickbooks_connector.tax import totals as qb_totals
from quickbooks_connector.purchases import expense_push as qb_purchase_push
from quickbooks_connector.core import push_registry as qb_push_registry
from quickbooks_connector.sales import sales_receipt_push as qb_sales_receipt_push

from quickbooks_connector.core.settings import (  # noqa: F401
	get_settings,
)
from quickbooks_connector.core.oauth import (  # noqa: F401
	LEGACY_TOKEN_KEYS,
	STATE_TIMEOUT,
	TOKEN_LOCK,
	TOKEN_REFRESH_BUFFER,
	_cache_token,
	_cached_token,
	_latest_tokens,
	_store_tokens,
	clear_legacy_token_cache,
	disconnect,
	exchange_code_for_tokens,
	get_authorization_url,
	get_valid_access_token,
	oauth_callback,
	refresh_tokens,
	save_tokens,
)
from quickbooks_connector.core.oauth_pages import (  # noqa: F401
	render_error_page,
	render_success_page,
)
from quickbooks_connector.core.client import (  # noqa: F401
	QuickBooksAPI,
	_fault_codes,
	_fault_errors,
	fetch_us_uses_ast,
	get_company_info,
	get_us_tax_codes,
	new_request_id,
	qb_fault_message,
	test_connection,
)
from quickbooks_connector.core.sync_log import (  # noqa: F401
	_PENDING_LOGS,
	_forget_pending_logs,
	_keep_log_on_rollback,
	_restore_logs,
	_restore_logs_last,
	clear_sync_logs,
	get_sync_settings,
	get_sync_status,
	initialize,
	log_action,
)
from quickbooks_connector.core.push_state import (  # noqa: F401
	MASTER_DOCTYPES,
	_earlier_push,
	_ensure_masters,
	_remember_push,
	_reuse_earlier_push,
	_store_sync_token,
)
from quickbooks_connector.core.cancel import (  # noqa: F401
	QB_CANCEL_OPERATION,
	QB_ENTITY_ENDPOINT,
	QB_VOID_PARAMS,
	_record_qb_deletion,
	on_cancel_remove_from_qb,
	qb_entity_of,
	remove_qb_transaction,
)
from quickbooks_connector.core.scheduler import (  # noqa: F401
	scheduled_sync,
	scheduled_token_refresh,
)
from quickbooks_connector.masters.first_import import (  # noqa: F401
	MASTER_SYNC_ROLES,
	get_master_sync_counts,
	run_two_way_master_sync,
	sync_accounts,
	sync_all,
	sync_customers,
	sync_items,
	sync_suppliers,
	sync_with_pagination,
	two_way_master_sync,
)
from quickbooks_connector.masters.party_pull import (  # noqa: F401
	DEFAULT_CUSTOMER_GROUP,
	DEFAULT_CUSTOMER_TYPE,
	DEFAULT_TERRITORY,
	_update_party_address,
	create_or_update_customer,
	create_or_update_supplier,
)
from quickbooks_connector.masters.item_pull import (  # noqa: F401
	DEFAULT_ITEM_GROUP,
	DEFAULT_STOCK_UOM,
	_pulled_item_income_account,
	create_or_update_item,
)
from quickbooks_connector.masters.account_pull import (  # noqa: F401
	create_or_update_account,
)
from quickbooks_connector.sales.invoice_push import (  # noqa: F401
	SYNC_STATUS_WARNING,
	_complete_us_ast_override,
	_mark_sales_invoice_sync_error,
	_us_sales_tax_warning,
	create_qb_invoice_from_sales_invoice,
	push_sales_invoice_to_quickbooks,
)
from quickbooks_connector.sales.bulk_push import (  # noqa: F401
	bulk_push_sales_invoices,
	get_unsynced_invoice_count,
	get_unsynced_invoices,
	process_single_invoice_push,
	retry_failed_syncs,
)
from quickbooks_connector.sales.manual import (  # noqa: F401
	_apply_pushed_credit,
	manual_amend_invoice,
	manual_create_credit_memo,
)
from quickbooks_connector.purchases.bill_lines import (  # noqa: F401
	STOCK_ACCOUNT_TYPES,
	STOCK_COMPANY_ACCOUNTS,
	_is_stock_account,
	_purchase_item_id,
	_purchase_row_line,
	_qbo_item_expense_account,
	_qbo_item_id,
	_row_expense_account_id,
	_row_line_description,
	get_qb_expense_account_id,
)
from quickbooks_connector.purchases.bill_push import (  # noqa: F401
	_mark_purchase_invoice_sync_error,
	_mark_purchase_invoice_sync_success,
	create_qb_bill_from_purchase_invoice,
	push_purchase_invoice_to_quickbooks,
)
from quickbooks_connector.purchases.bulk_push import (  # noqa: F401
	bulk_push_purchase_invoices,
	get_unsynced_purchase_invoices,
	process_single_purchase_invoice_push,
)
from quickbooks_connector.purchases.manual import (  # noqa: F401
	manual_amend_bill,
	manual_create_vendor_credit,
	manual_void_bill,
)
from quickbooks_connector.payments.first_import import (  # noqa: F401
	create_or_update_bill_payment_entry,
	create_or_update_payment_entry,
	get_or_create_mode_of_payment,
	map_payment_method,
	sync_bill_payments,
	sync_payments,
	sync_recent_payments,
)
