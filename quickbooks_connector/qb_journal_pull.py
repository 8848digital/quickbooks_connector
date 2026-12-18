"""QuickBooks JournalEntry -> ERPNext Journal Entry (pull side).

| QuickBooks                         | ERPNext                                     |
|------------------------------------|---------------------------------------------|
| new JournalEntry                   | Journal Entry, submitted                    |
| edited, financial change           | cancel + amend (new Journal Entry)          |
| edited, no financial change        | sync token updated                          |
| deleted (CDC)                      | Journal Entry cancelled                     |
| our own (pushed JE, deduction or   | skipped                                     |
| advance journal of a Payment Entry)|                                             |

Accounts: Entity Map first, then the party's account for A/R and A/P lines,
then qb_accounts.ensure_account. A/R and A/P lines carry the party from the
line Entity (Customer / Vendor). A financial change is any change of date,
currency, account, party or amount on a line.

Runs inside the pull (flags.from_quickbooks), so the Journal Entry hooks do
not push back.
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate

from quickbooks_connector import qb_classes, qb_push_registry

ENTITY = "JournalEntry"
DOCTYPE = "Journal Entry"
PARTY_TYPES = {"Customer": "Customer", "Vendor": "Supplier"}
PARTY_ACCOUNT_TYPES = ("Accounts Receivable", "Accounts Payable")


def apply_journal(ctx, record):
	"""
	Create, amend or skip the ERPNext Journal Entry for a QuickBooks
	JournalEntry.

	Parameters:
		ctx (PullContext, required): The pull context.
		record (dict, required): The QuickBooks JournalEntry.

	Returns:
		None
	"""
	skip = __own_journal(record)
	if skip:
		ctx.note("skipped", ENTITY, record, skip)
		return
	found = linked(record["Id"])
	token = str(record.get("SyncToken"))
	if not found:
		origin = qb_push_registry.pushed_from_erpnext(ENTITY, record)
		if origin:
			ctx.note("skipped", ENTITY, record, _("pushed from ERPNext {0} {1} (push still saving its link)").format(*origin))
			return
		new = build(ctx, record)
		__submit(new, record)
		ctx.note("created", ENTITY, record, "created", new.name, doctype=DOCTYPE)
		return
	name, docstatus = found
	if docstatus != 1 or frappe.db.get_value(DOCTYPE, name, "quickbooks_sync_token") == token:
		ctx.note("skipped", ENTITY, record, "already in ERPNext", name, doctype=DOCTYPE)
		return
	doc = frappe.get_doc(DOCTYPE, name)
	candidate = build(ctx, record, amended_from=name)
	if fingerprint(doc) == fingerprint(candidate) and not qb_classes.changes(doc, record, ctx):
		doc.db_set("quickbooks_sync_token", token)
		ctx.note("updated", ENTITY, record, "edited in QuickBooks (not financial): token updated", name, doctype=DOCTYPE)
		return
	__cancel(doc)
	__submit(candidate, record)
	candidate.add_comment("Comment", _("Replaces {0}: the journal entry was edited in QuickBooks.").format(name))
	ctx.note("updated", ENTITY, record, "edited in QuickBooks: amended", candidate.name, doctype=DOCTYPE)


def cancel_deleted(ctx, record):
	"""
	QuickBooks JournalEntry deleted (CDC): cancel its pulled Journal Entry.

	Parameters:
		ctx (PullContext, required): The pull context.
		record (dict, required): The CDC record (Id, status Deleted).

	Returns:
		None
	"""
	from quickbooks_connector import qb_entity_map

	found = linked(record["Id"])
	if not found or found[1] != 1:
		return
	doc = frappe.get_doc(DOCTYPE, found[0])
	__cancel(doc)
	doc.db_set("quickbooks_sync_token", None)
	qb_entity_map.record(DOCTYPE, doc.name, ENTITY, record, "Pull", status="Deleted in QuickBooks")
	doc.add_comment("Comment", _("Cancelled because the journal entry was deleted in QuickBooks (Id {0}).").format(record.get("Id")))
	ctx.note("updated", ENTITY, record, "deleted in QuickBooks: cancelled", doc.name, doctype=DOCTYPE)


def linked(record_id):
	"""
	The Journal Entry the pull made for this QuickBooks JournalEntry.

	Parameters:
		record_id (str, required): QuickBooks JournalEntry id.

	Returns:
		tuple | None: (name, docstatus), the submitted one first.
	"""
	for docstatus in (1, 2):
		name = frappe.db.get_value(DOCTYPE, {"quickbooks_id": str(record_id), "quickbooks_entity": ENTITY,
			"docstatus": docstatus}, "name", order_by="creation desc")
		if name:
			return name, docstatus
	from quickbooks_connector import qb_entity_map

	row = qb_entity_map.linked_document(ENTITY, record_id, (DOCTYPE,))
	return row[1:] if row else None


def build(ctx, record, amended_from=None):
	"""
	A draft Journal Entry for the QuickBooks JournalEntry.

	Parameters:
		ctx (PullContext, required): The pull context.
		record (dict, required): The QuickBooks JournalEntry.
		amended_from (str, optional): The Journal Entry it amends.

	Returns:
		Document: The unsaved Journal Entry.
	"""
	company_currency = frappe.get_cached_value("Company", ctx.company, "default_currency")
	currency = (record.get("CurrencyRef") or {}).get("value") or company_currency
	rate = flt(record.get("ExchangeRate")) or 1
	je = frappe.new_doc(DOCTYPE)
	je.flags.from_quickbooks = True
	je.flags.ignore_permissions = True
	je.update({
		"company": ctx.company, "voucher_type": "Journal Entry", "posting_date": getdate(record.get("TxnDate")),
		"user_remark": " · ".join(x for x in (f"QuickBooks journal entry {record.get('DocNumber') or record['Id']}",
			record.get("PrivateNote")) if x),
		"quickbooks_id": str(record["Id"]), "quickbooks_entity": ENTITY, "quickbooks_sync_token": str(record.get("SyncToken")),
		"quickbooks_doc_number": record.get("DocNumber"), "quickbooks_sync_status": "Synced",
	})
	if amended_from:
		je.amended_from = amended_from
	for line in record.get("Line", []):
		detail = line.get("JournalEntryLineDetail")
		if line.get("DetailType") != "JournalEntryLineDetail" or not detail or not flt(line.get("Amount")):
			continue
		je.append("accounts", __row(ctx, detail, flt(line["Amount"]), currency, company_currency, rate))
	if not je.accounts:
		frappe.throw(_("QuickBooks journal entry {0} has no lines ERPNext can use").format(record.get("Id")))
	if any(flt(r.exchange_rate) != 1 for r in je.accounts):
		je.multi_currency = 1
	return je


def fingerprint(je):
	"""
	The financial content of a Journal Entry: date and each row's account,
	party and amounts.

	Parameters:
		je (Document, required): A Journal Entry.

	Returns:
		tuple: Comparable fingerprint.
	"""
	rows = sorted((r.account, r.party_type or "", r.party or "", round(flt(r.debit_in_account_currency), 2),
		round(flt(r.credit_in_account_currency), 2)) for r in je.accounts)
	return str(getdate(je.posting_date)), tuple(rows)


def __own_journal(record):
	"""
	Why the JournalEntry is ours and must not be pulled, or None.

	Parameters:
		record (dict, required): The QuickBooks JournalEntry.

	Returns:
		str | None: The skip reason.
	"""
	from quickbooks_connector import qb_entity_map

	row = qb_entity_map.get(ENTITY, record["Id"])
	if not row:
		return None
	if row.reference_doctype == "Payment Entry":
		return _("journal of Payment Entry {0} (deduction or advance)").format(row.reference_name)
	if row.reference_doctype == DOCTYPE and row.origin != "QuickBooks":
		return _("own push from ERPNext Journal Entry {0}").format(row.reference_name)
	return None


def __row(ctx, detail, amount, currency, company_currency, rate):
	"""
	One Journal Entry row for a QuickBooks journal line.

	Parameters:
		ctx (PullContext, required): The pull context.
		detail (dict, required): JournalEntryLineDetail.
		amount (float, required): Line amount in the journal currency.
		currency (str, required): The journal currency.
		company_currency (str, required): The company currency.
		rate (float, required): QuickBooks exchange rate.

	Returns:
		dict: The row.
	"""
	party_type, party = __party(ctx, detail)
	account = __account(ctx, detail, party_type, party, currency)
	account_currency = frappe.get_cached_value("Account", account, "account_currency") or company_currency
	if account_currency == currency:
		factor, exchange_rate = 1, rate if currency != company_currency else 1
	elif account_currency == company_currency:
		factor, exchange_rate = rate, 1
	else:
		frappe.throw(_("QuickBooks journal line in {0} but account {1} is in {2}").format(currency, account, account_currency))
	debit = detail.get("PostingType") == "Debit"
	row = {"account": account, "exchange_rate": exchange_rate,
		"debit_in_account_currency": flt(amount * factor, 2) if debit else 0,
		"credit_in_account_currency": 0 if debit else flt(amount * factor, 2)}
	if party:
		row.update({"party_type": party_type, "party": party})
	if frappe.get_cached_value("Account", account, "report_type") == "Profit and Loss":
		row["cost_center"] = frappe.get_cached_value("Company", ctx.company, "cost_center")
	return qb_classes.apply_to_journal_row(row, detail, ctx)


def __party(ctx, detail):
	"""
	The ERPNext party of a journal line (Customer / Vendor entity only).

	Parameters:
		ctx (PullContext, required): The pull context.
		detail (dict, required): JournalEntryLineDetail.

	Returns:
		tuple: (party_type, party) or (None, None).
	"""
	from quickbooks_connector.qb_pull import SPECS

	entity = detail.get("Entity") or {}
	party_type = PARTY_TYPES.get(entity.get("Type"))
	if not party_type or not entity.get("EntityRef"):
		return None, None
	spec = SPECS["Invoice"] if party_type == "Customer" else SPECS["Bill"]
	return party_type, ctx.ensure_party(spec, entity["EntityRef"])


def __account(ctx, detail, party_type, party, currency):
	"""
	The ERPNext account for a journal line's AccountRef.

	Parameters:
		ctx (PullContext, required): The pull context.
		detail (dict, required): JournalEntryLineDetail.
		party_type (str, optional): Line party type.
		party (str, optional): Line party.
		currency (str, required): The journal currency.

	Returns:
		str: Account name.
	"""
	from quickbooks_connector import qb_accounts, qb_entity_map

	ref = detail["AccountRef"]
	if qb_accounts.qbo_account(ctx, ref["value"]).get("AccountType") in PARTY_ACCOUNT_TYPES:
		if not party:
			frappe.throw(_("QuickBooks journal line on {0} has no customer or vendor").format(ref.get("name")))
		return __party_account(ctx, party_type, party, currency)
	mapped = frappe.db.get_value(qb_entity_map.DOCTYPE, {"qbo_entity": "Account", "qbo_id": str(ref["value"]),
		"reference_doctype": "Account", "status": "Linked"}, "reference_name")
	if mapped and frappe.db.get_value("Account", mapped, "company") == ctx.company:
		return mapped
	return qb_accounts.ensure_account(ctx, ref)


def __party_account(ctx, party_type, party, currency):
	"""
	The party's receivable / payable account in the journal currency.

	Parameters:
		ctx (PullContext, required): The pull context.
		party_type (str, required): Customer or Supplier.
		party (str, required): The party.
		currency (str, required): The journal currency.

	Returns:
		str: Account name.
	"""
	from erpnext.accounts.party import get_party_account

	if currency != frappe.get_cached_value("Company", ctx.company, "default_currency"):
		from quickbooks_connector import qb_currency

		return qb_currency.party_account(party_type, party, ctx.company, currency)
	return get_party_account(party_type, party, ctx.company)


def __submit(je, record):
	"""
	Insert and submit a pulled Journal Entry and record it.

	Parameters:
		je (Document, required): The draft Journal Entry.
		record (dict, required): The QuickBooks JournalEntry.

	Returns:
		None
	"""
	from quickbooks_connector import qb_entity_map
	from quickbooks_connector.api import log_action

	je.insert(ignore_permissions=True)
	je.submit()
	qb_entity_map.record(DOCTYPE, je.name, ENTITY, record, "Pull", origin="QuickBooks")
	log_action("QuickBooks JournalEntry -> ERPNext Journal Entry", {"qb_id": record.get("Id"), "journal_entry": je.name,
		"lines": len(je.accounts)}, status="Success", entity_type=ENTITY, entity_id=record.get("Id"))


def __cancel(doc):
	"""
	Cancel a pulled Journal Entry without calling QuickBooks.

	Parameters:
		doc (Document, required): The Journal Entry.

	Returns:
		None
	"""
	doc.flags.from_quickbooks = True
	doc.flags.ignore_permissions = True
	doc.cancel()
