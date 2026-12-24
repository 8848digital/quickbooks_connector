"""Multi-currency between ERPNext and QuickBooks Online.

- party_account: a customer / supplier dealing in another currency needs a
  receivable / payable account in that currency (ERPNext keeps one party
  account per company); it is found or created and set on the party.
- apply_to_payload: CurrencyRef + ExchangeRate on pushed transactions.
- pull_currencies: QuickBooks company currencies enabled in ERPNext, with
  today's QuickBooks exchange rate as a Currency Exchange record.
"""

import frappe
from frappe import _
from frappe.utils import flt, today

from quickbooks_connector.core.constants import MINOR_VERSION

PARTY = {
	"Customer": ("Receivable", "default_receivable_account", "Debtors"),
	"Supplier": ("Payable", "default_payable_account", "Creditors"),
}


def company_currency(company):
	return frappe.get_cached_value("Company", company, "default_currency")


def party_account(party_type, party, company, currency):
	"""The party's receivable / payable account in `currency`, created if
	missing and set on the party for this company."""
	account_type, company_field, label = PARTY[party_type]
	current = frappe.db.get_value("Party Account", {"parenttype": party_type, "parent": party, "company": company}, "account")
	if current and frappe.get_cached_value("Account", current, "account_currency") == currency:
		return current
	account = frappe.db.get_value("Account", {"company": company, "account_type": account_type, "account_currency": currency,
		"is_group": 0, "disabled": 0}, "name")
	if not account:
		default = frappe.get_cached_value("Company", company, company_field)
		parent = frappe.get_cached_value("Account", default, "parent_account")
		doc = frappe.get_doc({"doctype": "Account", "account_name": f"{label} {currency}", "parent_account": parent,
			"company": company, "account_type": account_type, "account_currency": currency})
		doc.flags.ignore_permissions = True
		doc.insert()
		account = doc.name
	party_doc = frappe.get_doc(party_type, party)
	rows = [r for r in party_doc.get("accounts") if r.company == company]
	if rows:
		rows[0].account = account
	else:
		party_doc.append("accounts", {"company": company, "account": account})
	if party_doc.meta.has_field("default_currency") and not party_doc.get("default_currency"):
		party_doc.default_currency = currency
	party_doc.flags.from_quickbooks = True
	party_doc.flags.ignore_permissions = True
	party_doc.save()
	return account


def apply_to_payload(payload, doc):
	"""Pushed Invoice / CreditMemo / Bill / VendorCredit in a foreign currency:
	QuickBooks needs the currency and the rate to the home currency."""
	currency = getattr(doc, "currency", None)
	company = getattr(doc, "company", None)
	if not currency or not company:
		return payload
	try:
		home = company_currency(company)
	except Exception:
		return payload
	if home and currency != home:
		payload["CurrencyRef"] = {"value": currency}
		payload["ExchangeRate"] = flt(getattr(doc, "conversion_rate", 0)) or 1
	return payload


def pull_currencies(ctx):
	"""Enable the QuickBooks company currencies in ERPNext and store today's
	QuickBooks rate to the home currency."""
	rows = ctx.api.make_request("query", params={"query": "SELECT * FROM CompanyCurrency", "minorversion": MINOR_VERSION}) \
		.get("QueryResponse", {}).get("CompanyCurrency", [])
	home = company_currency(ctx.company)
	done = []
	for row in rows:
		code = row.get("Code")
		if not code or code == home or row.get("Active") is False:
			continue
		if frappe.db.exists("Currency", code) and not frappe.db.get_value("Currency", code, "enabled"):
			frappe.db.set_value("Currency", code, "enabled", 1)
		rate = flt(((ctx.api.make_request("exchangerate", params={"sourcecurrencycode": code, "asofdate": today(),
			"minorversion": MINOR_VERSION}) or {}).get("ExchangeRate") or {}).get("Rate"))
		if rate:
			upsert_rate(code, home, rate)
		done.append((code, rate))
	return done


def upsert_rate(from_currency, to_currency, rate, date=None):
	date = date or today()
	name = frappe.db.get_value("Currency Exchange", {"from_currency": from_currency, "to_currency": to_currency, "date": date})
	if name:
		frappe.db.set_value("Currency Exchange", name, "exchange_rate", rate)
		return name
	doc = frappe.get_doc({"doctype": "Currency Exchange", "date": date, "from_currency": from_currency,
		"to_currency": to_currency, "exchange_rate": rate, "for_buying": 1, "for_selling": 1})
	doc.flags.ignore_permissions = True
	doc.insert()
	return doc.name
