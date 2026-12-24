"""ERPNext accounts for QuickBooks accounts used by pulled documents.

ensure_account(ctx, ref): the ERPNext account with the same name in the
company and of the same kind (Asset, Liability, Equity, Income, Expense),
else one created under the parent group for the QuickBooks
AccountType (settings table "Parent Group per QuickBooks Account Type",
else the standard group below). Currency follows the QuickBooks account.
"""

import frappe
from frappe import _

from quickbooks_connector.core.constants import MINOR_VERSION

# QuickBooks AccountType -> (standard ERPNext parent group name, ERPNext account_type)
DEFAULTS = {
	"Bank": ("Bank Accounts", "Bank"),
	"Credit Card": ("Current Liabilities", "Bank"),  # usable as the paying account of a paid Purchase Invoice
	"Accounts Receivable": ("Accounts Receivable", "Receivable"),
	"Accounts Payable": ("Accounts Payable", "Payable"),
	"Other Current Asset": ("Current Assets", ""),
	"Fixed Asset": ("Fixed Assets", "Fixed Asset"),
	"Other Asset": ("Current Assets", ""),
	"Other Current Liability": ("Current Liabilities", ""),
	"Long Term Liability": ("Current Liabilities", ""),
	"Equity": ("Equity", ""),
	"Income": ("Direct Income", "Income Account"),
	"Other Income": ("Indirect Income", "Income Account"),
	"Cost of Goods Sold": ("Direct Expenses", "Cost of Goods Sold"),
	"Expense": ("Indirect Expenses", ""),
	"Other Expense": ("Indirect Expenses", ""),
}


def qbo_account(ctx, account_id):
	cache = ctx.__dict__.setdefault("_qbo_accounts", {})
	if account_id not in cache:
		cache[account_id] = ctx.api.make_request(f"account/{account_id}", params={"minorversion": MINOR_VERSION}).get("Account", {})
	return cache[account_id]


# ERPNext root_type -> QuickBooks Account Classification
CLASSIFICATION = {"Asset": "Asset", "Liability": "Liability", "Equity": "Equity", "Income": "Revenue",
	"Expense": "Expense"}

# QuickBooks AccountSubType -> ERPNext account_type, where it differs from DEFAULTS
SUBTYPE_ACCOUNT_TYPE = {"UndepositedFunds": "Cash"}  # a Payment Entry can receive into it


def ensure_account(ctx, ref):
	"""ERPNext account name for a QuickBooks AccountRef."""
	qbo = qbo_account(ctx, ref["value"])
	name = (qbo.get("Name") or (ref.get("name") or "").split(":")[-1]).strip()
	existing = _same_name_account(ctx.company, name, qbo)
	if existing:
		return existing
	name = new_account_name(ctx.company, name, qbo)
	existing = _same_name_account(ctx.company, name, qbo)
	if existing:
		return existing
	account_type = qbo.get("AccountType") or ""
	parent = parent_group(ctx, account_type)
	currency = (qbo.get("CurrencyRef") or {}).get("value")
	account = frappe.get_doc({
		"doctype": "Account",
		"account_name": name,
		"parent_account": parent,
		"company": ctx.company,
		"account_type": SUBTYPE_ACCOUNT_TYPE.get(qbo.get("AccountSubType")) or DEFAULTS.get(account_type, ("", ""))[1],
		**({"account_currency": currency} if currency else {}),
	})
	account.flags.ignore_permissions = True
	account.insert()
	frappe.get_doc("Account", account.name).add_comment("Comment", _("Created by the QuickBooks pull for QuickBooks account {0} ({1}).").format(name, account_type))
	return account.name


def new_account_name(company, name, qbo):
	"""
	The account name ensure_account gives a QuickBooks account: its short
	name, or its full name when the short name is taken by an account of
	another kind (Truck:Depreciation, a fixed asset, and Depreciation - UTC,
	an expense -> "Truck Depreciation").

	Parameters:
		company (str, required): The ERPNext company.
		name (str, required): The QuickBooks short name.
		qbo (dict, required): The QuickBooks Account.

	Returns:
		str: The account name (without the company abbreviation).
	"""
	if frappe.db.exists("Account", {"company": company, "account_name": name}):
		return (qbo.get("FullyQualifiedName") or name).replace(":", " ").strip()
	return name


def compatible(qbo, root_type):
	"""
	Whether a QuickBooks account and an ERPNext root type are the same kind.

	Parameters:
		qbo (dict, required): QuickBooks Account (Classification: Asset,
			Liability, Equity, Revenue or Expense).
		root_type (str, required): ERPNext root type of the account.

	Returns:
		bool: True when they match, or when one side is not known.
	"""
	classification = qbo.get("Classification")
	wanted = CLASSIFICATION.get(root_type)
	return not classification or not wanted or classification == wanted


def _same_name_account(company, name, qbo):
	"""
	ERPNext ledger of the company with this account name and the same kind
	as the QuickBooks account, or None.

	Parameters:
		company (str, required): The ERPNext company.
		name (str, required): Account name (without the company abbreviation).
		qbo (dict, required): The QuickBooks Account.

	Returns:
		str: The ERPNext account name, or None.
	"""
	rows = frappe.get_all("Account", filters={"company": company, "account_name": name, "is_group": 0},
		fields=["name", "root_type"])
	return next((row.name for row in rows if compatible(qbo, row.root_type)), None)


def parent_group(ctx, account_type):
	for row in ctx.settings.get("account_type_map") or []:
		if row.qbo_account_type == account_type and row.parent_account:
			return row.parent_account
	if account_type in ("Expense", "Other Expense") and ctx.settings.get("expense_parent_account"):
		return ctx.settings.get("expense_parent_account")
	group = DEFAULTS.get(account_type, (None, None))[0]
	name = group and frappe.db.get_value("Account", {"company": ctx.company, "account_name": group, "is_group": 1})
	if not name:
		frappe.throw(_("No parent group for QuickBooks account type {0}: add it to 'Parent Group per QuickBooks Account Type' "
			"in Quickbooks Setting").format(account_type or "-"))
	return name


# ------------------------------------------------------------ ERPNext -> QBO

# ERPNext account (account_type, root_type) -> QuickBooks AccountType, used when
# an account is created in QuickBooks on demand (journal entries, deductions).
_ROOT_TYPE_QBO = {
	"Asset": "Other Current Asset",
	"Liability": "Other Current Liability",
	"Equity": "Equity",
	"Income": "Income",
	"Expense": "Expense",
}
_ACCOUNT_TYPE_QBO = {
	"Bank": "Bank",
	"Cash": "Bank",
	"Receivable": "Accounts Receivable",
	"Payable": "Accounts Payable",
	"Tax": "Other Current Liability",
	"Fixed Asset": "Fixed Asset",
	"Accumulated Depreciation": "Fixed Asset",
	"Cost of Goods Sold": "Cost of Goods Sold",
	"Stock": "Other Current Asset",
	"Income Account": "Income",
	"Expense Account": "Expense",
	"Depreciation": "Expense",
}
# QuickBooks needs an AccountSubType on create for some types
_DEFAULT_SUBTYPE = {
	"Bank": "Checking",
	"Credit Card": "CreditCard",
	"Accounts Receivable": "AccountsReceivable",
	"Accounts Payable": "AccountsPayable",
	"Other Current Asset": "OtherCurrentAssets",
	"Other Current Liability": "OtherCurrentLiabilities",
	"Fixed Asset": "OtherFixedAssets",
	"Equity": "OwnersEquity",
	"Income": "OtherPrimaryIncome",
	"Other Income": "OtherMiscellaneousIncome",
	"Cost of Goods Sold": "SuppliesMaterialsCogs",
	"Expense": "OtherMiscellaneousServiceCost",
	"Other Expense": "OtherMiscellaneousExpense",
}


def _q(api, sql):
	return api.make_request("query", params={"query": sql, "minorversion": MINOR_VERSION}).get("QueryResponse", {})


def _quote(value):
	return str(value).replace("\\", "\\\\").replace("'", "\\'")


def qbo_account_for(api, settings, account, create=False):
	"""QuickBooks account (dict with Id, Name, AccountType) for an ERPNext
	account, in this order:

	1. the "Account Links" row in Quickbooks Setting;
	2. the Entity Map (an earlier match or creation);
	3. an active QuickBooks account with the same name (account_name), in a
	   compatible currency; saved as an Account Link and in the Entity Map;
	4. an ERPNext Cash account → QuickBooks "Undeposited Funds" (decision Q1:
	   it is where QuickBooks itself keeps received payments);
	5. create=True: a new QuickBooks account (type from the ERPNext account);
	6. else frappe.throw with the fix to make (a Missing Mapping Sync Issue).
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	cache = api.__dict__.setdefault("_qbo_account_for", {})
	if account in cache:
		return cache[account]
	acc = frappe.get_cached_doc("Account", account)
	found = None
	for row in settings.get("account_links") or []:
		if row.erpnext_account == account and row.qbo_account_id:
			found = _qbo_account_by_id(api, row.qbo_account_id)
			break
	if not found:
		mapped = frappe.db.get_value(qb_entity_map.DOCTYPE, {"reference_doctype": "Account", "reference_name": account,
			"qbo_entity": "Account", "status": "Linked"}, "qbo_id")
		if mapped:
			found = _qbo_account_by_id(api, mapped)
	if not found:
		found = _qbo_account_by_name(api, acc)
		if found:
			_remember(settings, account, found, origin="QuickBooks")
	if not found and acc.account_type in ("Receivable", "Payable"):
		found = _qbo_party_account(api, acc)
		if found:
			_remember(settings, account, found, origin="QuickBooks")
	if not found and acc.account_type == "Cash":
		rows = _q(api, "SELECT * FROM Account WHERE AccountSubType = 'UndepositedFunds' AND Active = true").get("Account", [])
		if rows:
			found = rows[0]
			_remember(settings, account, found, origin="QuickBooks")
	if not found and create:
		found = create_qbo_account(api, acc)
		_remember(settings, account, found, origin="ERPNext")
	if not found:
		frappe.throw(_("No QuickBooks account for ERPNext account {0}: link it in Quickbooks Setting → Account Links "
			"(missing mapping)").format(account))
	cache[account] = found
	return found


def find_qbo_account(api, settings, account):
	"""
	The QuickBooks account of an ERPNext account, read only: the Account
	Link, the Entity Map, then the same name of the same kind. Unlike
	qbo_account_for it saves nothing and creates nothing (for dry runs).

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		settings (Document, required): Quickbooks Setting.
		account (str, required): The ERPNext account.

	Returns:
		dict: The QuickBooks Account, or None.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	qbo_id = next((str(row.qbo_account_id) for row in settings.get("account_links") or []
		if row.erpnext_account == account and row.qbo_account_id), None)
	qbo_id = qbo_id or frappe.db.get_value(qb_entity_map.DOCTYPE, {"reference_doctype": "Account",
		"reference_name": account, "qbo_entity": "Account", "status": "Linked"}, "qbo_id")
	if qbo_id:
		found = _qbo_account_by_id(api, qbo_id)
		if found:
			return found
	return _qbo_account_by_name(api, frappe.get_cached_doc("Account", account))


def _qbo_account_by_id(api, qbo_id):
	return api.make_request(f"account/{qbo_id}", params={"minorversion": MINOR_VERSION}).get("Account") or None


def _qbo_account_by_name(api, acc):
	"""
	Active QuickBooks account with the ERPNext account's name, in its
	currency and of the same kind (Classification). A top-level account
	comes before a sub-account with the same short name.

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		acc (Document, required): The ERPNext Account.

	Returns:
		dict: The QuickBooks Account, or None.
	"""
	rows = _q(api, f"SELECT * FROM Account WHERE Name = '{_quote(acc.account_name)}' AND Active = true").get("Account", [])
	home = frappe.get_cached_value("Company", acc.company, "default_currency")
	currency = acc.account_currency or home
	rows = [row for row in rows if ((row.get("CurrencyRef") or {}).get("value") or home) == currency
		and compatible(row, acc.root_type)]
	# a top-level account before a sub-account with the same short name
	rows.sort(key=lambda row: bool(row.get("SubAccount")))
	return rows[0] if rows else None


def _remember(settings, account, qbo, origin):
	"""Account Link row + Entity Map row, so the next lookup is direct."""
	from quickbooks_connector.core import entity_map as qb_entity_map

	qb_entity_map.record("Account", account, "Account", {"Id": qbo["Id"], "SyncToken": qbo.get("SyncToken")},
		"Push", origin=origin)
	if getattr(settings, "name", None) and frappe.db.exists("Quickbooks Setting", settings.name):
		if not frappe.db.exists("QuickBooks Account Link", {"parent": settings.name, "erpnext_account": account}):
			doc = frappe.get_doc("Quickbooks Setting", settings.name)
			doc.append("account_links", {"erpnext_account": account, "qbo_account_id": str(qbo["Id"]),
				"qbo_account_name": qbo.get("Name"), "qbo_account_type": qbo.get("AccountType")})
			doc.flags.ignore_permissions = True
			doc.flags.ignore_mandatory = True
			doc.save()


def qbo_account_type_for(acc):
	"""QuickBooks AccountType for an ERPNext account: the Account Type Map in
	reverse (parent group), then the account type, then the root type."""
	from quickbooks_connector.core.settings import get_settings

	parent = acc.parent_account
	for row in get_settings().get("account_type_map") or []:
		if row.parent_account and row.parent_account == parent:
			return row.qbo_account_type
	if acc.account_type in _ACCOUNT_TYPE_QBO:
		if acc.account_type == "Bank" and frappe.db.get_value("Account", parent, "account_name") == "Current Liabilities":
			return "Credit Card"
		return _ACCOUNT_TYPE_QBO[acc.account_type]
	if acc.root_type == "Income" and "indirect" in (frappe.db.get_value("Account", parent, "account_name") or "").lower():
		return "Other Income"
	return _ROOT_TYPE_QBO.get(acc.root_type, "Other Current Asset")


def create_qbo_account(api, acc):
	from quickbooks_connector.masters import ensure as qb_masters

	account_type = qbo_account_type_for(acc)
	payload = {"Name": qb_masters.qb_name(acc.account_name), "AccountType": account_type,
		"AccountSubType": _DEFAULT_SUBTYPE.get(account_type)}
	home = frappe.get_cached_value("Company", acc.company, "default_currency")
	if acc.account_currency and acc.account_currency != home:
		payload["CurrencyRef"] = {"value": acc.account_currency}
	if acc.account_number:
		payload["AcctNum"] = str(acc.account_number)[:20]
	created = api.make_request("account", method="POST", data={k: v for k, v in payload.items() if v},
		params={"minorversion": MINOR_VERSION}).get("Account")
	frappe.get_doc("Account", acc.name).add_comment("Comment", _("Created in QuickBooks as {0} account {1} (Id {2}).").format(
		account_type, created.get("Name"), created.get("Id")))
	return created


# PaymentMethod names that differ between ERPNext and QuickBooks
_PAYMENT_METHOD_ALIASES = {"cheque": "check"}


def payment_method_for(api, mode_of_payment):
	"""QuickBooks PaymentMethod id for an ERPNext Mode of Payment, by name;
	None when QuickBooks has no such method (the field is optional)."""
	if not mode_of_payment:
		return None
	cache = api.__dict__.setdefault("_qbo_payment_methods", None)
	if cache is None:
		cache = {m["Name"].strip().lower(): str(m["Id"])
			for m in _q(api, "SELECT * FROM PaymentMethod").get("PaymentMethod", []) if m.get("Name")}
		api.__dict__["_qbo_payment_methods"] = cache
	key = mode_of_payment.strip().lower()
	return cache.get(key) or cache.get(_PAYMENT_METHOD_ALIASES.get(key, ""))


def _qbo_party_account(api, acc):
	"""The QuickBooks A/R or A/P account in the ERPNext account's currency
	(QuickBooks keeps one per currency, e.g. "Accounts Receivable (A/R) - EUR")."""
	qbo_type = "Accounts Receivable" if acc.account_type == "Receivable" else "Accounts Payable"
	home = frappe.get_cached_value("Company", acc.company, "default_currency")
	currency = acc.account_currency or home
	rows = _q(api, f"SELECT * FROM Account WHERE AccountType = '{qbo_type}' AND Active = true").get("Account", [])
	rows = [r for r in rows if ((r.get("CurrencyRef") or {}).get("value") or home) == currency]
	rows.sort(key=lambda r: (r.get("SubAccount") is True, int(r["Id"]) if str(r["Id"]).isdigit() else 0))
	return rows[0] if rows else None
