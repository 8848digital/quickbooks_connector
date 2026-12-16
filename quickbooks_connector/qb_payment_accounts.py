"""The ERPNext bank / cash / card account of a payment pulled from QuickBooks.

QuickBooks keeps the money account on the payment:

| QuickBooks record              | field                              |
|--------------------------------|------------------------------------|
| Payment                        | DepositToAccountRef (none: Undeposited Funds) |
| BillPayment, PayType Check     | CheckPayment.BankAccountRef        |
| BillPayment, PayType CreditCard| CreditCardPayment.CCAccountRef     |

The ERPNext account is found in this order (the reverse of
qb_accounts.qbo_account_for):

1. a "QuickBooks Account Link" row in Quickbooks Setting with that QuickBooks id;
2. the Entity Map (Account row with that QuickBooks id);
3. a Bank / Cash account of the company with the QuickBooks account's name;
4. else the "Fallback account for pulled payments" setting (gap audit G1: before, always the old "Default Account").

The account must be a ledger of the company, of type Bank or Cash, in the
company currency or the payment currency. Example: Payment 645 deposited to
Checking (35) -> "Checking - UTC", not "Cash - UTC".
"""

import frappe
from frappe import _

MONEY_TYPES = ("Bank", "Cash")


def money_account_ref(record):
	"""
	The QuickBooks AccountRef the payment moves money in or out of.

	Parameters:
		record (dict, required): QuickBooks Payment or BillPayment.

	Returns:
		dict: {"value": id, "name": name}, or None (Payment with no deposit account).
	"""
	return (record.get("DepositToAccountRef") or (record.get("CheckPayment") or {}).get("BankAccountRef")
		or (record.get("CreditCardPayment") or {}).get("CCAccountRef"))


def payment_account(settings, company, record, currency):
	"""
	ERPNext account for the money side of a pulled payment.

	Parameters:
		settings (Document, required): Quickbooks Setting.
		company (str, required): The ERPNext company.
		record (dict, required): QuickBooks Payment or BillPayment.
		currency (str, required): The payment currency.

	Returns:
		str: The ERPNext account. Throws when nothing is linked and no
		"Fallback account for pulled payments" is set.
	"""
	ref = money_account_ref(record)
	linked = linked_account(settings, company, ref, currency) if ref else None
	if linked:
		return linked
	default = settings.get("pulled_payment_fallback_account")
	if not default:
		frappe.throw(_("Set 'Fallback account for pulled payments' (a bank or cash account) in Quickbooks Setting"))
	return default


def linked_account(settings, company, ref, currency):
	"""
	ERPNext Bank / Cash account linked to a QuickBooks account, or None.

	Parameters:
		settings (Document, required): Quickbooks Setting.
		company (str, required): The ERPNext company.
		ref (dict, required): QuickBooks AccountRef.
		currency (str, required): The payment currency.

	Returns:
		str: The ERPNext account name, or None.
	"""
	qbo_id = str(ref.get("value"))
	candidates = [row.erpnext_account for row in settings.get("account_links") or [] if str(row.qbo_account_id) == qbo_id]
	candidates += __mapped(qbo_id)
	if ref.get("name"):
		candidates += frappe.get_all("Account", filters={"company": company, "account_name": ref["name"].split(":")[-1].strip(),
			"is_group": 0}, pluck="name")
	return next((name for name in candidates if __usable(name, company, currency)), None)


def __mapped(qbo_id):
	"""
	ERPNext accounts the Entity Map links to a QuickBooks account id.

	Parameters:
		qbo_id (str, required): QuickBooks account id.

	Returns:
		list: Account names.
	"""
	from quickbooks_connector import qb_entity_map

	row = qb_entity_map.get("Account", qbo_id)
	return [row.reference_name] if row and row.reference_doctype == "Account" and row.status == "Linked" else []


def __usable(account, company, currency):
	"""
	Whether a payment in this currency can use the account.

	Parameters:
		account (str, required): ERPNext account name.
		company (str, required): The ERPNext company.
		currency (str, required): The payment currency.

	Returns:
		bool: True for a Bank / Cash ledger of the company in the company
		currency or the payment currency.
	"""
	values = frappe.get_cached_value("Account", account, ["company", "is_group", "account_type", "account_currency"], as_dict=True)
	if not values or values.company != company or values.is_group or values.account_type not in MONEY_TYPES:
		return False
	home = frappe.get_cached_value("Company", company, "default_currency")
	return (values.account_currency or home) in (home, currency)
