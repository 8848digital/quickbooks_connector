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
4. else a new ERPNext account for the QuickBooks account (qb_accounts.ensure_account:
   QuickBooks name and currency, parent group from the Account Type Map; Bank ->
   Bank, Credit Card -> Bank ledger under Current Liabilities, Undeposited Funds ->
   Cash), linked in the Entity Map;
5. only when that fails: the "Fallback account for pulled payments" setting, and a
   "Missing Mapping" Sync Issue (Partial) that names the QuickBooks account. Never a
   silent fallback.

The account must be a ledger of the company, of type Bank or Cash, in the
company currency or the payment currency. Example: Payment 645 deposited to
Checking (35) -> "Checking - UTC", not "Cash - UTC".
"""

import frappe
from frappe import _

from quickbooks_connector.qb_constants import MINOR_VERSION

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


def payment_account(ctx, company, record, currency):
	"""
	ERPNext account for the money side of a pulled payment: the linked
	account, else one created for the QuickBooks account (and linked in the
	Entity Map). Only when that fails: the "Fallback account for pulled
	payments" setting, with a "Missing Mapping" Sync Issue naming the
	QuickBooks account. Never a silent fallback.

	Parameters:
		ctx (PullContext, required): The running pull (api, settings, partial()).
		company (str, required): The ERPNext company.
		record (dict, required): QuickBooks Payment or BillPayment.
		currency (str, required): The payment currency.

	Returns:
		str: The ERPNext account. Throws when the fallback is needed and not set.
	"""
	found = resolve(ctx, company, record, currency)
	if found.source != "fallback":
		return found.account
	fallback = ctx.settings.get("pulled_payment_fallback_account")
	message = _("QuickBooks account {0} of {1} {2} has no usable ERPNext account and none could be created ({3}). "
		"The fallback account {4} was used. Link the account in Quickbooks Setting > Account Links, then amend "
		"the Payment Entry.").format(found.label, record.get("_entity") or "payment", record.get("Id"), found.error,
		fallback or "-")
	if not fallback:
		frappe.throw(message)
	from quickbooks_connector.qb_pull import SPECS

	ctx.partial(SPECS[record.get("_entity") or "Payment"], record, None, message, "Missing Mapping")
	return fallback


def resolve(ctx, company, record, currency, create=True):
	"""
	Find the ERPNext money account of a pulled payment.

	Parameters:
		ctx (PullContext, required): The running pull.
		company (str, required): The ERPNext company.
		record (dict, required): QuickBooks Payment or BillPayment.
		currency (str, required): The payment currency.
		create (bool, optional): False for a dry run: report what would be created.

	Returns:
		frappe._dict: source ("linked", "created", "create", "fallback"),
		account, label (the QuickBooks account), qbo (its QuickBooks data,
		for "create"), error (for "fallback").
	"""
	ref = money_account_ref(record) or undeposited_ref(ctx)
	if not ref:
		return frappe._dict(source="fallback", label=_("Undeposited Funds"), error=_("not found in QuickBooks"))
	label = ref.get("name") or f"id {ref.get('value')}"
	linked = linked_account(ctx.settings, company, ref, currency)
	if linked:
		return frappe._dict(source="linked", account=linked, label=label)
	try:
		from quickbooks_connector import qb_accounts

		qbo = qb_accounts.qbo_account(ctx, str(ref["value"]))
		label = qbo.get("Name") or label
		if not create:
			return frappe._dict(source="create", label=label, qbo=qbo, ref={"value": str(ref["value"]), "name": label},
				account=f"{qbo.get('Name')} (new, {qbo.get('AccountType')})")
		account = create_account(ctx, company, ref, currency)
		return frappe._dict(source="created", account=account, label=label)
	except Exception as e:
		frappe.clear_messages()
		return frappe._dict(source="fallback", label=label, error=str(e)[:200])


def create_account(ctx, company, ref, currency):
	"""
	Create (or reuse by name) the ERPNext account of a QuickBooks bank / card /
	Undeposited Funds account, check that a payment can use it, and link it.

	Parameters:
		ctx (PullContext, required): The running pull.
		company (str, required): The ERPNext company.
		ref (dict, required): QuickBooks AccountRef.
		currency (str, required): The payment currency.

	Returns:
		str: The account. Raises when it can't take this payment.
	"""
	from quickbooks_connector import qb_accounts, qb_entity_map

	account = qb_accounts.ensure_account(ctx, ref)
	if not __usable(account, company, currency):
		raise frappe.ValidationError(_("ERPNext account {0} is not a Bank or Cash ledger in {1} or the payment currency").format(
			account, company))
	qb_entity_map.record("Account", account, "Account", str(ref["value"]), "Pull", origin="QuickBooks")
	return account


def undeposited_ref(ctx):
	"""
	AccountRef of QuickBooks Undeposited Funds: where a payment with no
	deposit account goes in QuickBooks.

	Parameters:
		ctx (PullContext, required): The running pull.

	Returns:
		dict | None: {"value": id, "name": name}.
	"""
	cache = ctx.__dict__.setdefault("_undeposited_ref", [])
	if not cache:
		rows = ctx.api.make_request("query", params={"minorversion": MINOR_VERSION,
			"query": "select Id, Name from Account where AccountSubType = 'UndepositedFunds'"}).get("QueryResponse", {}).get("Account", [])
		cache.append({"value": str(rows[0]["Id"]), "name": rows[0]["Name"]} if rows else None)
	return cache[0]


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
