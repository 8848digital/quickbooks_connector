"""QuickBooks JournalEntry -> ERPNext Journal Entry (pull side).

| QuickBooks                         | ERPNext                                     |
|------------------------------------|---------------------------------------------|
| new JournalEntry                   | Journal Entry, submitted                    |
| edited, financial change           | cancel + amend (new Journal Entry)          |
| edited, no financial change        | sync token updated                          |
| deleted (CDC)                      | Journal Entry cancelled                     |
| journal of a Payment Entry         | skipped                                     |
| (deduction or advance)             |                                             |

A JournalEntry pushed from ERPNext (Entity Map origin ERPNext, #78):

| QuickBooks                         | ERPNext                                     |
|------------------------------------|---------------------------------------------|
| same SyncToken as the last push    | skipped (our own push)                      |
| edited, no financial change        | sync token updated                          |
| edited, financial change           | cancel + amend; the rows QuickBooks did not |
|                                    | change keep their ERPNext account, cost     |
|                                    | center and remark; stays origin ERPNext     |
| edited, a row references a document| Sync Issue (Has Payments): amend manually   |
| deleted / voided                   | qb_deleted (the "deleted or voided" setting)|

For a pushed journal the change check compares in QuickBooks terms (account
id, party id, posting type, amount in the journal currency), so two ERPNext
accounts linked to one QuickBooks account do not read as a change.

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

from quickbooks_connector.core import push_registry as qb_push_registry
from quickbooks_connector.masters import classes as qb_classes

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
	pushed = __pushed_row(record)
	if pushed:
		__apply_pushed(ctx, record, pushed.reference_name)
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
	from quickbooks_connector.core import entity_map as qb_entity_map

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
	from quickbooks_connector.core import entity_map as qb_entity_map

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
	from quickbooks_connector.core import entity_map as qb_entity_map

	row = qb_entity_map.get(ENTITY, record["Id"])
	if not row:
		return None
	if row.reference_doctype == "Payment Entry":
		return _("journal of Payment Entry {0} (deduction or advance)").format(row.reference_name)
	return None


def __pushed_row(record):
	"""
	The Entity Map row of a JournalEntry pushed from an ERPNext Journal Entry,
	or None.

	Parameters:
		record (dict, required): The QuickBooks JournalEntry.

	Returns:
		Document | None: The Entity Map row.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	row = qb_entity_map.get(ENTITY, record["Id"])
	if row and row.reference_doctype == DOCTYPE and row.origin != "QuickBooks":
		return row
	return None


def __apply_pushed(ctx, record, name):
	"""
	A JournalEntry pushed from ERPNext came back in the pull: skip our own
	push, update the token, ask for a manual amend, or cancel and amend.

	Parameters:
		ctx (PullContext, required): The pull context.
		record (dict, required): The QuickBooks JournalEntry.
		name (str, required): The ERPNext Journal Entry it was pushed from.

	Returns:
		None
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	token = str(record.get("SyncToken"))
	values = frappe.db.get_value(DOCTYPE, name, ["docstatus", "quickbooks_sync_token"], as_dict=True)
	if not values or values.docstatus != 1 or values.quickbooks_sync_token == token \
			or qb_entity_map.is_own_push(ENTITY, record):
		ctx.note("skipped", ENTITY, record, _("own push from ERPNext Journal Entry {0}").format(name))
		return
	doc = frappe.get_doc(DOCTYPE, name)
	if __same_in_quickbooks(ctx, doc, record) and not qb_classes.changes(doc, record, ctx):
		doc.db_set("quickbooks_sync_token", token)
		qb_entity_map.record(DOCTYPE, name, ENTITY, record, "Pull")
		ctx.note("updated", ENTITY, record, "edited in QuickBooks (not financial): token updated", name, doctype=DOCTYPE)
		return
	if __references_documents(doc):
		__ask_manual_amend(ctx, doc, record, token)
		return
	candidate = build(ctx, record, amended_from=name)
	__keep_erpnext_values(ctx, doc, candidate, record)
	__cancel(doc)
	__submit(candidate, record, origin="ERPNext")
	candidate.add_comment("Comment", _("Replaces {0}: the journal entry was edited in QuickBooks.").format(name))
	doc.add_comment("Comment", _("Cancelled and replaced by {0}: QuickBooks JournalEntry {1} was edited in "
		"QuickBooks.").format(candidate.name, record.get("Id")))
	ctx.note("updated", ENTITY, record, "edited in QuickBooks: amended", candidate.name, doctype=DOCTYPE)


def __same_in_quickbooks(ctx, doc, record):
	"""
	Whether the QuickBooks JournalEntry still has the date and the lines the
	push sent for the Journal Entry. Compared in QuickBooks terms; when an
	account has no QuickBooks match, the ERPNext rows are compared instead.

	Parameters:
		ctx (PullContext, required): The pull context.
		doc (Document, required): The ERPNext Journal Entry.
		record (dict, required): The QuickBooks JournalEntry.

	Returns:
		bool: True when nothing financial changed.
	"""
	if record.get("TxnDate") and getdate(record["TxnDate"]) != getdate(doc.posting_date):
		return False
	try:
		ours = sorted(__erpnext_lines(ctx, doc))
	except frappe.ValidationError:
		frappe.clear_messages()
		return fingerprint(doc) == fingerprint(build(ctx, record))
	theirs = sorted(__qbo_line_key(line) for line in __journal_lines(record))
	if len(ours) != len(theirs):
		return False
	return all(a[:3] == b[:3] and abs(a[3] - b[3]) <= 0.011 for a, b in zip(ours, theirs))


def __erpnext_lines(ctx, doc):
	"""
	The QuickBooks lines the push makes for a Journal Entry, as comparable
	keys (qb_journal_push.__lines: company-currency rows of a foreign journal
	are divided by its rate).

	Parameters:
		ctx (PullContext, required): The pull context.
		doc (Document, required): The Journal Entry.

	Returns:
		list: (account id, party id, posting type, amount) per row with an amount.
	"""
	from quickbooks_connector.journals import push as qb_journal_push

	currency, rate = getattr(qb_journal_push, "__currency")(doc)
	lines = []
	for row in doc.accounts:
		debit, credit = flt(row.debit_in_account_currency, 2), flt(row.credit_in_account_currency, 2)
		if not (debit or credit):
			continue
		amount = debit or credit
		if currency and row.account_currency != currency:
			amount = flt(amount / rate, 2)
		lines.append((__qbo_account_id(ctx, row.account), __party_id(row), "Debit" if debit else "Credit", amount))
	return lines


def __journal_lines(record):
	"""
	The lines of a QuickBooks JournalEntry that become Journal Entry rows (the
	ones build() uses, in the same order).

	Parameters:
		record (dict, required): The QuickBooks JournalEntry.

	Returns:
		list: The lines.
	"""
	return [line for line in record.get("Line", []) if line.get("DetailType") == "JournalEntryLineDetail"
		and line.get("JournalEntryLineDetail") and flt(line.get("Amount"))]


def __qbo_line_key(line):
	"""
	A QuickBooks journal line as a comparable key.

	Parameters:
		line (dict, required): A JournalEntryLineDetail line.

	Returns:
		tuple: (account id, party id, posting type, amount).
	"""
	detail = line["JournalEntryLineDetail"]
	party = ((detail.get("Entity") or {}).get("EntityRef") or {}).get("value")
	return (str((detail.get("AccountRef") or {}).get("value")), str(party or ""), detail.get("PostingType"),
		flt(line.get("Amount"), 2))


def __qbo_account_id(ctx, account):
	"""
	The QuickBooks account id the push uses for an ERPNext account (no new
	QuickBooks account is created).

	Parameters:
		ctx (PullContext, required): The pull context.
		account (str, required): The ERPNext account.

	Returns:
		str: The QuickBooks account id.
	"""
	from quickbooks_connector.masters import accounts as qb_accounts

	return str(qb_accounts.qbo_account_for(ctx.api, ctx.settings, account, create=False)["Id"])


def __party_id(row):
	"""
	The QuickBooks id of a Journal Entry row's customer or supplier.

	Parameters:
		row (Document, required): The Journal Entry Account row.

	Returns:
		str: The id, or "" for a row without a party.
	"""
	if row.party_type == "Employee":
		from quickbooks_connector.masters import employee_party

		return employee_party.party_id(row)
	if not (row.party_type in ("Customer", "Supplier") and row.party):
		return ""
	return str(frappe.db.get_value(row.party_type, row.party, "quickbooks_id") or "")


def __references_documents(doc):
	"""
	Whether a row of the Journal Entry references another document (an
	invoice, a bill, an order): QuickBooks links those with a $0 payment that
	an amendment from the pull would not keep.

	Parameters:
		doc (Document, required): The Journal Entry.

	Returns:
		bool: True when a row has a reference.
	"""
	return any(row.reference_type and row.reference_name for row in doc.accounts)


def __ask_manual_amend(ctx, doc, record, token):
	"""
	A pushed Journal Entry that references documents was edited in
	QuickBooks: store the token, add a comment and open a Sync Issue.

	Parameters:
		ctx (PullContext, required): The pull context.
		doc (Document, required): The Journal Entry.
		record (dict, required): The QuickBooks JournalEntry.
		token (str, required): Its SyncToken.

	Returns:
		None
	"""
	from quickbooks_connector.core import issues as qb_issues

	message = _("QuickBooks JournalEntry {0} was edited in QuickBooks, but {1} references other documents, so it "
		"was not amended automatically. Amend it in ERPNext to match QuickBooks.").format(record.get("Id"), doc.name)
	doc.db_set("quickbooks_sync_token", token)
	doc.add_comment("Comment", message)
	qb_issues.record_failure("Pull", message, entity=ENTITY, qbo_id=record.get("Id"), doc_number=record.get("DocNumber"),
		reference_doctype=DOCTYPE, reference_name=doc.name, operation="Update", status="Partial",
		error_type="Has Payments")
	ctx.note("skipped", ENTITY, record, "edited in QuickBooks but references documents: needs manual amend", doc.name,
		doctype=DOCTYPE)


def __keep_erpnext_values(ctx, doc, candidate, record):
	"""
	Copy to the amendment what QuickBooks does not hold: the remark, the
	voucher type and reference, and per row the ERPNext account, project and
	remark of the original row on the same QuickBooks account, party and
	side. The cost center too, unless classes are synced and QuickBooks set,
	changed or removed the class (qb_classes.keeps_cost_center).

	Parameters:
		ctx (PullContext, required): The pull context.
		doc (Document, required): The original Journal Entry.
		candidate (Document, required): The amendment; changed in place.
		record (dict, required): The QuickBooks JournalEntry.

	Returns:
		None
	"""
	for field in ("voucher_type", "user_remark", "cheque_no", "cheque_date", "mode_of_payment"):
		if doc.get(field):
			candidate.set(field, doc.get(field))
	free = []
	for row in doc.accounts:
		try:
			free.append(((__qbo_account_id(ctx, row.account), __party_id(row),
				"Debit" if flt(row.debit_in_account_currency) else "Credit"), row))
		except frappe.ValidationError:
			frappe.clear_messages()
	for new, line in zip(candidate.accounts, __journal_lines(record)):
		key = __qbo_line_key(line)[:3]
		match = next((pair for pair in free if pair[0] == key), None)
		if not match:
			continue
		free.remove(match)
		old = match[1]
		if (old.account_currency or "") == (frappe.get_cached_value("Account", new.account, "account_currency") or ""):
			new.account = old.account
		for field in ("project", "user_remark"):
			if old.get(field):
				new.set(field, old.get(field))
		if old.get("cost_center") and qb_classes.keeps_cost_center(old.cost_center,
				line.get("JournalEntryLineDetail"), ctx):
			new.cost_center = old.cost_center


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
	from quickbooks_connector.masters import employee_party
	from quickbooks_connector.pull.specs import SPECS

	entity = detail.get("Entity") or {}
	employee = employee_party.party(ctx, entity)
	if employee:
		return employee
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
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.masters import accounts as qb_accounts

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
		from quickbooks_connector.core import currency as qb_currency

		return qb_currency.party_account(party_type, party, ctx.company, currency)
	return get_party_account(party_type, party, ctx.company)


def __submit(je, record, origin="QuickBooks"):
	"""
	Insert and submit a pulled Journal Entry and record it.

	Parameters:
		je (Document, required): The draft Journal Entry.
		record (dict, required): The QuickBooks JournalEntry.
		origin (str, optional): Entity Map origin of a new row: QuickBooks
			(default) or ERPNext (an amendment of a pushed Journal Entry).

	Returns:
		None
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.core.sync_log import log_action

	je.insert(ignore_permissions=True)
	je.submit()
	qb_entity_map.record(DOCTYPE, je.name, ENTITY, record, "Pull", origin=origin)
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
