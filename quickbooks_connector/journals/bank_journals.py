# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""QuickBooks bank records pulled as ERPNext Journal Entries.

| QuickBooks                                   | ERPNext Journal Entry                          |
|----------------------------------------------|------------------------------------------------|
| Deposit                                      | Dr deposit-to bank (TotalAmt), Dr cash-back    |
|                                              | account; Cr Undeposited Funds for lines that   |
|                                              | deposit payments / sales receipts, Cr the      |
|                                              | line's own account for "other funds" lines     |
| Transfer that can't be a Payment Entry       | Dr to-account, Cr from-account                 |
| (sales tax payment to a tax liability,       |                                                |
| accounts in two currencies)                  |                                                |

Later pulls: a financial change (date, account, party, amount) cancels the
Journal Entry and submits an amendment; a memo-only change updates the
remark in place; a delete in QuickBooks (CDC) cancels it. Accounts: the
linked account (Account Links, Entity Map, same name), else one created
with its real type under the Account Type Map parent; when none can be
made the record is not pulled and a "Missing account" Sync Issue opens.

Runs inside the pull (flags.from_quickbooks), so no hook pushes back.
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate

DOCTYPE = "Journal Entry"
DOCTYPES = (DOCTYPE, "Payment Entry")
MEMO_FIELD = {DOCTYPE: "user_remark", "Payment Entry": "remarks"}
PARTY_TYPES = {"Customer": "Customer", "Vendor": "Supplier"}  # keys title-cased: deposits say "VENDOR"
PARTY_ACCOUNT_TYPES = ("Accounts Receivable", "Accounts Payable")
HOLDING_TXN_TYPES = ("Payment", "SalesReceipt", "RefundReceipt", "Transfer", "JournalEntry")


def apply(ctx, entity, record, make, label):
	"""
	Create, amend, update or skip the ERPNext document of a QuickBooks bank
	record (a Journal Entry, or a Payment Entry for transfers).

	Parameters:
		ctx (PullContext, required): The running pull.
		entity (str, required): QuickBooks entity ("Deposit", "Transfer").
		record (dict, required): The QuickBooks record.
		make (callable, required): make(previous) -> draft Document;
			previous is (doctype, name) of the document it replaces, or None.
		label (str, required): Words for the comment ("deposit").

	Returns:
		None
	"""
	reason = own_record(entity, record)
	if reason:
		ctx.note("skipped", entity, record, reason)
		return
	found = linked(entity, record["Id"])
	token = str(record.get("SyncToken"))
	if not found:
		new = make(None)
		submit(new, entity, record)
		ctx.note("created", entity, record, "created", new.name, doctype=new.doctype)
		return
	doctype, name, docstatus = found
	if docstatus != 1 or frappe.db.get_value(doctype, name, "quickbooks_sync_token") == token:
		ctx.note("skipped", entity, record, "already in ERPNext", name, doctype=doctype)
		return
	doc = frappe.get_doc(doctype, name)
	candidate = make((doctype, name))
	if fingerprint(doc) == fingerprint(candidate):
		memo = MEMO_FIELD[doctype]
		doc.db_set({"quickbooks_sync_token": token, memo: candidate.get(memo)})
		ctx.note("updated", entity, record, "edited in QuickBooks (memo only): updated in place", name, doctype=doctype)
		return
	cancel(doc)
	submit(candidate, entity, record)
	candidate.add_comment("Comment", _("Replaces {0}: the {1} was edited in QuickBooks.").format(name, label))
	ctx.note("updated", entity, record, "edited in QuickBooks: amended", candidate.name, doctype=candidate.doctype)


def amends(previous, doctype):
	"""
	The name to put in amended_from: only a document of the same doctype.

	Parameters:
		previous (tuple, optional): (doctype, name) of the replaced document.
		doctype (str, required): The doctype of the new draft.

	Returns:
		str | None
	"""
	return previous[1] if previous and previous[0] == doctype else None


def cancel_deleted(ctx, entity, record):
	"""
	The QuickBooks record was deleted (CDC) or voided: cancel its document.

	Parameters:
		ctx (PullContext, required): The running pull.
		entity (str, required): QuickBooks entity.
		record (dict, required): The record (at least Id).

	Returns:
		bool: True when a document was cancelled.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	found = linked(entity, record["Id"])
	if not found or found[2] != 1:
		return False
	doc = frappe.get_doc(found[0], found[1])
	cancel(doc)
	qb_entity_map.record(doc.doctype, doc.name, entity, record, "Pull", status="Deleted in QuickBooks")
	doc.add_comment("Comment", _("Cancelled because QuickBooks {0} {1} was deleted.").format(entity, record.get("Id")))
	ctx.note("updated", entity, record, "deleted in QuickBooks: cancelled", doc.name, doctype=doc.doctype)
	return True


def own_record(entity, record):
	"""
	Why the record must not be pulled (pushed from ERPNext or linked to
	another kind of document), or None.

	Parameters:
		entity (str, required): QuickBooks entity.
		record (dict, required): The QuickBooks record.

	Returns:
		str | None
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.core import push_registry as qb_push_registry

	row = qb_entity_map.get(entity, record["Id"])
	if row and (row.reference_doctype not in DOCTYPES or row.origin == "ERPNext"):
		return _("linked to {0} {1}").format(row.reference_doctype, row.reference_name)
	origin = qb_push_registry.pushed_from_erpnext(entity, record, DOCTYPES)
	if origin and not row:
		return _("pushed from ERPNext {0} {1} (push still saving its link)").format(*origin)
	return None


def linked(entity, qbo_id):
	"""
	The document pulled for this QuickBooks record.

	Parameters:
		entity (str, required): QuickBooks entity.
		qbo_id (str, required): QuickBooks id.

	Returns:
		tuple | None: (doctype, name, docstatus), a submitted one first.
	"""
	for docstatus in (1, 0, 2):
		for doctype in DOCTYPES:
			name = frappe.db.get_value(doctype, {"quickbooks_entity": entity, "quickbooks_id": str(qbo_id),
				"docstatus": docstatus}, "name", order_by="creation desc")
			if name:
				return doctype, name, docstatus
	return None


def build(ctx, entity, record, lines_fn, label, amended_from=None):
	"""
	A draft Journal Entry for the record.

	Parameters:
		ctx (PullContext, required): The running pull.
		entity (str, required): QuickBooks entity.
		record (dict, required): The QuickBooks record.
		lines_fn (callable, required): (ctx, record, currency) -> list of
			(account, debit, credit, party_type, party) in the record currency.
		label (str, required): Words for the remark.
		amended_from (str, optional): The Journal Entry it amends.

	Returns:
		Document
	"""
	company_currency = frappe.get_cached_value("Company", ctx.company, "default_currency")
	currency = (record.get("CurrencyRef") or {}).get("value") or company_currency
	rate = flt(record.get("ExchangeRate")) or 1
	je = frappe.new_doc(DOCTYPE)
	je.flags.from_quickbooks = True
	je.flags.ignore_permissions = True
	je.update({
		"company": ctx.company, "voucher_type": "Bank Entry", "posting_date": getdate(record.get("TxnDate")),
		"cheque_no": record.get("DocNumber") or f"QB-{entity}-{record['Id']}", "cheque_date": getdate(record.get("TxnDate")),
		"user_remark": " · ".join(x for x in (f"QuickBooks {label} {record.get('DocNumber') or record['Id']}",
			record.get("PrivateNote") or record.get("Memo")) if x),
		"quickbooks_id": str(record["Id"]), "quickbooks_entity": entity, "quickbooks_sync_token": str(record.get("SyncToken")),
		"quickbooks_doc_number": record.get("DocNumber"), "quickbooks_sync_status": "Synced",
	})
	if amended_from:
		je.amended_from = amended_from
	for account, debit, credit, party_type, party in lines_fn(ctx, record, currency):
		if flt(debit, 2) or flt(credit, 2):
			je.append("accounts", row(ctx, account, debit, credit, party_type, party, currency, company_currency, rate))
	if not je.accounts:
		frappe.throw(_("QuickBooks {0} {1} has no lines ERPNext can use").format(entity, record.get("Id")))
	if any(flt(r.exchange_rate) != 1 for r in je.accounts):
		je.multi_currency = 1
	return je


def row(ctx, account, debit, credit, party_type, party, currency, company_currency, rate):
	"""
	One Journal Entry row; amounts are in the record currency.

	Parameters:
		ctx (PullContext, required): The running pull.
		account (str, required): ERPNext account.
		debit (float, required): Debit in the record currency.
		credit (float, required): Credit in the record currency.
		party_type (str, optional): Customer or Supplier.
		party (str, optional): The party.
		currency (str, required): Record currency.
		company_currency (str, required): Company currency.
		rate (float, required): QuickBooks exchange rate.

	Returns:
		dict
	"""
	account_currency = frappe.get_cached_value("Account", account, "account_currency") or company_currency
	if account_currency == currency:
		factor, exchange_rate = 1, rate if currency != company_currency else 1
	elif account_currency == company_currency:
		factor, exchange_rate = rate, 1
	else:
		frappe.throw(_("QuickBooks amount in {0} but account {1} is in {2}").format(currency, account, account_currency))
	out = {"account": account, "exchange_rate": exchange_rate,
		"debit_in_account_currency": flt(flt(debit) * factor, 2), "credit_in_account_currency": flt(flt(credit) * factor, 2)}
	if party:
		out.update({"party_type": party_type, "party": party})
	if frappe.get_cached_value("Account", account, "report_type") == "Profit and Loss":
		out["cost_center"] = frappe.get_cached_value("Company", ctx.company, "cost_center")
	return out


def account_for(ctx, ref, currency, party_type=None, party=None):
	"""
	The ERPNext account of a QuickBooks AccountRef: the party account for
	A/R and A/P, the linked account, else one created with its real type.

	Parameters:
		ctx (PullContext, required): The running pull.
		ref (dict, required): QuickBooks AccountRef.
		currency (str, required): The record currency.
		party_type (str, optional): For A/R and A/P lines.
		party (str, optional): For A/R and A/P lines.

	Returns:
		str: Account name. Throws "Missing account: ..." when there is none.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.payments import accounts as qb_payment_accounts
	from quickbooks_connector.masters import accounts as qb_accounts

	qbo = qb_accounts.qbo_account(ctx, str(ref["value"]))
	if qbo.get("AccountType") in PARTY_ACCOUNT_TYPES:
		if not party:
			frappe.throw(_("Missing party: QuickBooks line on {0} has no customer or vendor").format(ref.get("name")))
		from quickbooks_connector.journals import pull as qb_journal_pull

		return getattr(qb_journal_pull, "__party_account")(ctx, party_type, party, currency)
	linked_money = qb_payment_accounts.linked_account(ctx.settings, ctx.company, ref, currency)
	if linked_money:
		return linked_money
	mapped = frappe.db.get_value(qb_entity_map.DOCTYPE, {"qbo_entity": "Account", "qbo_id": str(ref["value"]),
		"reference_doctype": "Account", "status": "Linked"}, "reference_name")
	if mapped and frappe.db.get_value("Account", mapped, "company") == ctx.company:
		return mapped
	try:
		return qb_accounts.ensure_account(ctx, ref)
	except Exception as e:
		frappe.clear_messages()
		frappe.throw(_("Missing account: QuickBooks account {0} has no ERPNext account and none could be made ({1}). "
			"Fix the parent group in Quickbooks Setting or link the account in Account Links; the next pull tries again.").format(
			ref.get("name") or ref.get("value"), str(e)[:200]))


def undeposited_account(ctx, currency):
	"""
	The ERPNext account linked to QuickBooks Undeposited Funds.

	Parameters:
		ctx (PullContext, required): The running pull.
		currency (str, required): The record currency.

	Returns:
		str
	"""
	from quickbooks_connector.payments import accounts as qb_payment_accounts

	ref = qb_payment_accounts.undeposited_ref(ctx)
	if not ref:
		frappe.throw(_("Missing account: Undeposited Funds not found in QuickBooks"))
	return account_for(ctx, ref, currency)


def party_of(ctx, entity_ref):
	"""
	The ERPNext party of a QuickBooks Entity ({Type, EntityRef}) or EntityRef
	with type (Customer / Vendor only).

	Parameters:
		ctx (PullContext, required): The running pull.
		entity_ref (dict, optional): {"type": ..., "value": ..., "name": ...}.

	Returns:
		tuple: (party_type, party) or (None, None).
	"""
	from quickbooks_connector.pull.specs import SPECS

	if not entity_ref:
		return None, None
	from quickbooks_connector.masters import employee_party

	employee = employee_party.party(ctx, entity_ref)
	if employee:
		return employee
	party_type = PARTY_TYPES.get((entity_ref.get("type") or entity_ref.get("Type") or "").title())
	if not party_type:
		return None, None
	ref = entity_ref.get("EntityRef") or entity_ref
	spec = SPECS["Invoice"] if party_type == "Customer" else SPECS["Bill"]
	return party_type, ctx.ensure_party(spec, ref)


def fingerprint(doc):
	"""
	What a financial edit changes: date and each row's account, party and
	amounts (Journal Entry), or accounts and amounts (Payment Entry).

	Parameters:
		doc (Document, required): A Journal Entry or Payment Entry.

	Returns:
		tuple
	"""
	if doc.doctype == "Payment Entry":
		return (doc.doctype, str(getdate(doc.posting_date)), doc.payment_type, doc.paid_from, doc.paid_to, doc.party_type or "",
			doc.party or "", round(flt(doc.paid_amount), 2), round(flt(doc.received_amount), 2))
	rows = sorted((r.account, r.party_type or "", r.party or "", round(flt(r.debit_in_account_currency), 2),
		round(flt(r.credit_in_account_currency), 2)) for r in doc.accounts)
	return doc.doctype, str(getdate(doc.posting_date)), tuple(rows)


def submit(doc, entity, record):
	"""
	Insert and submit the pulled document and record it in the Entity Map.

	Parameters:
		doc (Document, required): The draft Journal Entry or Payment Entry.
		entity (str, required): QuickBooks entity.
		record (dict, required): The QuickBooks record.

	Returns:
		None
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.core.sync_log import log_action

	doc.insert(ignore_permissions=True)
	doc.submit()
	qb_entity_map.record(doc.doctype, doc.name, entity, record, "Pull", origin="QuickBooks")
	log_action(f"QuickBooks {entity} -> ERPNext {doc.doctype}", {"qb_id": record.get("Id"), "document": doc.name},
		status="Success", entity_type=entity, entity_id=record.get("Id"))


def cancel(doc):
	"""
	Cancel a pulled document without calling QuickBooks.

	Parameters:
		doc (Document, required): The Journal Entry or Payment Entry.

	Returns:
		None
	"""
	doc.flags.from_quickbooks = True
	doc.flags.ignore_permissions = True
	doc.cancel()


# ------------------------------------------------------------------ Deposit


def deposit_lines(ctx, record, currency):
	"""
	Journal rows of a QuickBooks Deposit, in the deposit currency.

	Parameters:
		ctx (PullContext, required): The running pull.
		record (dict, required): The QuickBooks Deposit.
		currency (str, required): The deposit currency.

	Returns:
		list: (account, debit, credit, party_type, party).
	"""
	out = [(account_for(ctx, record["DepositToAccountRef"], currency), flt(record.get("TotalAmt")), 0, None, None)]
	cash_back = record.get("CashBack") or {}
	if flt(cash_back.get("Amount")):
		out.append((account_for(ctx, cash_back["AccountRef"], currency), flt(cash_back["Amount"]), 0, None, None))
	held = 0.0
	for line in record.get("Line", []):
		amount = flt(line.get("Amount"))
		if not amount:
			continue
		if any(t.get("TxnType") in HOLDING_TXN_TYPES for t in line.get("LinkedTxn") or []):
			held += amount
			continue
		detail = line.get("DepositLineDetail") or {}
		if not detail.get("AccountRef"):
			frappe.throw(_("Missing account: QuickBooks deposit {0} has a line without an account").format(record.get("Id")))
		party_type, party = party_of(ctx, detail.get("Entity"))
		account = account_for(ctx, detail["AccountRef"], currency, party_type, party)
		if not frappe.get_cached_value("Account", account, "account_type") in ("Receivable", "Payable"):
			party_type = party = None
		out.append((account, 0, amount, party_type, party) if amount > 0 else (account, -amount, 0, party_type, party))
	if held:
		out.append((undeposited_account(ctx, currency), 0, held, None, None))
	return out


def apply_deposit(ctx, record):
	"""
	Pull a QuickBooks Deposit (PullContext.apply).

	Parameters:
		ctx (PullContext, required): The running pull.
		record (dict, required): The QuickBooks Deposit.

	Returns:
		None
	"""
	label = _("deposit")
	apply(ctx, "Deposit", record, lambda previous: build(ctx, "Deposit", record, deposit_lines, label,
		amended_from=amends(previous, DOCTYPE)), label)
