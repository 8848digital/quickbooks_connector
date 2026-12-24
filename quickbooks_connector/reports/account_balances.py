"""Read-only account check: bank, cash and card balances, QuickBooks vs ERPNext.

Part of reconcile.run. For every QuickBooks Bank and Credit Card account and
Undeposited Funds, the QuickBooks CurrentBalance (in the account currency)
is compared with the ERPNext GL balance of the linked account (Account Links
in the settings, then the Entity Map, then the same name). Both use the same
sign: QuickBooks shows a card debt as a negative balance, as the ERPNext GL
(debit minus credit) does.

Nothing is written.
"""

import frappe
from frappe.utils import flt

from quickbooks_connector.core.constants import MINOR_VERSION

TOLERANCE = 0.01


def compare_accounts(api, company, settings):
	"""
	Print the account check and return its summary.

	Parameters:
		api (QuickBooksAPI, required): The API client.
		company (str, required): The ERPNext company.
		settings (Document, required): Quickbooks Setting.

	Returns:
		dict: {"match": int, "mismatch": int, "rows": list}.
	"""
	accounts = money_accounts(api)
	print("=== Accounts (QuickBooks balance vs ERPNext GL, account currency)")
	print(f"{'':2}{'QuickBooks account':<34} {'ERPNext account':<30} {'Ccy':<4} {'QuickBooks':>11} {'ERPNext':>11} {'Diff':>9}")
	summary = {"match": 0, "mismatch": 0, "rows": []}
	for account in accounts:
		row = account_row(account, company, settings)
		summary["rows"].append(row)
		summary["match" if row["ok"] else "mismatch"] += 1
		print(f"{'✓' if row['ok'] else '✗':<2}{row['qbo_name'][:34]:<34} {(row['erp_account'] or '(not linked)')[:30]:<30} "
			f"{row['currency']:<4} {row['qbo']:>11.2f} {row['erp']:>11.2f} {row['diff']:>9.2f}")
	print()
	return summary


def money_accounts(api):
	"""
	QuickBooks Bank and Credit Card accounts and Undeposited Funds (active).

	Parameters:
		api (QuickBooksAPI, required): The API client.

	Returns:
		list: QuickBooks Account records.
	"""
	query = ("select * from Account where AccountType in ('Bank', 'Credit Card', 'Other Current Asset') "
		"and Active = true maxresults 1000")
	rows = api.make_request("query", params={"query": query, "minorversion": MINOR_VERSION}).get("QueryResponse", {}).get("Account", [])
	return [a for a in rows if a.get("AccountType") != "Other Current Asset" or a.get("AccountSubType") == "UndepositedFunds"]


def account_row(account, company, settings):
	"""
	One line of the account check.

	Parameters:
		account (dict, required): The QuickBooks Account.
		company (str, required): The ERPNext company.
		settings (Document, required): Quickbooks Setting.

	Returns:
		dict: qbo_name, erp_account, currency, qbo, erp, diff, ok.
	"""
	from quickbooks_connector.payments import accounts as qb_payment_accounts

	currency = (account.get("CurrencyRef") or {}).get("value") or frappe.get_cached_value("Company", company, "default_currency")
	ref = {"value": account["Id"], "name": account.get("FullyQualifiedName") or account.get("Name")}
	erp_account = qb_payment_accounts.linked_account(settings, company, ref, currency)
	qbo = flt(account.get("CurrentBalance"), 2)
	erp = flt(gl_balance(erp_account, company), 2) if erp_account else 0.0
	diff = flt(qbo - erp, 2)
	return {"qbo_id": account["Id"], "qbo_name": ref["name"], "erp_account": erp_account, "currency": currency,
		"qbo": qbo, "erp": erp, "diff": diff, "ok": bool(erp_account) and abs(diff) <= TOLERANCE}


def gl_balance(account, company):
	"""
	Debit minus credit of an account in its own currency, submitted entries only.

	Parameters:
		account (str, required): The ERPNext account.
		company (str, required): The company.

	Returns:
		float
	"""
	row = frappe.db.sql("""select sum(debit_in_account_currency) - sum(credit_in_account_currency)
		from `tabGL Entry` where account = %s and company = %s and is_cancelled = 0""", (account, company))
	return flt(row[0][0]) if row else 0.0
