"""Net balance per party, QuickBooks vs ERPNext (read-only; part of reconcile.run).

The net balance is what the party owes (customer) or is owed (vendor) after
every open invoice / bill, unapplied payment, advance and credit:

- QuickBooks: the Customer / Vendor Balance, which QuickBooks keeps net, in
  the party's currency.
- ERPNext: the Payment Ledger of the party, per account currency (receivable:
  invoices +, payments and credit notes -; payable: bills +, payments -).

For a party whose net differs, the open items of both sides are listed by
QuickBooks record and only the ones that differ are printed, for example
"ACC-PAY-2026-00074 / Payment 554: ERPNext -100.00, QuickBooks -95.00".
"""

from collections import defaultdict

import frappe
from frappe.utils import flt

from quickbooks_connector.core.constants import MINOR_VERSION

TOLERANCE = 0.01
PARTIES = (
	# label, QuickBooks entity, ERPNext party doctype
	("Customers", "Customer", "Customer"),
	("Vendors", "Vendor", "Supplier"),
)
# QuickBooks records with an open amount, per party entity:
# (entity, party ref, open amount field, sign)
OPEN_ITEMS = {
	"Customer": (("Invoice", "CustomerRef", "Balance", 1), ("CreditMemo", "CustomerRef", "Balance", -1),
		("Payment", "CustomerRef", "UnappliedAmt", -1)),
	"Vendor": (("Bill", "VendorRef", "Balance", 1), ("VendorCredit", "VendorRef", "Balance", -1)),
}
# ERPNext voucher -> the QuickBooks record it is: (field with the id, entity or
# a function of the voucher row giving it)
VOUCHER_RECORD = {
	"Sales Invoice": ("quickbooks_id", lambda row: row.quickbooks_entity or ("CreditMemo" if row.is_return else "Invoice")),
	"Purchase Invoice": ("quickbooks_id", lambda row: row.quickbooks_entity or ("VendorCredit" if row.is_return else "Bill")),
	"Journal Entry": ("quickbooks_id", lambda row: row.quickbooks_entity or "JournalEntry"),
}


def compare_net(api, company, home):
	"""
	Print the net balance of every customer and vendor in both systems, with
	the differing open items of each party that does not match.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client (GET only).
		company (str, required): The ERPNext company linked to QuickBooks.
		home (str, required): The company currency.

	Returns:
		dict: Per label ("Net Customers", "Net Vendors"): match / mismatch counts and rows.
	"""
	summary = {}
	for label, entity, party_doctype in PARTIES:
		qbo = __qbo_balances(api, entity, party_doctype, home)
		erp = __erp_balances(company, party_doctype)
		summary[f"Net {label}"] = __compare(api, label, entity, party_doctype, company, home, qbo, erp)
	return summary


# ------------------------------------------------------------- compare


def __compare(api, label, entity, party_doctype, company, home, qbo, erp):
	"""
	Print one table (customers or vendors) and the detail of each mismatch.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		label (str, required): "Customers" or "Vendors".
		entity (str, required): "Customer" or "Vendor".
		party_doctype (str, required): "Customer" or "Supplier".
		company (str, required): ERPNext company.
		home (str, required): Company currency.
		qbo (dict, required): (party, currency) -> (QuickBooks id, balance).
		erp (dict, required): (party, currency) -> balance.

	Returns:
		dict: match / mismatch counts and one row per party and currency.
	"""
	print(f"=== Net balance: {label} (QuickBooks {entity} Balance vs ERPNext Payment Ledger)")
	print(f"{'':2}{'Party':<44} {'Ccy':<4} {'QuickBooks':>11} {'ERPNext':>11} {'Diff':>9}")
	result = {"match": 0, "mismatch": 0, "rows": []}
	for key in sorted(set(qbo) | set(erp)):
		party, currency = key
		qbo_id, q_total = qbo.get(key, (None, 0.0))
		e_total = round(erp.get(key, 0.0), 2)
		diff = round(e_total - q_total, 2)
		ok = abs(diff) <= TOLERANCE
		result["match" if ok else "mismatch"] += 1
		result["rows"].append({"party": party, "currency": currency, "quickbooks": q_total, "erpnext": e_total, "diff": diff})
		print(f"{'✓' if ok else '✗':<2}{party[:44]:<44} {currency:<4} {q_total:>11.2f} {e_total:>11.2f} {diff:>9.2f}")
		if not ok:
			__print_item_detail(api, entity, party_doctype, company, party, currency, qbo_id or __qbo_id(party_doctype, party))
	print()
	return result


def __print_item_detail(api, entity, party_doctype, company, party, currency, qbo_id):
	"""
	Print the open items that differ between the two systems for one party.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		entity (str, required): "Customer" or "Vendor".
		party_doctype (str, required): "Customer" or "Supplier".
		company (str, required): ERPNext company.
		party (str, required): ERPNext party name (or the QuickBooks label).
		currency (str, required): The currency of this balance.
		qbo_id (str, optional): The party's QuickBooks id.

	Returns:
		None
	"""
	qbo_items = __qbo_items(api, entity, qbo_id) if qbo_id else {}
	erp_items, labels = __erp_items(company, party_doctype, party, currency)
	for key in sorted(set(qbo_items) | set(erp_items), key=str):
		q_amount, doc_number = qbo_items.get(key, (0.0, ""))
		e_amount = erp_items.get(key, 0.0)
		if abs(round(e_amount - q_amount, 2)) <= TOLERANCE:
			continue
		print(f"{'':6}{labels.get(key, '-')} / {__record_label(key, doc_number)}: "
			f"ERPNext {e_amount:.2f}, QuickBooks {q_amount:.2f}")
	# a JournalEntry has no open amount QuickBooks can report per party
	print(f"{'':6}(journals, deductions and supplier advances show as QuickBooks 0.00 here)")


def __record_label(key, doc_number):
	"""
	Name a QuickBooks record for the detail lines.

	Parameters:
		key (tuple, required): (entity, id), or ("ERPNext", name) when not synced.
		doc_number (str, optional): The record's DocNumber.

	Returns:
		str: For example "Invoice 145 (1043)" or "not in QuickBooks".
	"""
	if key[0] == "ERPNext":
		return "not in QuickBooks"
	return f"{key[0]} {key[1]}" + (f" ({doc_number})" if doc_number else "")


# ------------------------------------------------------------- QuickBooks


def __qbo_balances(api, entity, party_doctype, home):
	"""
	Non-zero QuickBooks balances of every customer or vendor, active or not.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		entity (str, required): "Customer" or "Vendor".
		party_doctype (str, required): The ERPNext doctype the ids map to.
		home (str, required): Company currency (parties without a currency).

	Returns:
		dict: (ERPNext party or QuickBooks label, currency) -> (QuickBooks id, balance).
	"""
	parties = [p for p in __query_all(api, f"SELECT * FROM {entity} WHERE Active IN (true, false)", entity)
		if abs(flt(p.get("Balance"))) > TOLERANCE]
	names = __party_names(party_doctype, {str(p["Id"]) for p in parties})
	balances = {}
	for p in parties:
		party = names.get(str(p["Id"])) or f"[QuickBooks {p.get('DisplayName')} #{p['Id']}, not in ERPNext]"
		currency = (p.get("CurrencyRef") or {}).get("value") or home
		balances[(party, currency)] = (str(p["Id"]), round(flt(p.get("Balance")), 2))
	return balances


def __qbo_items(api, entity, qbo_id):
	"""
	Open QuickBooks records of one party, signed like its balance.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		entity (str, required): "Customer" or "Vendor".
		qbo_id (str, required): The party's QuickBooks id.

	Returns:
		dict: (entity, id) -> (signed open amount, DocNumber).
	"""
	items = {}
	for record_entity, party_ref, field, sign in OPEN_ITEMS[entity]:
		query = f"SELECT * FROM {record_entity} WHERE {party_ref} = '{qbo_id}'"
		for record in __query_all(api, query, record_entity):
			if flt(record.get(field)) > TOLERANCE:
				items[(record_entity, str(record["Id"]))] = (sign * flt(record.get(field)), record.get("DocNumber") or "")
	return items


def __query_all(api, query, entity):
	"""
	Every row of a QuickBooks query, page by page.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		query (str, required): The query without paging.
		entity (str, required): The entity the query returns.

	Returns:
		list: The rows.
	"""
	rows, start = [], 1
	while True:
		page = api.make_request("query", params={"query": f"{query} STARTPOSITION {start} MAXRESULTS 1000",
			"minorversion": MINOR_VERSION}).get("QueryResponse", {}).get(entity, [])
		rows += page
		if len(page) < 1000:
			return rows
		start += 1000


# ------------------------------------------------------------- ERPNext


def __erp_balances(company, party_doctype):
	"""
	Non-zero Payment Ledger balance of every party, per account currency.

	Parameters:
		company (str, required): ERPNext company.
		party_doctype (str, required): "Customer" or "Supplier".

	Returns:
		dict: (party, currency) -> balance.
	"""
	rows = frappe.db.sql("""
		select party, account_currency, sum(amount_in_account_currency)
		from `tabPayment Ledger Entry`
		where company = %s and party_type = %s and delinked = 0
		group by party, account_currency""", (company, party_doctype))
	return {(party, currency): flt(total) for party, currency, total in rows if abs(flt(total)) > TOLERANCE}


def __erp_items(company, party_doctype, party, currency):
	"""
	Open ERPNext vouchers of one party (Payment Ledger per voucher), keyed by
	the QuickBooks record each one is.

	Parameters:
		company (str, required): ERPNext company.
		party_doctype (str, required): "Customer" or "Supplier".
		party (str, required): The party.
		currency (str, required): The account currency.

	Returns:
		tuple: ((entity, id) -> amount, (entity, id) -> ERPNext voucher name).
	"""
	rows = frappe.db.sql("""
		select against_voucher_type, against_voucher_no, sum(amount_in_account_currency) as amount
		from `tabPayment Ledger Entry`
		where company = %s and party_type = %s and party = %s and account_currency = %s and delinked = 0
		group by against_voucher_type, against_voucher_no""", (company, party_doctype, party, currency), as_dict=True)
	items, labels = defaultdict(float), {}
	for row in rows:
		if abs(flt(row.amount)) <= TOLERANCE:
			continue
		key = __qbo_record_of(row.against_voucher_type, row.against_voucher_no)
		items[key] += flt(row.amount)
		labels[key] = row.against_voucher_no
	return items, labels


def __qbo_record_of(doctype, name):
	"""
	The QuickBooks record an ERPNext voucher was synced to.

	Parameters:
		doctype (str, required): Voucher doctype.
		name (str, required): Voucher name.

	Returns:
		tuple: (entity, id), or ("ERPNext", name) when it has none.
	"""
	if doctype == "Payment Entry":
		row = frappe.db.get_value(doctype, name, ["payment_type", "quickbooks_payment_id", "quickbooks_journal_id"], as_dict=True)
		if row and row.payment_type == "Receive" and row.quickbooks_payment_id:
			return ("Payment", str(row.quickbooks_payment_id))
		if row and row.quickbooks_journal_id:
			return ("JournalEntry", str(row.quickbooks_journal_id))
		return ("ERPNext", name)
	field, entity_of = VOUCHER_RECORD.get(doctype, (None, None))
	if not field or not frappe.get_meta(doctype).has_field(field):
		return ("ERPNext", name)
	fields = [field] + [f for f in ("quickbooks_entity", "is_return") if frappe.get_meta(doctype).has_field(f)]
	row = frappe.db.get_value(doctype, name, fields, as_dict=True) or frappe._dict()
	row.setdefault("quickbooks_entity", None)
	row.setdefault("is_return", 0)
	return (entity_of(row), str(row[field])) if row.get(field) else ("ERPNext", name)


def __party_names(party_doctype, qbo_ids):
	"""
	Map QuickBooks party ids to ERPNext party names.

	Parameters:
		party_doctype (str, required): "Customer" or "Supplier".
		qbo_ids (set, required): QuickBooks ids.

	Returns:
		dict: QuickBooks id -> ERPNext name.
	"""
	if not qbo_ids:
		return {}
	return dict(frappe.get_all(party_doctype, filters={"quickbooks_id": ["in", list(qbo_ids)]},
		fields=["quickbooks_id", "name"], as_list=True))


def __qbo_id(party_doctype, party):
	"""
	The QuickBooks id of an ERPNext party, if it has one.

	Parameters:
		party_doctype (str, required): "Customer" or "Supplier".
		party (str, required): The party name.

	Returns:
		str: The id, or None.
	"""
	return frappe.db.get_value(party_doctype, party, "quickbooks_id") if frappe.db.exists(party_doctype, party) else None
