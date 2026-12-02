"""ERPNext accounts for QuickBooks accounts used by pulled documents.

ensure_account(ctx, ref): the ERPNext account with the same name in the
company, else one created under the parent group for the QuickBooks
AccountType (settings table "Parent Group per QuickBooks Account Type",
else the standard group below). Currency follows the QuickBooks account.
"""

import frappe
from frappe import _

from quickbooks_connector.qb_constants import MINOR_VERSION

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


def ensure_account(ctx, ref):
	"""ERPNext account name for a QuickBooks AccountRef."""
	qbo = qbo_account(ctx, ref["value"])
	name = (qbo.get("Name") or (ref.get("name") or "").split(":")[-1]).strip()
	existing = frappe.db.get_value("Account", {"company": ctx.company, "account_name": name, "is_group": 0})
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
		"account_type": DEFAULTS.get(account_type, ("", ""))[1],
		**({"account_currency": currency} if currency else {}),
	})
	account.flags.ignore_permissions = True
	account.insert()
	frappe.get_doc("Account", account.name).add_comment("Comment", _("Created by the QuickBooks pull for QuickBooks account {0} ({1}).").format(name, account_type))
	return account.name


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
