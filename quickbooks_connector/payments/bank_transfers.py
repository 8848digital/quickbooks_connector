# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""QuickBooks money moved between two accounts, pulled into ERPNext.

| QuickBooks                                   | ERPNext                                        |
|----------------------------------------------|------------------------------------------------|
| Transfer between two bank / cash / card      | Payment Entry, Internal Transfer               |
| accounts in one currency                     | (paid from = from-account, paid to = to-account)|
| CreditCardPayment                            | Payment Entry, Internal Transfer, bank → card  |
| Transfer to a non-money account (a sales tax | Journal Entry: Dr to-account, Cr from-account  |
| payment to the tax liability) or between     |                                                |
| accounts in two currencies                   |                                                |

Sales tax payments (step 4.6): the TaxPayment API answers "not supported
for this region" on the US sandbox (minorversion 75). QuickBooks keeps a
sales tax payment as a Transfer (bank → the tax agency's payable account)
that "SELECT * FROM Transfer" and CDC don't return, but GET transfer/<id>
does. sales_tax_payments() finds them in the TransactionList report
(type "Sales Tax Payment", by modification date) and the pull books them
as Journal Entries (Dr tax payable, Cr bank). A sales tax payment deleted
in QuickBooks is not reported by CDC: cancel its Journal Entry by hand
(the account check of reconcile.run shows the difference).

Edits and deletes work as for deposits (qb_bank_journals.apply): a
financial change cancels and amends, a memo-only change updates the
remark, a delete cancels. Accounts that are not in ERPNext yet are made
with their real type (qb_bank_journals.account_for).
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate

from quickbooks_connector.journals import bank_journals as bj

DOCTYPE = "Payment Entry"
MONEY_TYPES = ("Bank", "Cash")
LABELS = {"Transfer": "transfer", "CreditCardPayment": "credit card payment"}
SALES_TAX_PAYMENT = "Sales Tax Payment"  # TransactionList type; also set on the record as _qb_txn_type


def apply_transfer(ctx, record):
	"""
	Pull a QuickBooks Transfer (PullContext.apply).

	Parameters:
		ctx (PullContext, required): The running pull.
		record (dict, required): The QuickBooks Transfer.

	Returns:
		None
	"""
	_apply(ctx, "Transfer", record, record.get("FromAccountRef"), record.get("ToAccountRef"))


def apply_card_payment(ctx, record):
	"""
	Pull a QuickBooks CreditCardPayment (PullContext.apply): the bank pays
	the card.

	Parameters:
		ctx (PullContext, required): The running pull.
		record (dict, required): The QuickBooks CreditCardPayment.

	Returns:
		None
	"""
	_apply(ctx, "CreditCardPayment", record, record.get("BankAccountRef"), record.get("CreditCardAccountRef"))


def _apply(ctx, entity, record, from_ref, to_ref):
	"""
	Pull one money movement as a Payment Entry or a Journal Entry.

	Parameters:
		ctx (PullContext, required): The running pull.
		entity (str, required): "Transfer" or "CreditCardPayment".
		record (dict, required): The QuickBooks record.
		from_ref (dict, required): AccountRef the money leaves.
		to_ref (dict, required): AccountRef the money goes to.

	Returns:
		None
	"""
	if not from_ref or not to_ref:
		frappe.throw(_("Missing account: QuickBooks {0} {1} has no from or to account").format(entity, record.get("Id")))
	label = _("sales tax payment") if record.get("_qb_txn_type") == SALES_TAX_PAYMENT else _(LABELS[entity])
	bj.apply(ctx, entity, record, lambda previous: draft(ctx, entity, record, from_ref, to_ref, label, previous), label)


def draft(ctx, entity, record, from_ref, to_ref, label, previous):
	"""
	The draft document for the movement: a Payment Entry when both accounts
	are money accounts in one currency, else a Journal Entry.

	Parameters:
		ctx (PullContext, required): The running pull.
		entity (str, required): QuickBooks entity.
		record (dict, required): The QuickBooks record.
		from_ref (dict, required): AccountRef the money leaves.
		to_ref (dict, required): AccountRef the money goes to.
		label (str, required): Words for the remark.
		previous (tuple, optional): (doctype, name) it replaces.

	Returns:
		Document
	"""
	currency = record_currency(ctx, record)
	paid_from = bj.account_for(ctx, from_ref, currency)
	paid_to = bj.account_for(ctx, to_ref, currency)
	if is_internal_transfer(paid_from, paid_to):
		return internal_transfer(ctx, entity, record, paid_from, paid_to, label, bj.amends(previous, DOCTYPE))
	amount = flt(record.get("Amount"))

	def lines(ctx, record, currency):
		return [(paid_to, amount, 0, None, None), (paid_from, 0, amount, None, None)]

	return bj.build(ctx, entity, record, lines, label, amended_from=bj.amends(previous, bj.DOCTYPE))


def record_currency(ctx, record):
	"""
	Currency of the QuickBooks record (company currency when not set).

	Parameters:
		ctx (PullContext, required): The running pull.
		record (dict, required): The QuickBooks record.

	Returns:
		str
	"""
	return (record.get("CurrencyRef") or {}).get("value") or frappe.get_cached_value("Company", ctx.company, "default_currency")


def is_internal_transfer(paid_from, paid_to):
	"""
	Whether ERPNext can book the movement as an Internal Transfer: both
	accounts are Bank or Cash accounts in the same currency.

	Parameters:
		paid_from (str, required): ERPNext account.
		paid_to (str, required): ERPNext account.

	Returns:
		bool
	"""
	accounts = [frappe.get_cached_value("Account", a, ["account_type", "account_currency"]) for a in (paid_from, paid_to)]
	return all(a and a[0] in MONEY_TYPES for a in accounts) and accounts[0][1] == accounts[1][1]


def internal_transfer(ctx, entity, record, paid_from, paid_to, label, amended_from=None):
	"""
	A draft Payment Entry (Internal Transfer) for the movement.

	Parameters:
		ctx (PullContext, required): The running pull.
		entity (str, required): QuickBooks entity.
		record (dict, required): The QuickBooks record.
		paid_from (str, required): ERPNext account the money leaves.
		paid_to (str, required): ERPNext account the money goes to.
		label (str, required): Words for the remark.
		amended_from (str, optional): The Payment Entry it amends.

	Returns:
		Document
	"""
	company_currency = frappe.get_cached_value("Company", ctx.company, "default_currency")
	account_currency = frappe.get_cached_value("Account", paid_from, "account_currency") or company_currency
	rate = 1 if account_currency == company_currency else (flt(record.get("ExchangeRate")) or 1)
	amount = flt(record.get("Amount"), 2)
	posting = getdate(record.get("TxnDate"))
	number = record.get("DocNumber") or f"QB-{entity}-{record['Id']}"
	pe = frappe.new_doc(DOCTYPE)
	pe.flags.from_quickbooks = True
	pe.flags.ignore_permissions = True
	pe.update({
		"payment_type": "Internal Transfer", "company": ctx.company, "posting_date": posting,
		"paid_from": paid_from, "paid_to": paid_to, "paid_amount": amount, "received_amount": amount,
		"source_exchange_rate": rate, "target_exchange_rate": rate,
		"reference_no": number, "reference_date": posting, "custom_remarks": 1,
		"remarks": " · ".join(x for x in (f"QuickBooks {label} {record.get('DocNumber') or record['Id']}",
			record.get("PrivateNote") or record.get("Memo")) if x),
		"quickbooks_id": str(record["Id"]), "quickbooks_entity": entity, "quickbooks_sync_token": str(record.get("SyncToken")),
		"quickbooks_doc_number": record.get("DocNumber"), "quickbooks_sync_status": "Synced",
	})
	if amended_from:
		pe.amended_from = amended_from
	pe.setup_party_account_field()
	pe.set_missing_values()
	pe.paid_amount, pe.received_amount = amount, amount
	pe.source_exchange_rate = pe.target_exchange_rate = rate
	return pe


def sales_tax_payments(api, since):
	"""
	QuickBooks sales tax payments changed since a datetime: Transfers that
	query and CDC don't list, found in the TransactionList report.

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		since (datetime, required): Changed after (the report filters by date).

	Returns:
		list: Transfer records, each with _qb_txn_type = "Sales Tax Payment".
	"""
	from frappe.utils import add_days, today

	from quickbooks_connector.pull import fetch as pull_fetch
	from quickbooks_connector.core.constants import MINOR_VERSION

	report = api.make_request("reports/TransactionList", params={"minorversion": MINOR_VERSION,
		"start_moddate": str(getdate(since)), "end_moddate": str(add_days(today(), 1)),
		"start_date": "2000-01-01", "end_date": str(add_days(today(), 3650))})
	out = []
	for qbo_id in report_ids(report.get("Rows") or {}, SALES_TAX_PAYMENT):
		record = pull_fetch.fetch_one(api, "Transfer", qbo_id)
		if record:
			out.append({**record, "_qb_txn_type": SALES_TAX_PAYMENT})
	return out


def report_ids(rows, txn_type):
	"""
	Ids of the report rows of one transaction type (column 2), sections included.

	Parameters:
		rows (dict, required): The report's Rows block.
		txn_type (str, required): Transaction type, e.g. "Sales Tax Payment".

	Returns:
		list: QuickBooks ids, in report order, without repeats.
	"""
	out = []
	for row in rows.get("Row") or []:
		if row.get("Rows"):
			out += [i for i in report_ids(row["Rows"], txn_type) if i not in out]
			continue
		cells = row.get("ColData") or []
		if len(cells) > 1 and cells[1].get("value") == txn_type and cells[1].get("id") and cells[1]["id"] not in out:
			out.append(cells[1]["id"])
	return out
