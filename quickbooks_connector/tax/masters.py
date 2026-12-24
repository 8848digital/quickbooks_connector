# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""QuickBooks tax masters → ERPNext (one way).

QuickBooks keeps sales tax in three lists:

| QuickBooks | What it is                               | ERPNext                                  |
|------------|------------------------------------------|------------------------------------------|
| TaxAgency  | who collects the tax (a state, a city)   | named in the tax row description        |
| TaxRate    | one rate of one agency ("California      | a Tax account under the tax parent group |
|            | State", 6.25%)                           | (Entity Map TaxRate → Account)          |
| TaxCode    | the rates charged together ("CA-Contra   | Sales / Purchase Taxes and Charges       |
|            | Costa-Alameda-Oakland")                  | Template "QBO - <TaxCode>"               |

pull() creates and updates these records. It never deletes one: an inactive
TaxCode disables its template. It never renames an account or a template:
a renamed TaxCode makes a new template, and the old one stays.

The tax accounts are the ones the invoice pull uses (qb_pull
ensure_tax_account). A TaxRate is linked, in this order, to:
1. the account the Entity Map links to it;
2. an account with the rate's name ("California State");
3. an account the invoice pull made for a state ("AZ - Tucson City");
4. a new account with the rate's name.
The invoice pull looks in the Entity Map too, so the two never make two
accounts for one rate.

Rates of type ZERO_RATE ("NO TAX SALES") get no account, and a TaxCode
without rates (TAX, NON, CustomSalesTax on Automated Sales Tax companies)
gets no template. Both are listed as skipped.

Runs with the scheduled pull (at most once an hour) and from the button
"Sync Tax Masters" (a background job; a realtime alert shows the result).
Works the same with Automated Sales Tax on and off: it reads the lists,
it never calculates tax.
"""

import frappe
from frappe import _
from frappe.utils import flt

from quickbooks_connector.core.constants import MINOR_VERSION

ENTITY_RATE = "TaxRate"
TEMPLATE_PREFIX = "QBO - "
ZERO_RATE = "ZERO_RATE"
THROTTLE_KEY = "quickbooks_tax_masters_pulled"
THROTTLE_SECONDS = 3600
DONE_EVENT = "quickbooks_tax_masters_done"
# a state prefix the invoice pull puts before a rate name: "AZ - Tucson City"
STATE_PREFIX_MAX = 3

# rate list on the TaxCode → template doctype and its fixed row values
KINDS = (
	("SalesTaxRateList", "Sales Taxes and Charges Template", {}),
	("PurchaseTaxRateList", "Purchase Taxes and Charges Template", {"category": "Total", "add_deduct_tax": "Add"}),
)
# TaxRateDetail.TaxTypeApplicable → ERPNext charge type
ON_AMOUNT = "TaxOnAmount"
ROW_FIELDS = ("charge_type", "row_id", "account_head", "rate", "description")


# ---------------------------------------------------------------- entry points


@frappe.whitelist()
def start_sync():
	"""
	Button "Sync Tax Masters" on Quickbooks Setting: pull the tax masters in
	a background job. A realtime event tells the user the result.

	Endpoint: /api/method/quickbooks_connector.tax.masters.start_sync
	Method: POST
	Parameters: none.

	Returns:
		dict: {"queued": True}
	"""
	from quickbooks_connector.core.settings import get_settings

	frappe.only_for(("System Manager", "Accounts Manager"))
	if not get_settings().is_connected:
		frappe.throw(_("Not connected to QuickBooks"))
	frappe.enqueue("quickbooks_connector.tax.masters.run_job", queue="long", timeout=1800,
		job_id="quickbooks_tax_masters", deduplicate=True, user=frappe.session.user)
	return {"queued": True}


def run_job(user=None):
	"""
	Background job of the button: pull, log, commit, tell the user.

	Parameters:
		user (str, optional): Who pressed the button; gets the realtime event.

	Returns:
		dict: The pull summary (see pull).
	"""
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings
	from quickbooks_connector.core.sync_log import log_action

	try:
		summary = pull(QuickBooksAPI(), get_settings())
		frappe.db.commit()
		log_action("QuickBooks Tax Masters Pull", summary, status="Success", entity_type="Tax")
	except Exception as e:
		frappe.db.rollback()
		summary = {"error": str(e)[:500]}
		log_action("QuickBooks Tax Masters Pull failed", {"error": str(e), "traceback": frappe.get_traceback()},
			status="Failed", entity_type="Tax")
	frappe.db.commit()
	if user:
		frappe.publish_realtime(DONE_EVENT, counts(summary), user=user)
	return summary


def pull_with_pull(ctx):
	"""
	Step of the scheduled pull: pull the tax masters when the last run is
	more than an hour ago. A failure is logged and never stops the pull.

	Parameters:
		ctx (PullContext, required): The running pull (api, settings).

	Returns:
		dict | None: The summary, or None when skipped or failed.
	"""
	from quickbooks_connector.core.sync_log import log_action

	cache = frappe.cache()
	if cache.get_value(THROTTLE_KEY, expires=True):  # expires: a miss is not kept in the local cache
		return None
	try:
		summary = pull(ctx.api, ctx.settings)
		frappe.db.commit()
	except Exception as e:
		frappe.db.rollback()
		log_action("QuickBooks tax masters pull failed", {"error": str(e)}, status="Failed", entity_type="Tax")
		frappe.db.commit()
		return None
	cache.set_value(THROTTLE_KEY, 1, expires_in_sec=THROTTLE_SECONDS)
	if summary_changed(summary):
		log_action("QuickBooks Tax Masters Pull", summary, status="Success", entity_type="Tax")
		frappe.db.commit()
	return summary


# ---------------------------------------------------------------- the pull


def pull(api, settings):
	"""
	Read TaxAgency, TaxRate and TaxCode from QuickBooks and create or update
	the tax accounts and the tax templates of the settings' company.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		settings (Document, required): Quickbooks Setting.

	Returns:
		dict: Lists of names: accounts_created, accounts_linked,
		accounts_updated, templates_created, templates_updated, skipped.
	"""
	company = settings.company
	if not company:
		frappe.throw(_("Set the Company in Quickbooks Setting"))
	summary = {key: [] for key in ("accounts_created", "accounts_linked", "accounts_updated",
		"templates_created", "templates_updated", "skipped")}
	agencies = {a["Id"]: a.get("DisplayName") for a in query_all(api, "TaxAgency")}
	rates = {r["Id"]: r for r in query_all(api, "TaxRate")}
	accounts = {}
	for rate_id, rate in rates.items():
		if rate.get("SpecialTaxType") == ZERO_RATE:
			summary["skipped"].append(_("Tax rate {0}: zero rate").format(rate.get("Name")))
			continue
		accounts[rate_id] = rate_account(settings, rate, summary)
	for code in query_all(api, "TaxCode"):
		made = False
		for list_field, doctype, fixed in KINDS:
			rows = template_rows(code, list_field, rates, accounts, agencies, fixed)
			if rows:
				upsert_template(doctype, company, code, rows, summary)
				made = True
		if not made:
			summary["skipped"].append(_("Tax code {0}: no tax rate with an account").format(code.get("Name")))
	return summary


def query_all(api, entity):
	"""
	Every record of a QuickBooks list entity, 1000 a page.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		entity (str, required): TaxAgency, TaxRate or TaxCode.

	Returns:
		list: The records.
	"""
	records, start = [], 1
	while True:
		response = api.make_request("query", params={
			"query": f"SELECT * FROM {entity} STARTPOSITION {start} MAXRESULTS 1000", "minorversion": MINOR_VERSION})
		page = (response or {}).get("QueryResponse", {}).get(entity, [])
		records.extend(page)
		if len(page) < 1000:
			return records
		start += 1000


# ---------------------------------------------------------------- tax accounts


def tax_parent(settings, company):
	"""
	Group account for new tax accounts: the setting "Parent Group for Pulled
	Tax Accounts", else the company's "Duties and Taxes".

	Parameters:
		settings (Document, required): Quickbooks Setting.
		company (str, required): ERPNext company.

	Returns:
		str: The group account. Raises when there is none.
	"""
	parent = settings.get("tax_parent_account") or frappe.db.get_value(
		"Account", {"company": company, "is_group": 1, "account_name": "Duties and Taxes"})
	if not parent:
		frappe.throw(_("Set 'Parent Group for Pulled Tax Accounts' in Quickbooks Setting"))
	return parent


def create_tax_account(company, account_name, percent, parent):
	"""
	A new Tax account.

	Parameters:
		company (str, required): ERPNext company.
		account_name (str, required): Account name without the company abbreviation.
		percent (float, optional): Default tax rate of the account.
		parent (str, required): Group account.

	Returns:
		str: The account name.
	"""
	account = frappe.get_doc({
		"doctype": "Account",
		"account_name": account_name[:120],
		"parent_account": parent,
		"company": company,
		"account_type": "Tax",
		"tax_rate": flt(percent),
	})
	account.flags.ignore_permissions = True
	account.insert()
	return account.name


def mapped_account(rate_id, company):
	"""
	The account the Entity Map links to a QuickBooks TaxRate, when it still
	exists in this company.

	Parameters:
		rate_id (str, optional): QuickBooks TaxRate id.
		company (str, required): ERPNext company.

	Returns:
		str | None: The account name.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	if not rate_id:
		return None
	row = qb_entity_map.get(ENTITY_RATE, rate_id)
	if not row or row.reference_doctype != "Account":
		return None
	return frappe.db.get_value("Account", {"name": row.reference_name, "company": company, "is_group": 0})


def link_rate(rate_id, account, origin="QuickBooks"):
	"""
	Record the TaxRate → Account link in the Entity Map.

	Parameters:
		rate_id (str, optional): QuickBooks TaxRate id.
		account (str, required): ERPNext account.
		origin (str, optional): Who made the account.

	Returns:
		None
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	if rate_id:
		qb_entity_map.record("Account", account, ENTITY_RATE, str(rate_id), "Pull", origin=origin)


def existing_account(company, rate_name):
	"""
	An account the invoice pull made for this rate: the rate's name, else
	"<state> - <rate name>" (the oldest one when there are several).

	Parameters:
		company (str, required): ERPNext company.
		rate_name (str, required): QuickBooks TaxRate name.

	Returns:
		str | None: The account name.
	"""
	base = {"company": company, "is_group": 0}
	exact = frappe.db.get_value("Account", {**base, "account_name": rate_name[:120]})
	if exact:
		return exact
	suffix = f" - {rate_name}"
	for row in frappe.get_all("Account", filters={**base, "account_name": ["like", f"%{suffix}"[:140]]},
			fields=["name", "account_name"], order_by="creation asc"):
		prefix = row.account_name[: -len(suffix)]
		if row.account_name.endswith(suffix) and 0 < len(prefix) <= STATE_PREFIX_MAX:
			return row.name
	return None


def rate_account(settings, rate, summary):
	"""
	The tax account of one QuickBooks TaxRate: found, linked or created, and
	its default rate brought up to date.

	Parameters:
		settings (Document, required): Quickbooks Setting.
		rate (dict, required): The QuickBooks TaxRate.
		summary (dict, required): The pull summary, extended here.

	Returns:
		str: The account name.
	"""
	company, rate_id, name = settings.company, str(rate["Id"]), rate.get("Name") or f"Tax rate {rate['Id']}"
	percent = flt(rate.get("RateValue"))
	account = mapped_account(rate_id, company)
	if not account:
		account = existing_account(company, name)
		if account:
			summary["accounts_linked"].append(account)
		else:
			account = create_tax_account(company, name, percent, tax_parent(settings, company))
			summary["accounts_created"].append(account)
		link_rate(rate_id, account)
	if flt(frappe.db.get_value("Account", account, "tax_rate")) != percent:
		frappe.db.set_value("Account", account, "tax_rate", percent)
		if account not in summary["accounts_created"]:
			summary["accounts_updated"].append(account)
	return account


# ---------------------------------------------------------------- templates


def template_rows(code, list_field, rates, accounts, agencies, fixed):
	"""
	Tax rows of one template from a TaxCode's rate list, in TaxOrder.

	Parameters:
		code (dict, required): The QuickBooks TaxCode.
		list_field (str, required): SalesTaxRateList or PurchaseTaxRateList.
		rates (dict, required): TaxRate id → TaxRate.
		accounts (dict, required): TaxRate id → ERPNext account.
		agencies (dict, required): TaxAgency id → name.
		fixed (dict, required): Values every row of this doctype gets.

	Returns:
		list: Row dicts; empty when the list has no rate with an account.
	"""
	details = (code.get(list_field) or {}).get("TaxRateDetail") or []
	rows = []
	for detail in sorted(details, key=lambda d: d.get("TaxOrder") or 0):
		rate_id = str((detail.get("TaxRateRef") or {}).get("value") or "")
		if rate_id not in accounts:
			continue
		rate = rates[rate_id]
		agency = agencies.get((rate.get("AgencyRef") or {}).get("value"))
		on_tax = detail.get("TaxTypeApplicable") not in (None, ON_AMOUNT) and rows
		row = {
			"charge_type": "On Previous Row Total" if on_tax else "On Net Total",
			"row_id": str(len(rows)) if on_tax else None,
			"account_head": accounts[rate_id],
			"rate": flt(rate.get("RateValue")),
			"description": f"{rate.get('Name')} ({agency})" if agency else rate.get("Name"),
		}
		row.update(fixed)
		rows.append(row)
	return rows


def template_title(code):
	"""
	Title of the template of a TaxCode.

	Parameters:
		code (dict, required): The QuickBooks TaxCode.

	Returns:
		str: "QBO - <TaxCode name>".
	"""
	return f"{TEMPLATE_PREFIX}{code.get('Name') or code.get('Id')}"[:140]


def upsert_template(doctype, company, code, rows, summary):
	"""
	Create the template of a TaxCode, or update its rows and its disabled
	flag when they differ from QuickBooks.

	Parameters:
		doctype (str, required): Sales or Purchase Taxes and Charges Template.
		company (str, required): ERPNext company.
		code (dict, required): The QuickBooks TaxCode.
		rows (list, required): The rows from template_rows.
		summary (dict, required): The pull summary, extended here.

	Returns:
		str: The template name.
	"""
	title = template_title(code)
	disabled = 0 if code.get("Active", True) else 1
	name = frappe.db.get_value(doctype, {"title": title, "company": company})
	if not name:
		doc = frappe.get_doc({"doctype": doctype, "title": title, "company": company, "disabled": disabled})
		for row in rows:
			doc.append("taxes", row)
		doc.flags.ignore_permissions = True
		doc.insert()
		summary["templates_created"].append(doc.name)
		return doc.name
	doc = frappe.get_doc(doctype, name)
	if same_rows(doc.taxes, rows) and int(doc.disabled or 0) == disabled:
		return name
	doc.set("taxes", [])
	for row in rows:
		doc.append("taxes", row)
	doc.disabled = disabled
	doc.flags.ignore_permissions = True
	doc.save()
	summary["templates_updated"].append(name)
	return name


def same_rows(current, rows):
	"""
	True when a template's tax rows already match the QuickBooks rows.

	Parameters:
		current (list, required): The template's tax rows.
		rows (list, required): The rows from template_rows.

	Returns:
		bool
	"""
	if len(current) != len(rows):
		return False
	for have, want in zip(current, rows):
		for field in ROW_FIELDS:
			a, b = have.get(field), want.get(field)
			if field == "rate":
				if flt(a) != flt(b):
					return False
			elif (a or None) != (b or None):
				return False
	return True


# ---------------------------------------------------------------- results


def summary_changed(summary):
	"""
	True when the pull created, linked or updated anything.

	Parameters:
		summary (dict, required): The pull summary.

	Returns:
		bool
	"""
	return any(summary.get(key) for key in ("accounts_created", "accounts_linked", "accounts_updated",
		"templates_created", "templates_updated"))


def counts(summary):
	"""
	The summary for the realtime alert: a count per list, and the error.

	Parameters:
		summary (dict, required): The pull summary or {"error": ...}.

	Returns:
		dict
	"""
	if summary.get("error"):
		return {"error": summary["error"]}
	return {key: len(value) for key, value in summary.items()}
