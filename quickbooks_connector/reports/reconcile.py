"""Read-only reconciliation of open balances, QuickBooks vs ERPNext.

    bench --site <site> execute quickbooks_connector.reports.reconcile.run

1. Net balance per customer and per vendor, per currency: QuickBooks
   Customer / Vendor Balance against the ERPNext Payment Ledger (open
   invoices and bills minus unapplied payments, advances and credits), with
   the differing open items of each mismatch (reconcile_net.py).
2. Open invoices and bills per customer and per vendor, per currency: the open balance in QuickBooks
(Invoices / Bills with Balance > 0, in the document currency) against the
ERPNext outstanding of submitted Sales / Purchase Invoices (not returns,
outstanding > 0, same company). Every mismatch is broken down by document:

- open in QuickBooks, not open in ERPNext (with why, when ERPNext has it)
- open in ERPNext, not open in QuickBooks (no QuickBooks id, or paid /
  voided / deleted there)
- open in both with a different balance

3. Bank, cash and card accounts: QuickBooks balance against the ERPNext GL
   of the linked account (reconcile_accounts.py).
4. Trial Balance per account, with the likely cause and the documents of
   each difference (reconcile_trial_balance.py).

Nothing is written: QuickBooks is only queried (GET) and ERPNext only read.
The one possible write is the normal access-token refresh.
"""

from collections import defaultdict

import frappe
from frappe.utils import flt

from quickbooks_connector.core.constants import MINOR_VERSION

TOLERANCE = 0.01
SIDES = (
	# label, QuickBooks entity, party ref, ERPNext doctype, party doctype, party field
	("Customers", "Invoice", "CustomerRef", "Sales Invoice", "Customer", "customer"),
	("Vendors", "Bill", "VendorRef", "Purchase Invoice", "Supplier", "supplier"),
)


def run(company=None):
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings

	settings = get_settings()
	company = company or settings.company
	api = QuickBooksAPI()
	home = frappe.get_cached_value("Company", company, "default_currency")
	print(f"Balances, QuickBooks vs ERPNext · company {company} · read-only\n")
	from quickbooks_connector.reports.net_balances import compare_net

	summary = compare_net(api, company, home)
	for label, entity, party_ref, doctype, party_doctype, party_field in SIDES:
		qbo = _qbo_open(api, entity)
		erp = _erp_open(doctype, party_field, company)
		summary[label] = _compare(label, entity, party_ref, doctype, party_doctype, party_field, qbo, erp, home)
	from quickbooks_connector.reports.account_balances import compare_accounts

	summary["Accounts"] = compare_accounts(api, company, settings)
	summary["Trial Balance"] = trial_balance(api, company, settings)
	print("\nSummary: " + " · ".join(f"{k}: {v['match']} match, {v['mismatch']} mismatch" for k, v in summary.items()))
	return summary


def trial_balance(api, company, settings):
	"""
	Section 4: Trial Balance per account, QuickBooks vs ERPNext, with causes
	and documents (reconcile_trial_balance). A failure is printed; the other
	sections still count.

	Parameters:
		api (QuickBooksAPI, required): The API client.
		company (str, required): The ERPNext company.
		settings (Document, required): Quickbooks Setting.

	Returns:
		dict: {"match": int, "mismatch": int, "rows": list}.
	"""
	from quickbooks_connector.reports import trial_balance as reconcile_trial_balance

	try:
		result = reconcile_trial_balance.check(company, api=api, settings=settings)
	except Exception as e:
		print(f"=== Trial Balance: not checked ({e})\n")
		return {"match": 0, "mismatch": 1, "rows": []}
	reconcile_trial_balance.print_result(result)
	return {"match": result["match"], "mismatch": result["mismatch"], "rows": result["rows"]}


# ------------------------------------------------------------- data


def _qbo_open(api, entity):
	"""QuickBooks documents with Balance > 0, all pages."""
	rows, start = [], 1
	while True:
		query = f"SELECT * FROM {entity} WHERE Balance > '0' STARTPOSITION {start} MAXRESULTS 1000"
		page = api.make_request("query", params={"query": query, "minorversion": MINOR_VERSION}) \
			.get("QueryResponse", {}).get(entity, [])
		rows += page
		if len(page) < 1000:
			return rows
		start += 1000


def _erp_open(doctype, party_field, company):
	return frappe.get_all(
		doctype,
		filters={"docstatus": 1, "is_return": 0, "company": company, "outstanding_amount": [">", 0]},
		fields=["name", party_field, "currency", "outstanding_amount", "quickbooks_id", "quickbooks_entity"],
	)


def _party_names(party_doctype, qbo_ids):
	"""QuickBooks id -> ERPNext party name."""
	if not qbo_ids:
		return {}
	return dict(frappe.get_all(party_doctype, filters={"quickbooks_id": ["in", list(qbo_ids)]},
		fields=["quickbooks_id", "name"], as_list=True))


def _why_not_open_in_erpnext(doctype, qbo_id, entity):
	"""For a QuickBooks document open there but not open in ERPNext."""
	docs = frappe.get_all(doctype, filters={"quickbooks_id": str(qbo_id), "is_return": 0},
		fields=["name", "docstatus", "outstanding_amount", "status"], order_by="creation desc")
	if not docs:
		return "not in ERPNext (not pulled yet)"
	live = [d for d in docs if d.docstatus == 1]
	if live:
		d = live[0]
		return f"{d.name} is {d.status} in ERPNext (outstanding {flt(d.outstanding_amount):.2f})"
	return f"{docs[0].name} is {'cancelled' if docs[0].docstatus == 2 else 'a draft'} in ERPNext"


def _qbo_state(api, entity, qbo_id, cache):
	"""For an ERPNext document open there but not open in QuickBooks."""
	if qbo_id not in cache:
		record = api.make_request(f"{entity.lower()}/{qbo_id}", params={"minorversion": MINOR_VERSION},
			missing_ok=True).get(entity)
		if not record:
			cache[qbo_id] = f"deleted in QuickBooks ({entity} {qbo_id})"
		elif flt(record.get("TotalAmt")) == 0:
			cache[qbo_id] = f"voided in QuickBooks ({entity} {qbo_id})"
		else:
			cache[qbo_id] = f"paid in QuickBooks ({entity} {qbo_id}, balance {flt(record.get('Balance')):.2f})"
	return cache[qbo_id]


# ------------------------------------------------------------- compare


def _compare(label, entity, party_ref, doctype, party_doctype, party_field, qbo_docs, erp_docs, home):
	from quickbooks_connector.core.client import QuickBooksAPI

	names = _party_names(party_doctype, {d[party_ref]["value"] for d in qbo_docs})
	qbo_by_key, erp_by_key = defaultdict(list), defaultdict(list)
	for d in qbo_docs:
		party = names.get(d[party_ref]["value"]) or f"[QuickBooks {d[party_ref].get('name')} #{d[party_ref]['value']}, not in ERPNext]"
		qbo_by_key[(party, (d.get("CurrencyRef") or {}).get("value") or home)].append(d)
	for d in erp_docs:
		erp_by_key[(d[party_field], d.currency)].append(d)

	print(f"=== {label} ({entity} vs {doctype})")
	print(f"{'':2}{'Party':<44} {'Ccy':<4} {'QuickBooks':>11} {'ERPNext':>11} {'Diff':>9}")
	result = {"match": 0, "mismatch": 0, "rows": []}
	api, qbo_cache = None, {}
	for key in sorted(set(qbo_by_key) | set(erp_by_key)):
		party, currency = key
		q_total = round(sum(flt(d.get("Balance")) for d in qbo_by_key[key]), 2)
		e_total = round(sum(flt(d.outstanding_amount) for d in erp_by_key[key]), 2)
		diff = round(e_total - q_total, 2)
		ok = abs(diff) <= TOLERANCE
		result["match" if ok else "mismatch"] += 1
		result["rows"].append({"party": party, "currency": currency, "quickbooks": q_total, "erpnext": e_total, "diff": diff})
		print(f"{'✓' if ok else '✗':<2}{party[:44]:<44} {currency:<4} {q_total:>11.2f} {e_total:>11.2f} {diff:>9.2f}")
		if ok:
			continue
		api = api or QuickBooksAPI()
		q_open = {str(d["Id"]): d for d in qbo_by_key[key]}
		e_by_id = {str(d.quickbooks_id): d for d in erp_by_key[key] if d.quickbooks_id}
		for qid, d in q_open.items():
			e = e_by_id.get(qid)
			if not e:
				print(f"{'':6}QuickBooks {entity} {qid} ({d.get('DocNumber') or '-'}) open {flt(d.get('Balance')):.2f}: "
					f"{_why_not_open_in_erpnext(doctype, qid, entity)}")
			elif abs(flt(e.outstanding_amount) - flt(d.get("Balance"))) > TOLERANCE:
				print(f"{'':6}{e.name} / QuickBooks {qid}: ERPNext {flt(e.outstanding_amount):.2f} vs QuickBooks {flt(d.get('Balance')):.2f}")
		for e in erp_by_key[key]:
			if not e.quickbooks_id:
				print(f"{'':6}{e.name} open {flt(e.outstanding_amount):.2f}: never synced to QuickBooks (no QuickBooks id)")
			elif str(e.quickbooks_id) not in q_open:
				print(f"{'':6}{e.name} open {flt(e.outstanding_amount):.2f}: {_qbo_state(api, entity, str(e.quickbooks_id), qbo_cache)}")
	print()
	return result
