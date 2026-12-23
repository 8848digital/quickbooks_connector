"""ERPNext Journal Entry -> QuickBooks JournalEntry (push).

| ERPNext Journal Entry                              | QuickBooks                                  |
|----------------------------------------------------|---------------------------------------------|
| voucher types in PUSHED_TYPES                      | JournalEntry, one line per account row      |
| row with a Customer / Supplier                     | line with Entity (required on A/R and A/P)  |
| rows referencing invoices / bills / notes          | + a $0 Payment / BillPayment linking them   |
|                                                    |   to the JournalEntry ("Reference Link")    |
| system Credit / Debit Note (Payment Reconciliation | only a $0 Payment / BillPayment linking the |
| of a credit note against an invoice)               | note and the invoice ("Credit Link")        |
| Exchange Rate Revaluation, Exchange Gain Or Loss   | not sent: QuickBooks books its own          |

Accounts go through Account Links / the Entity Map and are created in
QuickBooks when missing. Currencies: the company currency and at most one
foreign currency, at one rate (QuickBooks allows no more). A Journal Entry
with a foreign row is sent in that currency (CurrencyRef, ExchangeRate);
its company-currency rows are converted into it (amount / rate), and a
rounding cent goes on the largest converted row so the journal balances.
Cancel removes the links, then deletes the JournalEntry (sandbox V9: never
delete a JournalEntry a payment still applies). An amendment updates the same
JournalEntry while it still exists in QuickBooks, else creates one.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, now_datetime

from quickbooks_connector.core import entity_map as qb_entity_map
from quickbooks_connector.core import issues as qb_issues
from quickbooks_connector.core import push_registry as qb_push_registry
from quickbooks_connector.core import refs as qb_refs
from quickbooks_connector.payments import links as qb_links
from quickbooks_connector.core.constants import MINOR_VERSION
from quickbooks_connector.payments.push import not_supported

DOCTYPE = "Journal Entry"
PARAMS = {"minorversion": MINOR_VERSION}
PUSHED_TYPES = ("Journal Entry", "Bank Entry", "Cash Entry", "Credit Card Entry", "Contra Entry", "Write Off Entry",
	"Credit Note", "Debit Note", "Opening Entry", "Depreciation Entry")
SKIPPED_TYPES = ("Exchange Rate Revaluation", "Exchange Gain Or Loss")
# Journal Entries the pull made from other QuickBooks records: never pushed
PULLED_ENTITIES = ("Purchase", "CreditApplication")
PARTY_ENTITY = {"Customer": "Customer", "Supplier": "Vendor"}


@qb_issues.track_push(DOCTYPE)
def push(journal_entry, api=None):
	"""
	Send a submitted Journal Entry to QuickBooks, or bring it up to date.

	Parameters:
		journal_entry (str | Document, required): The Journal Entry or its name.
		api (QuickBooksAPI, optional): QuickBooks client.

	Returns:
		dict: status ("synced" / "skipped"), entity, qb_id and message.
	"""
	from quickbooks_connector.core import push_lock as qb_push_lock
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings

	# one push per document: a second one waits, then sees the first one's map rows
	qb_push_lock.hold(DOCTYPE, journal_entry if isinstance(journal_entry, str) else journal_entry.name)
	je = frappe.get_doc(DOCTYPE, journal_entry) if isinstance(journal_entry, str) else journal_entry
	settings = get_settings()
	if not settings.is_connected:
		frappe.throw(_("Not connected to QuickBooks"))
	if je.docstatus != 1:
		frappe.throw(_("Journal Entry {0} is not submitted").format(je.name))
	skip = __skip_reason(je, settings)
	if skip:
		__mark(je, "Skipped", skip)
		return {"status": "skipped", "message": skip}

	api = api or QuickBooksAPI()
	try:
		if is_reconciliation_entry(je):
			result = __sync_credit_link(je, api)
		else:
			from quickbooks_connector.pull import deleted as qb_deleted

			qb_deleted.resend_check(DOCTYPE, je.name, api)  # a record deleted in QuickBooks is made again
			result = __push_journal(je, api, settings)
	except Exception as e:
		__mark(je, "Error", str(e)[:1000])
		raise
	__mark(je, "Synced", "")
	return result


def ensure_pushed(name, api):
	"""
	The QuickBooks JournalEntry id of a Journal Entry, pushing it now when it
	isn't in QuickBooks yet (a Payment Entry that pays a Journal Entry).

	Parameters:
		name (str, required): Journal Entry name.
		api (QuickBooksAPI, required): QuickBooks client.

	Returns:
		str: The QuickBooks id.
	"""
	row = qb_links.linked_row(frappe._dict(doctype=DOCTYPE, name=name), "Main")
	if row and row.qbo_entity == "JournalEntry":
		return str(row.qbo_id)
	values = frappe.db.get_value(DOCTYPE, name, ["quickbooks_entity", "quickbooks_id"], as_dict=True) or {}
	if values.get("quickbooks_entity") == "JournalEntry" and values.get("quickbooks_id"):
		return str(values["quickbooks_id"])  # pulled from a QuickBooks JournalEntry
	result = push(name, api=api)
	if result.get("status") != "synced" or result.get("entity") != "JournalEntry":
		not_supported(_("a payment allocated to Journal Entry {0}, which can't be sent ({1})").format(
			name, result.get("message")))
	return str(result["qb_id"])


def is_reconciliation_entry(je):
	"""
	Whether ERPNext made this Journal Entry to apply a credit / debit note to
	an invoice (Payment Reconciliation, reconcile_dr_cr_note).

	Parameters:
		je (Document, required): The Journal Entry.

	Returns:
		bool: True for such an entry.
	"""
	return je.voucher_type in ("Credit Note", "Debit Note") and cint(je.get("is_system_generated"))


def remove_from_quickbooks(je, api=None):
	"""
	Journal Entry cancelled: delete its $0 links, then its JournalEntry. Never
	raises: a failure becomes a Sync Issue and the JournalEntry is kept while
	a link that applies it is still there.

	Parameters:
		je (Document, required): The cancelled Journal Entry.
		api (QuickBooksAPI, optional): QuickBooks client.

	Returns:
		list: What was removed, as (entity, id).
	"""
	from quickbooks_connector.core import push_lock as qb_push_lock
	from quickbooks_connector.core.client import QuickBooksAPI

	# wait for a running push, then read its rows too (no commit inside on_cancel)
	qb_push_lock.hold(DOCTYPE, je.name, fresh=False)
	rows = qb_entity_map.rows_for_document(DOCTYPE, je.name, latest=True)
	if not rows:
		return []
	source = __pulled_from(je, rows)
	if source:
		# Gap audit G7: QuickBooks owns this record; cancel in ERPNext only.
		je.add_comment("Comment", _("Cancelled in ERPNext only. It came from QuickBooks {0}, which was not deleted. "
			"Delete or void it in QuickBooks if it is wrong there too.").format(source))
		return []
	api = api or QuickBooksAPI()
	done = []
	for role in ("Credit Link", "Reference Link", "Main"):
		for row in [r for r in rows if (r.link_role or "Main") == role]:
			try:
				__remove(api, je, row)
			except Exception as e:
				frappe.clear_messages()
				qb_issues.record_failure("Push", f"Could not remove QuickBooks {row.qbo_entity} {row.qbo_id}: {e}",
					entity=row.qbo_entity, qbo_id=row.qbo_id, reference_doctype=DOCTYPE, reference_name=je.name,
					operation="Cancel", details={"error": str(e), "traceback": frappe.get_traceback()})
				return done  # keep the JournalEntry while a link may still apply it (V9)
			done.append((row.qbo_entity, str(row.qbo_id)))
	if done:
		__mark(je, "Deleted", "")
		qb_issues.resolve("Push", reference_doctype=DOCTYPE, reference_name=je.name)
	return done


# ------------------------------------------------------------- journal


def __push_journal(je, api, settings):
	"""
	Create or update the QuickBooks JournalEntry, then its reference link.

	Parameters:
		je (Document, required): The Journal Entry.
		api (QuickBooksAPI, required): QuickBooks client.
		settings (Document, required): Quickbooks Setting.

	Returns:
		dict: The push result.
	"""
	currency, rate = __currency(je)
	payload = {
		"TxnDate": str(getdate(je.posting_date)),
		"DocNumber": qb_refs.doc_number(je.name, "JournalEntry", DOCTYPE),
		"PrivateNote": qb_refs.private_note(je.name, je.get("user_remark")),
		"Line": __lines(je, api, settings, currency, rate),
	}
	if currency:
		payload.update({"CurrencyRef": {"value": currency}, "ExchangeRate": rate})

	existing = __existing_journal(je, api)
	if existing:
		payload.update({"Id": str(existing["Id"]), "SyncToken": str(existing["SyncToken"])})
	saved = qb_push_registry.post(api, "JournalEntry", payload, DOCTYPE, je.name, PARAMS)
	if not saved.get("Id"):
		frappe.throw(_("QuickBooks returned no JournalEntry"))
	__saved(je, saved)

	link_id = __sync_reference_link(je, saved, api, currency, rate)
	what = _("updated") if existing else _("created")
	message = _("QuickBooks JournalEntry {0} {1}").format(saved["Id"], what)
	if link_id:
		message += _("; applied to the referenced documents by {0} {1}").format(
			qb_links.LINK_ENTITY[__party_of_references(je)[0]][0], link_id)
	je.add_comment("Comment", message)
	__log(f"ERPNext Journal Entry -> QuickBooks JournalEntry {what}", je, saved)
	return {"status": "synced", "entity": "JournalEntry", "qb_id": str(saved["Id"]), "message": message}


def __lines(je, api, settings, currency=None, rate=1):
	"""
	One QuickBooks JournalEntry line per Journal Entry row with an amount,
	in the journal currency.

	Parameters:
		je (Document, required): The Journal Entry.
		api (QuickBooksAPI, required): QuickBooks client.
		settings (Document, required): Quickbooks Setting.
		currency (str, optional): The foreign currency of the journal; None for the company currency.
		rate (float, optional): Its exchange rate to the company currency.

	Returns:
		list: The lines.
	"""
	from quickbooks_connector.masters import accounts as qb_accounts
	from quickbooks_connector.masters import classes as qb_classes
	from quickbooks_connector.masters import employee_party
	from quickbooks_connector.masters import ensure as qb_masters

	classes = qb_classes.state(settings, api)
	lines, converted = [], []
	for row in je.accounts:
		debit, credit = flt(row.debit_in_account_currency, 2), flt(row.credit_in_account_currency, 2)
		if not (debit or credit):
			continue
		detail = {"PostingType": "Debit" if debit else "Credit",
			"AccountRef": {"value": str(qb_accounts.qbo_account_for(api, settings, row.account, create=True)["Id"])}}
		if row.party_type == "Employee" and row.party:
			detail["Entity"] = employee_party.journal_entity(row, api, settings)
		elif row.party_type and row.party:
			if row.party_type not in PARTY_ENTITY:
				not_supported(_("Journal Entry rows for party type {0}").format(row.party_type))
			detail["Entity"] = {"Type": PARTY_ENTITY[row.party_type],
				"EntityRef": {"value": str(qb_masters.ensure_master(row.party_type, row.party, api))}}
		line = {"Amount": debit or credit, "DetailType": "JournalEntryLineDetail", "JournalEntryLineDetail": detail}
		if currency and row.account_currency != currency:  # a company-currency row in a foreign journal
			if row.party_type and row.party:
				not_supported(_("a {0} Journal Entry with a {1} row in {2} ({3}). QuickBooks needs the customer or "
					"supplier line in the journal currency").format(currency, row.party_type, row.account_currency, row.party))
			line["Amount"] = flt(line["Amount"] / rate, 2)
			converted.append(line)
		if row.get("user_remark"):
			line["Description"] = str(row.user_remark)[:4000]
		lines.append(qb_classes.add_line_class(line, row, api, classes))
	__balance(lines, converted)
	return lines


def __balance(lines, converted):
	"""
	Put the rounding difference of the converted lines on the largest one, so
	the journal's debits equal its credits in the journal currency. Only a
	difference of at most one cent per converted line is moved.

	Parameters:
		lines (list, required): All lines; changed in place.
		converted (list, required): The company-currency lines converted to the journal currency.

	Returns:
		None
	"""
	if not converted:
		return
	sign = {"Debit": 1, "Credit": -1}
	diff = flt(sum(sign[l["JournalEntryLineDetail"]["PostingType"]] * l["Amount"] for l in lines), 2)
	if not diff or abs(diff) > 0.01 * len(converted) + 0.001:
		return
	largest = max(converted, key=lambda l: l["Amount"])
	largest["Amount"] = flt(largest["Amount"] - sign[largest["JournalEntryLineDetail"]["PostingType"]] * diff, 2)


def __currency(je):
	"""
	The currency of the Journal Entry: (None, 1) when every row is in the
	company currency, else (the foreign currency, its rate). QuickBooks
	allows the company currency and one foreign currency in a journal; two
	foreign currencies, or two rates of the foreign currency, are not
	supported.

	Parameters:
		je (Document, required): The Journal Entry.

	Returns:
		tuple: (currency or None, exchange rate).
	"""
	home = frappe.get_cached_value("Company", je.company, "default_currency")
	for row in je.accounts:
		row.account_currency = row.account_currency or home
	foreign = {row.account_currency for row in je.accounts} - {home}
	if len(foreign) > 1:
		not_supported(_("Journal Entries with accounts in two foreign currencies ({0}). QuickBooks allows {1} and one "
			"foreign currency in a journal entry: make one Journal Entry per currency").format(
				", ".join(sorted(foreign)), home))
	if not foreign:
		return None, 1
	currency = foreign.pop()
	rates = {flt(row.exchange_rate, 9) for row in je.accounts if row.account_currency == currency}
	if len(rates) > 1:
		not_supported(_("Journal Entries with more than one exchange rate for {0}").format(currency))
	return currency, rates.pop()


def __existing_journal(je, api):
	"""
	The QuickBooks JournalEntry this push updates: its own, or the one of the
	Journal Entry it amends while that still exists in QuickBooks.

	Parameters:
		je (Document, required): The Journal Entry.
		api (QuickBooksAPI, required): QuickBooks client.

	Returns:
		dict: The QuickBooks JournalEntry, or None to create one.
	"""
	for name in filter(None, (je.name, je.get("amended_from"))):
		row = qb_entity_map.for_document(DOCTYPE, name)
		if row and row.qbo_entity == "JournalEntry" and row.status == "Linked":
			found = api.make_request(f"journalentry/{row.qbo_id}", params=PARAMS, missing_ok=True).get("JournalEntry")
			if found:
				return found
	return None


def __saved(je, saved):
	"""
	Store the QuickBooks JournalEntry on the Journal Entry and in the Entity Map.

	Parameters:
		je (Document, required): The Journal Entry.
		saved (dict, required): The JournalEntry QuickBooks returned.

	Returns:
		None
	"""
	values = {"quickbooks_id": str(saved["Id"]), "quickbooks_entity": "JournalEntry",
		"quickbooks_sync_token": str(saved.get("SyncToken") or ""), "quickbooks_doc_number": saved.get("DocNumber")}
	frappe.db.set_value(DOCTYPE, je.name, values, update_modified=False)
	for key, value in values.items():
		je.set(key, value)
	qb_entity_map.record(DOCTYPE, je.name, "JournalEntry", saved, "Push", origin="ERPNext", role="Main")
	from quickbooks_connector.pull import deleted as qb_deleted

	qb_deleted.after_push(DOCTYPE, je.name, "JournalEntry", saved)


# ------------------------------------------------------------- links


def __sync_reference_link(je, saved, api, currency, rate):
	"""
	Apply the JournalEntry to the invoices / bills / notes its rows reference,
	through one $0 payment: the documents on one side, the JournalEntry for
	the difference on the other.

	Parameters:
		je (Document, required): The Journal Entry.
		saved (dict, required): Its QuickBooks JournalEntry.
		api (QuickBooksAPI, required): QuickBooks client.
		currency (str, optional): Foreign currency.
		rate (float, optional): Its rate.

	Returns:
		str: The $0 payment id, or None.
	"""
	party_type, party, records = __referenced_records(je, api)
	if not records:
		qb_links.remove_link(je, "Reference Link", api, _("the Journal Entry no longer references a document"))
		return None
	charges = sum(amount for entity, _qbo_id, amount in records if entity not in qb_links.CREDIT_TYPES)
	credits = sum(amount for entity, _qbo_id, amount in records if entity in qb_links.CREDIT_TYPES)
	journal_amount = flt(abs(charges - credits), 2)
	if journal_amount:
		records.append(("JournalEntry", str(saved["Id"]), journal_amount))
	return qb_links.sync_link(je, "Reference Link", party_type, party, records, api, currency, rate)


def __sync_credit_link(je, api):
	"""
	System Credit / Debit Note: apply the note to the invoice in QuickBooks
	with a $0 payment (or remove that link once Unreconcile cleared the rows).

	Parameters:
		je (Document, required): The Journal Entry.
		api (QuickBooksAPI, required): QuickBooks client.

	Returns:
		dict: The push result.
	"""
	party_type, party, records = __referenced_records(je, api)
	link_id = None
	if records:
		currency, rate = __currency(je)
		link_id = qb_links.sync_link(je, "Credit Link", party_type, party, records, api, currency, rate)
	else:
		qb_links.remove_link(je, "Credit Link", api, _("the note is no longer applied in ERPNext (Unreconcile)"))
	if not link_id:
		return {"status": "synced", "entity": None, "qb_id": None,
			"message": _("Nothing applied in ERPNext any more: no link in QuickBooks")}
	entity = qb_links.LINK_ENTITY[party_type][0]
	message = _("Applied in QuickBooks too by $0 {0} {1}").format(entity, link_id)
	je.add_comment("Comment", message)
	return {"status": "synced", "entity": entity, "qb_id": link_id, "message": message}


def __referenced_records(je, api):
	"""
	The QuickBooks records of the invoices, bills and notes the Journal Entry
	rows reference, with the amount each row applies.

	Parameters:
		je (Document, required): The Journal Entry.
		api (QuickBooksAPI, required): QuickBooks client.

	Returns:
		tuple: (party type, party, [(entity, id, amount)]); (None, None, []) when none.
	"""
	from quickbooks_connector.payments.push import ensure_reference

	party_type, party = __party_of_references(je)
	totals = defaultdict(float)
	for row in __reference_rows(je):
		entity, qbo_id = ensure_reference(row.reference_type, row.reference_name, api)
		totals[(entity, qbo_id)] += abs(flt(row.debit_in_account_currency) - flt(row.credit_in_account_currency))
	return party_type, party, [(entity, qbo_id, flt(amount, 2)) for (entity, qbo_id), amount in totals.items()]


def __party_of_references(je):
	"""
	The one party whose documents the Journal Entry references.

	Parameters:
		je (Document, required): The Journal Entry.

	Returns:
		tuple: (party type, party), or (None, None).
	"""
	parties = {(row.party_type, row.party) for row in __reference_rows(je)}
	if len(parties) > 1:
		not_supported(_("a Journal Entry that references documents of more than one party"))
	return parties.pop() if parties else (None, None)


def __reference_rows(je):
	"""
	Rows that apply an amount to a Sales / Purchase Invoice (or note). Other
	references (orders, payments, journals) have no QuickBooks link.

	Parameters:
		je (Document, required): The Journal Entry.

	Returns:
		list: The rows.
	"""
	return [row for row in je.accounts if row.reference_type in ("Sales Invoice", "Purchase Invoice")
		and row.reference_name and row.party_type in PARTY_ENTITY]


# ------------------------------------------------------------- helpers


def __skip_reason(je, settings):
	"""
	Why this Journal Entry is not sent, or None to send it.

	Parameters:
		je (Document, required): The Journal Entry.
		settings (Document, required): Quickbooks Setting.

	Returns:
		str: The reason, or None.
	"""
	if je.company != settings.company:
		return _("{0} belongs to company {1}; QuickBooks is linked to {2}").format(je.name, je.company, settings.company)
	if je.get("quickbooks_entity") in PULLED_ENTITIES:
		return _("made by the pull from QuickBooks {0} {1}").format(je.quickbooks_entity, je.quickbooks_id)
	row = qb_entity_map.for_document(DOCTYPE, je.name)
	if row and row.origin == "QuickBooks":
		return _("came from QuickBooks JournalEntry {0}").format(row.qbo_id)
	if je.voucher_type in SKIPPED_TYPES:
		return _("{0} is not sent: QuickBooks books its own exchange gain / loss").format(je.voucher_type)
	if je.voucher_type not in PUSHED_TYPES:
		return _("voucher type {0} is not sent to QuickBooks").format(je.voucher_type)
	return None


def __pulled_from(je, rows):
	"""
	The QuickBooks record a pulled Journal Entry came from, else None.

	Parameters:
		je (Document, required): The cancelled Journal Entry.
		rows (list, required): Its Entity Map rows.

	Returns:
		str | None: For example "JournalEntry 713".
	"""
	if je.get("quickbooks_entity") in PULLED_ENTITIES:
		return f"{je.quickbooks_entity} {je.quickbooks_id}"
	for row in rows:
		if (row.link_role or "Main") == "Main" and row.origin == "QuickBooks":
			return f"{row.qbo_entity} {row.qbo_id}"
	return None


def __remove(api, je, row):
	"""
	Remove one QuickBooks record of a cancelled Journal Entry.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		je (Document, required): The Journal Entry.
		row (frappe._dict, required): Its Entity Map row.

	Returns:
		None
	"""
	from quickbooks_connector.core.cancel import _record_qb_deletion

	current = api.make_request(f"{row.qbo_entity.lower()}/{row.qbo_id}", params=PARAMS, missing_ok=True).get(row.qbo_entity)
	if current:
		_record_qb_deletion(je, row.qbo_entity, "delete", current)
		api.make_request(row.qbo_entity.lower(), method="POST", data={"Id": str(row.qbo_id),
			"SyncToken": str(current["SyncToken"])}, params={**PARAMS, "operation": "delete"})
	qb_entity_map.set_status(row.qbo_entity, row.qbo_id, "Deleted in QuickBooks")


def __mark(je, status, error):
	"""
	Write the sync status shown on the Journal Entry.

	Parameters:
		je (Document, required): The Journal Entry.
		status (str, required): Pending / Synced / Error / Deleted / Skipped.
		error (str, required): The error, or "".

	Returns:
		None
	"""
	values = {"quickbooks_sync_status": status, "quickbooks_sync_error": error}
	frappe.db.set_value(DOCTYPE, je.name, values, update_modified=False)
	for key, value in values.items():
		je.set(key, value)


def __log(action, je, saved):
	"""
	Sync Log entry for a pushed JournalEntry.

	Parameters:
		action (str, required): What happened.
		je (Document, required): The Journal Entry.
		saved (dict, required): The QuickBooks JournalEntry.

	Returns:
		None
	"""
	from quickbooks_connector.core.sync_log import log_action

	log_action(action, {"journal_entry": je.name, "qb_id": saved.get("Id"), "doc_number": saved.get("DocNumber"),
		"lines": len(saved.get("Line") or []), "at": str(now_datetime())}, status="Success",
		entity_type="JournalEntry", entity_id=saved.get("Id"))
