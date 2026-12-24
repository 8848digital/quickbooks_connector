# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Read-only Trial Balance and Profit and Loss check, QuickBooks vs ERPNext.

    bench --site <site> execute quickbooks_connector.reports.trial_balance.run
    bench --site <site> execute quickbooks_connector.reports.trial_balance.run --kwargs "{'kind': 'Profit and Loss', 'from_date': '2026-12-01', 'to_date': '2026-12-31'}"

Also a section of reconcile.run and the script report QuickBooks Trial
Balance Check.

| Check             | QuickBooks                           | ERPNext (GL, company currency)                   |
|-------------------|--------------------------------------|--------------------------------------------------|
| Trial Balance     | reports/TrialBalance as of a date    | balance sheet accounts: every entry to the date; |
|                   | (balance sheet since inception,      | income / expense accounts: from the QuickBooks   |
|                   | income / expense fiscal year to date)| fiscal year start; earlier years' profit goes to  |
|                   |                                      | the QuickBooks Retained Earnings line            |
| Profit and Loss   | reports/ProfitAndLoss for a range    | income / expense accounts in the range           |

Every amount is signed the same way on both sides: debit positive, credit
negative. QuickBooks shows Profit and Loss lines and General Ledger amounts
in the account's natural sign (income, liabilities and equity credit
positive), so those are turned round by the account's classification.

Accounts are matched as everywhere else: Account Links, Entity Map, the
Account's QuickBooks ID, then the same name. Several ERPNext accounts linked
to one QuickBooks account are added together. Every difference gets its
likely causes and, with show_documents, the documents that differ (QuickBooks
General Ledger of the account against the ERPNext GL vouchers).

QuickBooks reports stop at 400,000 cells: the General Ledger is read month by
month, and a range that comes back too large is split in two. One request per
month covers every account that differs (in batches of GL_BATCH accounts), so
the report stays within the web request time.

Nothing is written: QuickBooks is only queried (GET) and ERPNext only read
(SELECT). The one possible write is the normal access-token refresh.
"""

import datetime

import frappe
from frappe import _
from frappe.utils import add_days, flt, get_last_day, getdate, today

from quickbooks_connector.masters import accounts as qb_accounts
from quickbooks_connector.core.constants import MINOR_VERSION

TOLERANCE = 0.01
CELL_LIMIT = 400000  # QuickBooks report limit
DOC_LIMIT = 30  # documents listed per account
GL_BATCH = 50  # accounts per General Ledger request (one request per month and batch)
TRIAL_BALANCE = "Trial Balance"
PROFIT_AND_LOSS = "Profit and Loss"
# QuickBooks entities that are not transactions (their ids overlap transaction ids)
MASTER_ENTITIES = ("Customer", "Vendor", "Item", "Account", "Class", "Department", "TaxCode", "TaxRate", "Term",
	"PaymentMethod", "Employee", "CompanyCurrency")
STOCK_ACCOUNT_TYPES = ("Stock", "Stock Received But Not Billed", "Asset Received But Not Billed", "Stock Adjustment",
	"Cost of Goods Sold")
# ERPNext documents the connector never sends to QuickBooks
# General Ledger "Transaction Type" -> QuickBooks entity. Ids are unique per entity only (Invoice 74 and
# Payment 74 can both exist), so transactions are keyed by (entity, id).
GL_ENTITIES = {"Invoice": "Invoice", "Payment": "Payment", "Credit Memo": "CreditMemo", "Sales Receipt": "SalesReceipt",
	"Refund": "RefundReceipt", "Bill": "Bill", "Vendor Credit": "VendorCredit", "Bill Payment (Check)": "BillPayment",
	"Bill Payment (Credit Card)": "BillPayment", "Check": "Purchase", "Expense": "Purchase", "Cash Expense": "Purchase",
	"Credit Card Expense": "Purchase", "Credit Card Credit": "Purchase", "Journal Entry": "JournalEntry",
	"Deposit": "Deposit", "Transfer": "Transfer", "Credit Card Payment": "CreditCardPayment",
	"Purchase Order": "PurchaseOrder", "Inventory Qty Adjust": "InventoryAdjustment"}
CREDIT_APPLICATION = "CreditApplication"  # Entity Map id "<payment>-<invoice>" of a $0 QuickBooks Payment
ERPNEXT_ONLY = ("Stock Entry", "Purchase Receipt", "Delivery Note", "Stock Reconciliation", "Landed Cost Voucher",
	"Period Closing Voucher", "Exchange Rate Revaluation", "Asset", "Asset Capitalization", "Asset Repair",
	"Asset Value Adjustment", "Subcontracting Receipt")


def run(company=None, kind=TRIAL_BALANCE, as_of=None, from_date=None, to_date=None, show_zero=0, show_documents=1):
	"""
	Print the check (bench execute) and return it.

	Parameters:
		company (str, optional): ERPNext company; the linked one by default.
		kind (str, optional): "Trial Balance" (default) or "Profit and Loss".
		as_of (str, optional): Trial Balance date; today by default.
		from_date (str, optional): Profit and Loss start, or the drill-down start of the Trial Balance
			(the QuickBooks fiscal year start by default).
		to_date (str, optional): Profit and Loss end; today by default.
		show_zero (int, optional): 1 to list accounts that are zero on both sides.
		show_documents (int, optional): 1 (default) to list the documents behind each difference.

	Returns:
		dict: kind, period, rows, match, mismatch.
	"""
	result = check(company, kind, as_of, from_date, to_date, show_zero, show_documents)
	print_result(result)
	return {key: result[key] for key in ("kind", "period", "match", "mismatch")}


def check(company=None, kind=TRIAL_BALANCE, as_of=None, from_date=None, to_date=None, show_zero=0, show_documents=1,
		api=None, settings=None):
	"""
	Compare QuickBooks and ERPNext per account.

	Parameters:
		company (str, optional): ERPNext company; the linked one by default.
		kind (str, optional): "Trial Balance" or "Profit and Loss".
		as_of (str, optional): Trial Balance date.
		from_date (str, optional): Profit and Loss start / drill-down start.
		to_date (str, optional): Profit and Loss end.
		show_zero (int, optional): Keep accounts that are zero on both sides.
		show_documents (int, optional): List the documents behind each difference.
		api (QuickBooksAPI, optional): QuickBooks client.
		settings (Document, optional): Quickbooks Setting.

	Returns:
		dict: kind, period (start, end), home currency, rows, match, mismatch. A row has qbo_id, qbo_account,
		erp_accounts, currency, quickbooks, erpnext, diff, ok, causes, documents.
	"""
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings

	settings = settings or get_settings()
	company = company or settings.company
	api = api or QuickBooksAPI()
	home = frappe.get_cached_value("Company", company, "default_currency")
	qbo_accounts = all_qbo_accounts(api)
	mapping = erp_to_qbo(company, settings, qbo_accounts)
	if kind == PROFIT_AND_LOSS:
		end = getdate(to_date or today())
		start = getdate(from_date) if from_date else fiscal_year_start(api, end)
		qbo = qbo_profit_and_loss(api, start, end, qbo_accounts)
		erp = erp_profit_and_loss(company, start, end, qbo_accounts, mapping)
		drill = (start, end)
	else:
		end = getdate(as_of or to_date or today())
		start = fiscal_year_start(api, end)
		qbo = qbo_trial_balance(api, end)
		erp = erp_trial_balance(company, start, end, qbo_accounts, mapping)
		drill = (getdate(from_date) if from_date else start, end)
	rows = build_rows(qbo, erp, qbo_accounts, mapping, home, show_zero)
	context = stock_context(company)
	ledger = {}
	if show_documents:
		wanted = {r["qbo_id"]: (full_name(qbo_accounts.get(r["qbo_id"]) or {}) or r["qbo_account"],
			debit_sign(qbo_accounts.get(r["qbo_id"]) or {})) for r in rows if not r["ok"] and r["qbo_id"]}
		ledger = qbo_transactions_many(api, wanted, *drill)
	for row in rows:
		if row["ok"]:
			continue
		if show_documents:
			row["documents"], row["counts"] = documents(api, company, row, *drill,
				sign=debit_sign(qbo_accounts.get(row["qbo_id"]) or {}), qbo=ledger.get(row["qbo_id"], {}))
		row["causes"] = causes(row, qbo_accounts.get(row["qbo_id"]) or {}, home, context)
	match = sum(1 for r in rows if r["ok"])
	return {"kind": kind, "period": (start, end), "company": company, "home": home, "rows": rows, "match": match,
		"mismatch": len(rows) - match}


# ------------------------------------------------------------- QuickBooks


def all_qbo_accounts(api):
	"""
	Every QuickBooks account, active or not.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.

	Returns:
		dict: Id -> Account record.
	"""
	found, start = {}, 1
	while True:
		query = f"SELECT * FROM Account WHERE Active IN (true, false) STARTPOSITION {start} MAXRESULTS 1000"
		page = api.make_request("query", params={"query": query, "minorversion": MINOR_VERSION}) \
			.get("QueryResponse", {}).get("Account", [])
		found.update({str(a["Id"]): a for a in page})
		if len(page) < 1000:
			return found
		start += 1000


def fiscal_year_start(api, day):
	"""
	First day of the QuickBooks fiscal year that holds a date
	(Preferences > FirstMonthOfFiscalYear, January when unknown).

	Example: fiscal year from April, day 2026-02-10 -> 2025-04-01.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		day (date, required): The date.

	Returns:
		date: The fiscal year start.
	"""
	months = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
		"November", "December")
	try:
		prefs = api.make_request("preferences", params={"minorversion": MINOR_VERSION}).get("Preferences") or {}
		name = (prefs.get("AccountingInfoPrefs") or {}).get("FirstMonthOfFiscalYear") or "January"
		month = months.index(name) + 1
	except (ValueError, AttributeError):
		month = 1
	start = datetime.date(day.year, month, 1)
	return start if start <= day else datetime.date(day.year - 1, month, 1)


def qbo_trial_balance(api, as_of):
	"""
	QuickBooks Trial Balance as of a date: debit minus credit per account,
	in the home currency.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		as_of (date, required): The date.

	Returns:
		dict: QuickBooks account Id -> balance.
	"""
	data = api.make_request("reports/TrialBalance", params={"end_date": str(as_of), "minorversion": MINOR_VERSION})
	out = {}
	for cols in leaf_rows(data):
		ref = cols[0]
		if ref.get("id"):
			out[str(ref["id"])] = flt(flt(value(cols, 1)) - flt(value(cols, 2)), 2)
	return out


def qbo_profit_and_loss(api, start, end, qbo_accounts):
	"""
	QuickBooks Profit and Loss for a range, debit positive: the report shows
	income and expense both positive, so income lines are turned round.
	Split in two when the report is too large.

	Example: Sales 795.00 in the report -> -795.00; Advertising 50.00 -> 50.00.
	A parent account with sub-accounts is a section: its own amount is in
	the section header (Automobile 179.36), the sub-accounts are rows below.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		start (date, required): First day.
		end (date, required): Last day.
		qbo_accounts (dict, required): all_qbo_accounts().

	Returns:
		dict: QuickBooks account Id -> debit minus credit.
	"""
	out = {}
	for data in report_parts(api, "ProfitAndLoss", {"summarize_column_by": "Total"}, start, end):
		for cols in account_rows(data):
			ref = cols[0]
			if ref.get("id"):
				qbo_id = str(ref["id"])
				amount = flt(value(cols, 1)) * debit_sign(qbo_accounts.get(qbo_id) or {})
				out[qbo_id] = flt(out.get(qbo_id, 0) + amount, 2)
	return out


def debit_sign(qbo_account):
	"""
	The factor that turns a QuickBooks amount in the account's natural sign
	into debit positive: -1 for income, liability and equity accounts (credit
	positive in the reports), else 1.

	Parameters:
		qbo_account (dict, required): The QuickBooks Account ({} when unknown).

	Returns:
		int: 1 or -1.
	"""
	return -1 if qbo_account.get("Classification") in ("Revenue", "Liability", "Equity") else 1


def report_parts(api, report, params, start, end):
	"""
	A QuickBooks report for a range, as one or more parts: a part that
	reaches the 400,000-cell limit (or that QuickBooks refuses as too large)
	is fetched again as two halves.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		report (str, required): Report name, e.g. "GeneralLedger".
		params (dict, required): Other report parameters.
		start (date, required): First day.
		end (date, required): Last day.

	Returns:
		list: The report responses, oldest first.
	"""
	try:
		data = api.make_request(f"reports/{report}", params={**params, "start_date": str(start), "end_date": str(end),
			"minorversion": MINOR_VERSION})
	except Exception as e:
		if start < end and too_large(str(e)):
			return split(api, report, params, start, end)
		raise
	if start < end and cells(data) >= CELL_LIMIT * 0.95:
		return split(api, report, params, start, end)
	return [data]


def split(api, report, params, start, end):
	"""The two halves of a report range (see report_parts)."""
	middle = start + datetime.timedelta(days=(end - start).days // 2)
	return report_parts(api, report, params, start, middle) + report_parts(api, report, params,
		middle + datetime.timedelta(days=1), end)


def too_large(message):
	"""Whether a QuickBooks error means the report has too many cells."""
	text = (message or "").lower()
	return "400000" in text or "400,000" in text or "too large" in text or "cell" in text and "limit" in text


def cells(data):
	"""Cells in a report response: rows (headers, data, summaries) x columns."""
	columns = len((data.get("Columns") or {}).get("Column") or []) or 1

	def count(rows):
		total = 0
		for row in rows or []:
			total += bool(row.get("ColData")) + bool(row.get("Header")) + bool(row.get("Summary"))
			total += count((row.get("Rows") or {}).get("Row"))
		return total

	return count((data.get("Rows") or {}).get("Row")) * columns


def leaf_rows(data):
	"""The ColData lists of the data rows of a report, at any depth."""
	out = []

	def walk(rows):
		for row in rows or []:
			if row.get("Rows"):
				walk(row["Rows"].get("Row"))
			elif row.get("ColData"):
				out.append(row["ColData"])

	walk((data.get("Rows") or {}).get("Row"))
	return out


def account_rows(data):
	"""
	The ColData lists of a report's account lines, at any depth: data rows,
	and the headers of sections that are an account with its own amount
	(a parent account in the Profit and Loss).

	Parameters:
		data (dict, required): The report response.

	Returns:
		list: ColData lists.
	"""
	out = []

	def walk(rows):
		for row in rows or []:
			header = (row.get("Header") or {}).get("ColData") or []
			if header and header[0].get("id") and value(header, 1) != "":
				out.append(header)
			if row.get("Rows"):
				walk(row["Rows"].get("Row"))
			elif row.get("ColData"):
				out.append(row["ColData"])

	walk((data.get("Rows") or {}).get("Row"))
	return out


def own_rows(data, name=None):
	"""
	The ColData lists of the General Ledger rows booked on the account
	itself. The General Ledger of a parent account also lists its
	sub-accounts, each in a section with the sub-account's name; the
	parent's own rows are in a section without a header. A row belongs to
	the nearest section with a header above it.

	Example: the ledger of Automobile has its own rows (179.36) and a section
	Fuel (355.41): only the 179.36 are kept.

	Parameters:
		data (dict, required): The General Ledger response.
		name (str, optional): The account's own name (not the full name). All rows when empty.

	Returns:
		list: ColData lists.
	"""
	if not name:
		return leaf_rows(data)
	out = []
	wanted = name.strip().lower()

	def walk(rows, owner):
		for row in rows or []:
			header = (row.get("Header") or {}).get("ColData") or []
			current = (value(header, 0) or "").strip().lower() if header else owner
			if row.get("Rows"):
				walk(row["Rows"].get("Row"), current)
			elif row.get("ColData") and owner == wanted:
				out.append(row["ColData"])

	walk((data.get("Rows") or {}).get("Row"), None)
	return out


def value(cols, index):
	"""The value of a report cell, "" when missing."""
	return cols[index].get("value") or "" if index < len(cols) else ""


def qbo_transactions(api, qbo_id, start, end, sign=1, name=None):
	"""
	The QuickBooks transactions on an account in a range (General Ledger),
	read month by month, each month split when too large.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		qbo_id (str, required): QuickBooks account Id.
		start (date, required): First day.
		end (date, required): Last day.
		sign (int, optional): debit_sign() of the account: the General Ledger shows amounts in the
			account's natural sign.
		name (str, optional): The account's own name: only its own rows are read, not those of its
			sub-accounts (own_rows). All rows when empty.

	Returns:
		dict: (entity, transaction Id) -> {"type", "id", "date", "number", "amount"}; amount debit
		positive, amounts of one transaction on the account added together.
	"""
	found = {}
	for first, last in month_ranges(start, end):
		for data in report_parts(api, "GeneralLedger", {"account": str(qbo_id)}, first, last):
			index = column_index(data)
			for cols in own_rows(data, name):
				txn = cols[index["type"]] if index["type"] < len(cols) else {}
				if not txn.get("id"):
					continue  # Beginning Balance, totals
				row = found.setdefault(txn_key(txn), {"type": txn.get("value"), "id": str(txn["id"]),
					"date": value(cols, index["date"]), "number": value(cols, index["number"]), "amount": 0.0})
				row["amount"] = flt(row["amount"] + flt(value(cols, index["amount"])) * sign, 2)
	return found


def full_name(qbo_account):
	"""A QuickBooks account's full name (Parent:Child), else its name."""
	return qbo_account.get("FullyQualifiedName") or qbo_account.get("Name") or ""


def qbo_transactions_many(api, accounts, start, end, batch=GL_BATCH):
	"""
	The QuickBooks transactions of several accounts in a range, from one
	General Ledger request per month (and per batch of accounts) instead of
	one per account and month. Each account section of the report is found
	by its path of section headers, which is the account's full name
	(Automobile:Fuel); a parent's own rows sit under its own path, its
	sub-accounts under theirs.

	Example: 48 accounts over 12 months: 12 requests instead of 576.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		accounts (dict, required): QuickBooks account Id -> (full name, debit_sign()).
		start (date, required): First day.
		end (date, required): Last day.
		batch (int, optional): Accounts per request.

	Returns:
		dict: account Id -> {(entity, transaction Id) -> {"type", "id", "date", "number", "amount"}}, as
		qbo_transactions().
	"""
	by_path = {(name or "").strip().lower(): qbo_id for qbo_id, (name, _sign) in accounts.items() if name}
	found = {qbo_id: {} for qbo_id in accounts}
	ids = sorted(accounts)
	for first, last in month_ranges(start, end):
		for part in chunks(ids, batch):
			for data in report_parts(api, "GeneralLedger", {"account": ",".join(part)}, first, last):
				index = column_index(data)
				for path, cols in rows_with_path(data):
					qbo_id = by_path.get(path)
					txn = cols[index["type"]] if index["type"] < len(cols) else {}
					if not qbo_id or not txn.get("id"):
						continue  # another account, Beginning Balance, totals
					row = found[qbo_id].setdefault(txn_key(txn), {"type": txn.get("value"), "id": str(txn["id"]),
						"date": value(cols, index["date"]), "number": value(cols, index["number"]), "amount": 0.0})
					row["amount"] = flt(row["amount"] + flt(value(cols, index["amount"])) * accounts[qbo_id][1], 2)
	return found


def txn_key(txn):
	"""
	The key of a General Ledger transaction cell: (QuickBooks entity, id).

	Example: {"value": "Bill Payment (Check)", "id": "258"} -> ("BillPayment", "258").
	"""
	kind = txn.get("value") or ""
	return GL_ENTITIES.get(kind, kind.replace(" ", "")), str(txn["id"])


def rows_with_path(data):
	"""
	The data rows of a General Ledger with the path of section headers above
	each, lower case: ("automobile:fuel", ColData).

	Parameters:
		data (dict, required): The General Ledger response.

	Returns:
		list: (path, ColData) tuples.
	"""
	out = []

	def walk(rows, path):
		for row in rows or []:
			header = (row.get("Header") or {}).get("ColData") or []
			current = path + [(value(header, 0) or "").strip().lower()] if header else path
			if row.get("Rows"):
				walk(row["Rows"].get("Row"), current)
			elif row.get("ColData"):
				out.append((":".join(current), row["ColData"]))

	walk((data.get("Rows") or {}).get("Row"), [])
	return out


def column_index(data):
	"""Positions of the General Ledger columns used, by key or title."""
	wanted = {"date": ("tx_date", "date"), "type": ("txn_type", "transaction type"), "number": ("doc_num", "num"),
		"amount": ("subt_nat_amount", "amount")}
	index = {"date": 0, "type": 1, "number": 2, "amount": 6}
	for position, column in enumerate((data.get("Columns") or {}).get("Column") or []):
		keys = {(column.get("ColTitle") or "").lower(), (column.get("ColType") or "").lower()}
		keys |= {(m.get("Value") or "").lower() for m in column.get("MetaData") or [] if m.get("Name") == "ColKey"}
		for field, names in wanted.items():
			if keys & set(names):
				index[field] = position
	return index


def month_ranges(start, end):
	"""(first, last) day of each calendar month in a range, clipped to it."""
	out, first = [], getdate(start)
	while first <= end:
		last = min(getdate(get_last_day(first)), end)
		out.append((first, last))
		first = getdate(add_days(last, 1))
	return out


# ------------------------------------------------------------- ERPNext


def erp_to_qbo(company, settings, qbo_accounts):
	"""
	The QuickBooks account of each ERPNext ledger account of the company:
	Account Links, Entity Map, the Account's QuickBooks ID, then the same name
	(only when one QuickBooks account of the same kind has it).

	Parameters:
		company (str, required): ERPNext company.
		settings (Document, required): Quickbooks Setting.
		qbo_accounts (dict, required): all_qbo_accounts().

	Returns:
		dict: ERPNext account -> QuickBooks account Id.
	"""
	accounts = frappe.get_all("Account", filters={"company": company, "is_group": 0},
		fields=["name", "account_name", "quickbooks_id", "root_type"])
	names = {a.name for a in accounts}
	links = {row.erpnext_account: str(row.qbo_account_id) for row in settings.get("account_links") or []
		if row.erpnext_account in names and row.qbo_account_id}
	mapped = dict(frappe.get_all("QuickBooks Entity Map", filters={"reference_doctype": "Account", "qbo_entity": "Account",
		"status": "Linked", "reference_name": ["in", list(names) or [""]]}, fields=["reference_name", "qbo_id"], as_list=True))
	by_name = {}
	for qbo in qbo_accounts.values():
		for label in {qbo.get("Name"), (qbo.get("FullyQualifiedName") or "").split(":")[-1]}:
			if label:
				by_name.setdefault(label.strip().lower(), set()).add(str(qbo["Id"]))
	out = {}
	for a in accounts:
		same = {qbo_id for qbo_id in by_name.get((a.account_name or "").strip().lower(), set())
			if qb_accounts.compatible(qbo_accounts[qbo_id], a.root_type)}
		qbo_id = links.get(a.name) or mapped.get(a.name) or (str(a.quickbooks_id) if a.quickbooks_id else None) \
			or (next(iter(same)) if len(same) == 1 else None)
		if qbo_id and str(qbo_id) in qbo_accounts:
			out[a.name] = str(qbo_id)
	return out


def gl_by_account(company, start, end):
	"""
	Debit minus credit per account, company currency: before start (prior)
	and from start to end (current).

	Parameters:
		company (str, required): ERPNext company.
		start (date, required): Split date.
		end (date, required): Last day.

	Returns:
		dict: account -> frappe._dict(root_type, account_type, prior, current).
	"""
	rows = frappe.db.sql("""
		select gle.account, acc.root_type, acc.account_type,
			sum(case when gle.posting_date < %(start)s then gle.debit - gle.credit else 0 end) as prior,
			sum(case when gle.posting_date >= %(start)s then gle.debit - gle.credit else 0 end) as current
		from `tabGL Entry` gle join `tabAccount` acc on acc.name = gle.account
		where gle.company = %(company)s and gle.is_cancelled = 0 and gle.posting_date <= %(end)s
		group by gle.account, acc.root_type, acc.account_type""", {"company": company, "start": start, "end": end},
		as_dict=True)
	return {r.account: r for r in rows}


def erp_trial_balance(company, start, end, qbo_accounts, mapping):
	"""
	ERPNext balances in the Trial Balance's terms: balance sheet accounts
	since inception, income / expense accounts from the fiscal year start;
	earlier years' profit added to the QuickBooks Retained Earnings account.

	Parameters:
		company (str, required): ERPNext company.
		start (date, required): QuickBooks fiscal year start.
		end (date, required): As-of date.
		qbo_accounts (dict, required): all_qbo_accounts().
		mapping (dict, required): erp_to_qbo().

	Returns:
		dict: account -> balance (debit minus credit); key ("retained", qbo_id) for earlier years' profit.
	"""
	out, earlier = {}, 0.0
	for account, row in gl_by_account(company, start, end).items():
		if row.root_type in ("Income", "Expense"):
			out[account] = flt(row.current, 2)
			earlier += flt(row.prior)
		else:
			out[account] = flt(flt(row.prior) + flt(row.current), 2)
	retained = next((str(a["Id"]) for a in qbo_accounts.values() if a.get("AccountSubType") == "RetainedEarnings"), None)
	if retained and abs(earlier) > TOLERANCE:
		out[("retained", retained)] = flt(earlier, 2)
	return out


def erp_profit_and_loss(company, start, end, qbo_accounts, mapping):
	"""
	ERPNext income / expense per account in a range, debit minus credit
	(income negative), as qbo_profit_and_loss().

	Parameters:
		company (str, required): ERPNext company.
		start (date, required): First day.
		end (date, required): Last day.
		qbo_accounts (dict, required): all_qbo_accounts().
		mapping (dict, required): erp_to_qbo().

	Returns:
		dict: account -> debit minus credit.
	"""
	return {account: flt(row.current, 2) for account, row in gl_by_account(company, start, end).items()
		if row.root_type in ("Income", "Expense")}


# ------------------------------------------------------------- rows


def build_rows(qbo, erp, qbo_accounts, mapping, home, show_zero):
	"""
	One row per QuickBooks account (its ERPNext accounts added together) and
	one per ERPNext account linked to no QuickBooks account.

	Parameters:
		qbo (dict, required): QuickBooks Id -> amount.
		erp (dict, required): ERPNext account -> amount (and ("retained", Id) -> earlier profit).
		qbo_accounts (dict, required): all_qbo_accounts().
		mapping (dict, required): erp_to_qbo().
		home (str, required): Home currency.
		show_zero (int, required): Keep rows that are zero on both sides.

	Returns:
		list: Rows, QuickBooks accounts by name first, then unlinked ERPNext accounts.
	"""
	grouped, unlinked = {}, []
	for key, amount in erp.items():
		if isinstance(key, tuple):
			entry = grouped.setdefault(key[1], {"accounts": [], "amount": 0.0, "earlier": 0.0})
			entry["earlier"] = amount
			entry["amount"] += amount
		elif mapping.get(key):
			entry = grouped.setdefault(mapping[key], {"accounts": [], "amount": 0.0, "earlier": 0.0})
			entry["accounts"].append(key)
			entry["amount"] += amount
		elif abs(amount) > TOLERANCE or show_zero:
			unlinked.append((key, amount))
	for account, qbo_id in mapping.items():  # linked accounts without entries still name their QuickBooks account
		entry = grouped.setdefault(qbo_id, {"accounts": [], "amount": 0.0, "earlier": 0.0})
		if account not in entry["accounts"]:
			entry["accounts"].append(account)
	rows = []
	for qbo_id in set(qbo) | set(grouped):
		account = qbo_accounts.get(qbo_id) or {}
		entry = grouped.get(qbo_id) or {"accounts": [], "amount": 0.0, "earlier": 0.0}
		q, e = flt(qbo.get(qbo_id), 2), flt(entry["amount"], 2)
		if not show_zero and abs(q) <= TOLERANCE and abs(e) <= TOLERANCE:
			continue
		rows.append(make_row(qbo_id, account.get("FullyQualifiedName") or account.get("Name") or qbo_id,
			sorted(entry["accounts"]), currency_of(account, home), q, e, earlier=entry["earlier"]))
	rows.sort(key=lambda r: r["qbo_account"].lower())
	for account, amount in sorted(unlinked):
		rows.append(make_row(None, "", [account], frappe.get_cached_value("Account", account, "account_currency") or home,
			0.0, flt(amount, 2)))
	return rows


def make_row(qbo_id, name, accounts, currency, qbo, erp, earlier=0.0):
	"""A result row (see check)."""
	diff = flt(erp - qbo, 2)
	ok = abs(diff) <= TOLERANCE and bool(qbo_id) and (bool(accounts) or abs(earlier) > TOLERANCE or abs(qbo) <= TOLERANCE)
	return {"qbo_id": qbo_id, "qbo_account": name, "erp_accounts": accounts, "currency": currency, "quickbooks": qbo,
		"erpnext": erp, "diff": diff, "ok": ok, "earlier": earlier, "causes": [], "documents": [], "counts": {}}


def currency_of(account, home):
	"""Currency of a QuickBooks account (home when not set)."""
	return (account.get("CurrencyRef") or {}).get("value") or home


# ------------------------------------------------------------- causes


def stock_context(company):
	"""The company's stock, exchange and round-off accounts, for causes()."""
	fields = ("stock_received_but_not_billed", "default_inventory_account", "asset_received_but_not_billed",
		"stock_adjustment_account", "exchange_gain_loss_account", "unrealized_exchange_gain_loss_account",
		"round_off_account")
	values = frappe.get_cached_value("Company", company, list(fields), as_dict=True) or {}
	return frappe._dict(stock={values.get(f) for f in fields[:4]} - {None, ""},
		exchange={values.get(f) for f in fields[4:6]} - {None, ""}, round_off=values.get("round_off_account"))


def causes(row, qbo_account, home, context):
	"""
	The likely causes of a difference, most specific first.

	Parameters:
		row (dict, required): The row (with counts when documents were read).
		qbo_account (dict, required): The QuickBooks Account ({} when none).
		home (str, required): Home currency.
		context (frappe._dict, required): stock_context().

	Returns:
		list: Short sentences.
	"""
	out = []
	types = {frappe.get_cached_value("Account", a, "account_type") for a in row["erp_accounts"]}
	if not row["qbo_id"]:
		out.append(_("ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links"))
	elif not row["erp_accounts"] and not row.get("earlier"):
		out.append(_("QuickBooks account not linked to ERPNext (unmapped): add an Account Link"))
	if qbo_account.get("AccountType") == "Cost of Goods Sold" or qbo_account.get("AccountSubType") == "Inventory" \
			or types & set(STOCK_ACCOUNT_TYPES) or set(row["erp_accounts"]) & context.stock:
		out.append(_("stock / cost of goods sold: owned by ERPNext, not synced (go-live runbook 2.6)"))
	if qbo_account.get("Classification") and row["erp_accounts"] and statement_mismatch(qbo_account, row["erp_accounts"]):
		out.append(_("linked across statements: a Profit and Loss account on one side, a Balance Sheet account on the "
			"other; check the Account Link (or the same-name match)"))
	if qbo_account.get("Classification") == "Revenue":
		out.append(_("income account comes from the QuickBooks item (#75): check the income accounts of the items sold"))
	if qbo_account.get("AccountSubType") in ("RetainedEarnings", "OpeningBalanceEquity"):
		out.append(_("opening balances / earlier years' profit: compare the opening entries and the Period Closing Voucher"))
	if qbo_account.get("AccountSubType") == "ExchangeGainOrLoss" or set(row["erp_accounts"]) & context.exchange:
		out.append(_("exchange differences: each system books its own (revaluation is not sent)"))
	if row["currency"] != home:
		out.append(_("foreign-currency account: compared in {0}; the exchange rates of the two systems can differ").format(home))
	if context.round_off and context.round_off in row["erp_accounts"]:
		out.append(_("round-off account: rounding is sent on documents but booked differently"))
	counts = row.get("counts") or {}
	for key, text in (("erp_only", _("{0} ERPNext document(s) not in QuickBooks (records not synced yet)")),
			("erp_other_account", _("{0} ERPNext document(s) booked on another account in QuickBooks")),
			("erpnext_only_type", _("{0} ERPNext-only document(s): stock, revaluation, closing, assets")),
			("qbo_only", _("{0} QuickBooks transaction(s) not in ERPNext (records not pulled yet)")),
			("qbo_other_account", _("{0} QuickBooks transaction(s) booked on another account in ERPNext")),
			("amount", _("{0} document(s) with a different amount"))):
		if counts.get(key):
			out.append(text.format(counts[key]))
	if not out:
		out.append(_("no known cause: compare the account in both general ledgers"))
	return out


def statement_mismatch(qbo_account, erp_accounts):
	"""
	Whether ERPNext accounts and their QuickBooks account sit in different
	statements: a Profit and Loss account linked to a Balance Sheet account.

	Example: ERPNext Depreciation - UTC (expense) matched by name to the
	QuickBooks fixed asset sub-account Truck:Depreciation.

	Parameters:
		qbo_account (dict, required): The QuickBooks Account.
		erp_accounts (list, required): The ERPNext accounts of the row.

	Returns:
		bool: True when at least one ERPNext account is in the other statement.
	"""
	qbo_pl = qbo_account.get("Classification") in ("Revenue", "Expense")
	types = {frappe.get_cached_value("Account", a, "report_type") for a in erp_accounts}
	return any((t == "Profit and Loss") != qbo_pl for t in types if t in ("Profit and Loss", "Balance Sheet"))


# ------------------------------------------------------------- documents


def documents(api, company, row, start, end, sign=1, qbo=None):
	"""
	The documents behind a difference in a range (documents that are zero on
	the account, such as voided ones, are left out): ERPNext vouchers on the
	row's accounts not in QuickBooks or booked there on another account,
	QuickBooks transactions on the account not in ERPNext or booked there on
	another account, and documents in both with another amount. Only the
	account's own QuickBooks rows are read, not those of its sub-accounts.
	Both sides debit positive, compared with their sign: +100 against -100
	is a difference of 200.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		company (str, required): ERPNext company.
		row (dict, required): The row.
		start (date, required): First day.
		end (date, required): Last day.
		sign (int, optional): debit_sign() of the QuickBooks account.
		qbo (dict, optional): The account's QuickBooks transactions, already read
			(qbo_transactions_many); read here when None.

	Returns:
		tuple: (list of documents, at most DOC_LIMIT, largest first; counts per kind).
	"""
	erp = erp_vouchers(company, row["erp_accounts"], start, end)
	if qbo is None:
		own_name = (row.get("qbo_account") or "").split(":")[-1]
		qbo = qbo_transactions(api, row["qbo_id"], start, end, sign, name=own_name) if row["qbo_id"] else {}
	qbo_of = qbo_ids_of(erp)
	doc_of = docs_of_qbo(list(qbo))
	by_id = {}
	for key in qbo:
		by_id.setdefault(key[1], []).append(key)
	out, counts = [], {"erp_only": 0, "erp_other_account": 0, "erpnext_only_type": 0, "qbo_only": 0,
		"qbo_other_account": 0, "amount": 0}
	seen = set()
	for (doctype, name), amount in erp.items():
		ids = qbo_of.get((doctype, name), set())
		keys = matching_keys(ids, qbo, by_id)
		on_account = [qbo[k] for k in keys]
		seen.update(keys)
		if on_account:
			q = sum(t["amount"] for t in on_account)
			if abs(q - amount) > TOLERANCE:
				counts["amount"] += 1
				out.append(doc_row("Different amount", doctype, name, on_account[0], amount, q))
			continue
		if abs(amount) <= TOLERANCE:
			continue  # nets to zero on the account: no difference
		kind = "erpnext_only_type" if doctype in ERPNEXT_ONLY else ("erp_other_account" if ids else "erp_only")
		counts[kind] += 1
		note = _("never sent to QuickBooks") if kind == "erpnext_only_type" else (
			_("in QuickBooks on another account ({0})").format(", ".join(sorted(" ".join(filter(None, k)) for k in ids)))
			if ids else _("not in QuickBooks"))
		out.append(doc_row(_("ERPNext only"), doctype, name, None, amount, 0.0, note))
	for key, txn in qbo.items():
		if key in seen or abs(txn["amount"]) <= TOLERANCE:
			continue  # matched above, or $0 (voided, a $0 link payment): no difference
		ref = doc_of.get(key)
		if ref and (ref.reference_doctype, ref.reference_name) in erp:
			continue  # on another ERPNext account of the same document: counted above
		counts["qbo_other_account" if ref else "qbo_only"] += 1
		note = _("{0} {1} has no entry on this account").format(ref.reference_doctype, ref.reference_name) if ref \
			else _("not in ERPNext (not pulled yet)")
		out.append(doc_row(_("QuickBooks only"), ref.reference_doctype if ref else None,
			ref.reference_name if ref else None, txn, 0.0, txn["amount"], note))
	out.sort(key=lambda d: -max(abs(d["erpnext"]), abs(d["quickbooks"])))
	return out[:DOC_LIMIT], counts


def doc_row(side, doctype, name, txn, erp, qbo, note=""):
	"""A drill-down line."""
	return {"side": side, "reference_doctype": doctype, "reference_name": name,
		"qbo_type": (txn or {}).get("type"), "qbo_txn": (txn or {}).get("id"), "date": (txn or {}).get("date"),
		"number": (txn or {}).get("number"), "erpnext": flt(erp, 2), "quickbooks": flt(qbo, 2), "note": note}


def erp_vouchers(company, accounts, start, end):
	"""
	ERPNext vouchers on accounts in a range: debit minus credit per voucher.

	Returns:
		dict: (voucher_type, voucher_no) -> amount.
	"""
	if not accounts:
		return {}
	rows = frappe.db.sql("""
		select voucher_type, voucher_no, sum(debit - credit)
		from `tabGL Entry`
		where company = %(company)s and is_cancelled = 0 and account in %(accounts)s
			and posting_date between %(start)s and %(end)s
		group by voucher_type, voucher_no""", {"company": company, "accounts": tuple(accounts), "start": start,
		"end": end})
	return {(r[0], r[1]): flt(r[2], 2) for r in rows if abs(flt(r[2])) > TOLERANCE}


def matching_keys(ids, qbo, by_id):
	"""
	The keys of qbo that belong to a document's ids: (entity, id) exactly; an
	id of unknown entity (None, id), from a document's QuickBooks ID field,
	matches that id in any entity.

	Parameters:
		ids (set, required): The document's (entity, id) keys (qbo_ids_of).
		qbo (dict, required): The account's transactions by (entity, id).
		by_id (dict, required): id -> keys of qbo.

	Returns:
		set: Keys of qbo.
	"""
	out = set()
	for entity, qbo_id in ids:
		if entity:
			if (entity, qbo_id) in qbo:
				out.add((entity, qbo_id))
		else:
			out.update(by_id.get(qbo_id, ()))
	return out


def map_key(entity, qbo_id):
	"""
	An Entity Map row as a transaction key. A credit application
	("<payment>-<invoice>") is its $0 QuickBooks Payment.

	Example: ("CreditApplication", "164-163") -> ("Payment", "164").
	"""
	qbo_id = str(qbo_id)
	if entity == CREDIT_APPLICATION:
		return "Payment", qbo_id.split("-")[0]
	return entity, qbo_id


def qbo_ids_of(vouchers):
	"""
	The QuickBooks transactions of ERPNext documents: Entity Map rows (every
	role) as (entity, id), and the documents' QuickBooks ID as (None, id) when
	the Entity Map has no row for it (its entity is not known).

	Returns:
		dict: (doctype, name) -> set of (entity, id).
	"""
	out = {}
	names = [name for _doctype, name in vouchers]
	for chunk in chunks(names, 500):
		for r in frappe.get_all("QuickBooks Entity Map", filters={"reference_name": ["in", chunk],
				"qbo_entity": ["not in", MASTER_ENTITIES]}, fields=["reference_doctype", "reference_name", "qbo_entity",
				"qbo_id"]):
			out.setdefault((r.reference_doctype, r.reference_name), set()).add(map_key(r.qbo_entity, r.qbo_id))
	by_type = {}
	for doctype, name in vouchers:
		by_type.setdefault(doctype, []).append(name)
	for doctype, docs in by_type.items():
		if not frappe.get_meta(doctype).has_field("quickbooks_id"):
			continue
		for chunk in chunks(docs, 500):
			for name, qbo_id in frappe.get_all(doctype, filters={"name": ["in", chunk], "quickbooks_id": ["is", "set"]},
					fields=["name", "quickbooks_id"], as_list=True):
				known = {k[1] for k in out.get((doctype, name), set())}
				if str(qbo_id) not in known:
					out.setdefault((doctype, name), set()).add((None, str(qbo_id)))
	return out


def docs_of_qbo(keys):
	"""
	The ERPNext document of each QuickBooks transaction (Entity Map), matched
	on entity and id. A $0 Payment is also found through its credit
	applications ("<payment>-<invoice>").

	Parameters:
		keys (list, required): (entity, id) keys.

	Returns:
		dict: (entity, id) -> frappe._dict(reference_doctype, reference_name).
	"""
	wanted = set(keys)
	fields = ["qbo_entity", "qbo_id", "reference_doctype", "reference_name"]
	rows = []
	for chunk in chunks(sorted({k[1] for k in wanted}), 500):
		rows += frappe.get_all("QuickBooks Entity Map", filters={"qbo_id": ["in", chunk],
			"qbo_entity": ["not in", MASTER_ENTITIES]}, fields=fields)
	if any(k[0] == "Payment" for k in wanted):
		rows += frappe.get_all("QuickBooks Entity Map", filters={"qbo_entity": CREDIT_APPLICATION}, fields=fields)
	out = {}
	for r in rows:
		key = map_key(r.qbo_entity, r.qbo_id)
		if key in wanted:
			out.setdefault(key, r)
	return out


def chunks(items, size):
	"""Lists of at most size items."""
	items = list(items)
	return [items[i:i + size] for i in range(0, len(items), size)]


# ------------------------------------------------------------- print


def print_result(result, documents_per_account=10):
	"""
	Print a check in the reconcile format.

	Parameters:
		result (dict, required): check().
		documents_per_account (int, optional): Documents printed under each difference.

	Returns:
		None
	"""
	start, end = result["period"]
	period = f"as of {end} (income / expense from {start})" if result["kind"] == TRIAL_BALANCE else f"{start} to {end}"
	print(f"=== {result['kind']} ({period}, {result['home']}; QuickBooks vs ERPNext GL)")
	print(f"{'':2}{'QuickBooks account':<34} {'ERPNext account(s)':<34} {'Ccy':<4} {'QuickBooks':>12} {'ERPNext':>12} {'Diff':>10}")
	for row in result["rows"]:
		accounts = ", ".join(row["erp_accounts"]) or "(not linked)"
		print(f"{'✓' if row['ok'] else '✗':<2}{(row['qbo_account'] or '(not linked)')[:34]:<34} {accounts[:34]:<34} "
			f"{row['currency']:<4} {row['quickbooks']:>12.2f} {row['erpnext']:>12.2f} {row['diff']:>10.2f}")
		if row["ok"]:
			continue
		if row.get("earlier"):
			print(f"{'':6}includes ERPNext profit of earlier years: {row['earlier']:.2f}")
		for cause in row["causes"]:
			print(f"{'':6}cause: {cause}")
		for doc in row["documents"][:documents_per_account]:
			ref = f"{doc['reference_doctype']} {doc['reference_name']}" if doc["reference_name"] else ""
			qbo = f"QuickBooks {doc['qbo_type']} {doc['qbo_txn']}" if doc["qbo_txn"] else ""
			print(f"{'':6}{doc['side']}: {' / '.join(filter(None, (ref, qbo)))} ERPNext {doc['erpnext']:.2f}, "
				f"QuickBooks {doc['quickbooks']:.2f}{'; ' + doc['note'] if doc['note'] else ''}")
	print(f"\n{result['kind']}: {result['match']} match, {result['mismatch']} mismatch\n")
