"""QuickBooks Payment / BillPayment → ERPNext Payment Entry (pull side),
and moving payments when a paid invoice or bill is edited or voided in
QuickBooks.

Everything here runs inside the pull (qb_pull.PullContext): one savepoint
per record, flags.from_quickbooks on every document, so no push hook calls
QuickBooks while payments are cancelled or amended.
"""

from dataclasses import dataclass

import frappe
from frappe import _
from frappe.utils import flt, getdate, now_datetime

from quickbooks_connector.core import push_registry as qb_push_registry
from quickbooks_connector.core import refs as qb_refs
from quickbooks_connector.journals import links as qb_journal_links


@dataclass(frozen=True)
class PaySpec:
	entity: str            # QuickBooks entity
	payment_type: str      # Payment Entry payment_type
	party_type: str
	party_ref: str
	id_field: str          # Payment Entry field holding the QuickBooks id
	doc_type: str          # QuickBooks transaction it pays (Invoice / Bill)
	credit_type: str       # QuickBooks credit it can apply (CreditMemo / VendorCredit)
	ref_doctype: str       # ERPNext doctype of what it pays


PAY_SPECS = {
	"Payment": PaySpec("Payment", "Receive", "Customer", "CustomerRef", "quickbooks_payment_id",
		"Invoice", "CreditMemo", "Sales Invoice"),
	"BillPayment": PaySpec("BillPayment", "Pay", "Supplier", "VendorRef", "quickbooks_bill_payment_id",
		"Bill", "VendorCredit", "Purchase Invoice"),
}


def _money(value):
	return round(flt(value), 2)


def is_voided_payment(record):
	"""Voided in the QuickBooks UI: total 0 and a "Voided" note. Voided
	through the API (operation=void): total 0, no lines and no note. A $0
	"link credits to charges" payment always has lines."""
	if flt(record.get("TotalAmt")) != 0:
		return False
	return "voided" in (record.get("PrivateNote") or "").lower() or not record.get("Line")


def linked_payment(spec, qb_id, company):
	"""The submitted Payment Entry of this QuickBooks payment in the
	connector's company. Payment Entries in another company (made by an older
	sync with a different company) are not this QuickBooks company's: they
	are never amended or cancelled by the pull."""
	name = frappe.db.get_value("Payment Entry", {spec.id_field: str(qb_id), "docstatus": 1, "company": company}, "name")
	if name:
		return name
	# The Entity Map keeps the link even when the id field was cleared (the
	# removed "void payment" action did that while leaving the Payment Entry
	# submitted).
	from quickbooks_connector.core import entity_map as qb_entity_map

	row = qb_entity_map.get(spec.entity, qb_id)
	if row and row.reference_doctype == "Payment Entry" and row.status == "Linked":
		pe = frappe.db.get_value("Payment Entry", row.reference_name, ["docstatus", "company"], as_dict=True)
		if pe and pe.docstatus == 1 and pe.company == company:
			return row.reference_name
	return None


# ------------------------------------------------------------- pull


def apply_payment(ctx, entity, record):
	from quickbooks_connector.core import entity_map as qb_entity_map

	spec = PAY_SPECS[entity]
	if qb_entity_map.is_own_push(entity, record):
		ctx.note("skipped", entity, record, "own push from ERPNext (same SyncToken)")
		return
	existing = linked_payment(spec, record["Id"], ctx.company)

	if is_voided_payment(record):
		from quickbooks_connector.payments import credits as qb_credits

		if existing or qb_credits.entries_of_payment(record["Id"]):
			cancel_payment(ctx, spec, existing, record, "Voided")
		elif qb_journal_links.linked_journal(entity, record["Id"]):
			qb_journal_links.deleted(entity, record)
		else:
			ctx.note("skipped", entity, record, "voided in QuickBooks, not in ERPNext")
		return

	credit_links = _credit_links(spec, record)
	if credit_links:
		from quickbooks_connector.payments import credits as qb_credits

		qb_credits.link_credit_notes(ctx, spec, record, credit_links)

	links_journals = bool(qb_journal_links.journal_lines(spec, record)) and not qb_journal_links.is_from_erpnext(spec, record)
	journals, linked_now = [], False
	if links_journals:  # G4: journal credits first, so the money allocates only what is left
		journals, linked_now = qb_journal_links.apply_credits(ctx, spec, record, ctx.ensure_party(_party_spec(spec), record[spec.party_ref]))

	total = flt(record.get("TotalAmt"))
	if total <= 0:
		from quickbooks_connector.payments import relink as qb_payment_relink

		if qb_payment_relink.apply_journal_credits(ctx, spec, record):
			return
		if journals:
			if not qb_entity_map.get(entity, record["Id"]):
				qb_journal_links.record_link(spec, record, journals)
			if linked_now:
				ctx.note("updated", entity, record, _("journal credits linked in ERPNext"), ", ".join(journals))
			else:
				ctx.note("skipped", entity, record, "already in ERPNext", ", ".join(journals))
		elif not credit_links:
			ctx.note("skipped", entity, record, "zero amount")
		return

	party = ctx.ensure_party(_party_spec(spec), record[spec.party_ref])
	allocations = desired_allocations(spec, record)

	if not existing:
		origin = qb_push_registry.pushed_from_erpnext(entity, record)
		if origin:
			ctx.note("skipped", entity, record, _("pushed from ERPNext {0} {1} (push still saving its link)").format(*origin))
			return
		pe = build_payment_entry(ctx, spec, record, party, allocations)
		pe.insert(ignore_permissions=True)
		pe.submit()
		__journal_charges(spec, record, pe, links_journals)
		_after(ctx, spec, pe, record, "created")
		return

	pe = frappe.get_doc("Payment Entry", existing)
	from quickbooks_connector.payments import relink as qb_payment_relink

	allocations = qb_payment_relink.keep_journal_credit_allocations(pe, spec, allocations, record)
	header = header_changes(ctx, spec, pe, record, party)
	if not header and _same(pe, allocations, total, spec):
		if __journal_charges(spec, record, pe, links_journals):
			_after(ctx, spec, pe, record, "updated", note=_("changed in QuickBooks: journal links updated"))
			return
		ctx.note("skipped", entity, record, "already in ERPNext", existing)
		return
	if not header and qb_payment_relink.relink(pe, allocations, total, spec):
		pe.reload()
		__journal_charges(spec, record, pe, links_journals)
		_after(ctx, spec, pe, record, "updated", note=_("changed in QuickBooks: links updated, no amend"))
		return
	new = amend_payment(pe, allocations, total=total, record=record, ctx=ctx, spec=spec, header=header)
	__journal_charges(spec, record, new, links_journals)
	what = ", ".join(sorted(header)) if header else _("amount or allocations")
	new.add_comment("Comment", _("Amended from {0}: QuickBooks {1} {2} changed ({3}).").format(pe.name, entity, record["Id"], what))
	_after(ctx, spec, new, record, "updated", note=_("changed in QuickBooks: {0}").format(what))


def __journal_charges(spec, record, pe, links_journals):
	"""
	Allocate the Payment Entry to the journal charges the QuickBooks payment
	pays (G4), when the payment was made in QuickBooks.

	Parameters:
		spec (PaySpec, required): Payment or BillPayment spec.
		record (dict, required): The QuickBooks payment.
		pe (Document, required): The submitted Payment Entry.
		links_journals (bool, required): The payment has journal lines to handle.

	Returns:
		bool: True when an allocation was added.
	"""
	if not links_journals:
		return False
	before = len(pe.references)
	qb_journal_links.apply_charges(spec, record, pe)
	pe.reload()
	return len(pe.references) != before


def cancel_payment(ctx, spec, name, record, how):
	"""
	The QuickBooks payment was deleted or voided: cancel its Payment Entry
	(when there is one) and the credit Journal Entries it applied, in ERPNext
	only.

	Parameters:
		ctx (PullContext, required): The running pull.
		spec (PaySpec, required): The payment spec.
		name (str, optional): The Payment Entry; None for a credit-only payment.
		record (dict, required): The QuickBooks payment (at least Id).
		how (str, required): "Deleted" or "Voided".

	Returns:
		None
	"""
	from quickbooks_connector.payments import credits as qb_credits

	qb_credits.cancel_for_payment(ctx, spec, record, how)
	if name:
		__cancel_payment_entry(ctx, spec, name, record, how)


def __cancel_payment_entry(ctx, spec, name, record, how):
	"""
	Cancel the Payment Entry of a deleted or voided QuickBooks payment.

	Parameters:
		ctx (PullContext, required): The running pull.
		spec (PaySpec, required): The payment spec.
		name (str, required): The Payment Entry.
		record (dict, required): The QuickBooks payment.
		how (str, required): "Deleted" or "Voided".

	Returns:
		None
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	pe = frappe.get_doc("Payment Entry", name)
	pe.flags.from_quickbooks = True
	pe.flags.ignore_permissions = True
	pe.cancel()
	pe.add_comment("Comment", _("Cancelled because the QuickBooks {0} {1} was {2}.").format(
		spec.entity, record.get("Id"), how.lower()))
	qb_entity_map.record("Payment Entry", name, spec.entity, record, "Pull",
		status="Deleted in QuickBooks" if how == "Deleted" else "Cancelled")
	ctx.note("updated", spec.entity, record, f"{how.lower()} in QuickBooks: payment cancelled", name)
	__delete_deduction_journals(ctx, spec, pe, record, how)


def __delete_deduction_journals(ctx, spec, pe, record, how):
	"""
	The Payment Entry's deduction JournalEntry stays in QuickBooks when its
	payment is deleted or voided there (G6): delete it too. When QuickBooks
	refuses, a Sync Issue on the Payment Entry says to delete it by hand.

	Parameters:
		ctx (PullContext, required): The running pull (its api).
		spec (PaySpec, required): The payment spec.
		pe (Document, required): The cancelled Payment Entry.
		record (dict, required): The QuickBooks payment.
		how (str, required): "Deleted" or "Voided".

	Returns:
		None
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.core import issues as qb_issues
	from quickbooks_connector.core.constants import MINOR_VERSION

	for row in qb_entity_map.rows_for_document("Payment Entry", pe.name):
		if row.qbo_entity != "JournalEntry" or row.link_role != "Deduction":
			continue
		try:
			params = {"minorversion": MINOR_VERSION}
			current = ctx.api.make_request(f"journalentry/{row.qbo_id}", params=params, missing_ok=True).get("JournalEntry")
			if current:
				ctx.api.make_request("journalentry", method="POST", params={**params, "operation": "delete"},
					data={"Id": str(row.qbo_id), "SyncToken": str(current["SyncToken"])})
		except Exception as e:
			frappe.clear_messages()
			qb_issues.record_failure("Push", _("QuickBooks {0} {1} was {2}, but its deduction JournalEntry {3} could not be "
				"deleted in QuickBooks: {4}. Delete JournalEntry {3} in QuickBooks by hand.").format(
				spec.entity, record.get("Id"), how.lower(), row.qbo_id, str(e)[:300]),
				entity="JournalEntry", qbo_id=row.qbo_id, reference_doctype="Payment Entry", reference_name=pe.name,
				operation="Delete")
			continue
		qb_entity_map.set_status("JournalEntry", row.qbo_id, "Cancelled")
		pe.add_comment("Comment", _("Deduction JournalEntry {0} deleted in QuickBooks too.").format(row.qbo_id))


def _after(ctx, spec, pe, record, bucket, note=None):
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.core.sync_log import log_action

	qb_entity_map.record("Payment Entry", pe.name, spec.entity, record, "Pull")
	log_action(f"QuickBooks {spec.entity} -> ERPNext Payment Entry {bucket}",
		{"qb_id": record.get("Id"), "payment_entry": pe.name, "paid_amount": pe.paid_amount,
		 "allocated": [(r.reference_name, r.allocated_amount) for r in pe.references],
		 "unallocated": pe.unallocated_amount},
		status="Success", entity_type=spec.entity, entity_id=record.get("Id"))
	ctx.note(bucket, spec.entity, record, note or bucket, pe.name)


def _party_spec(spec):
	from quickbooks_connector.pull.specs import SPECS

	return SPECS["Invoice"] if spec.party_type == "Customer" else SPECS["Bill"]


def _credit_links(spec, record):
	"""(credit QuickBooks id, amount) applied by this payment."""
	out = []
	for line in record.get("Line", []):
		for txn in line.get("LinkedTxn", []):
			if txn.get("TxnType") == spec.credit_type:
				out.append((str(txn.get("TxnId")), flt(line.get("Amount"))))
	return out


def desired_allocations(spec, record):
	"""{ERPNext document: amount} the QuickBooks payment pays with money,
	after credits applied in the same payment, capped at the payment total."""
	lines = []
	credits = 0.0
	for line in record.get("Line", []):
		for txn in line.get("LinkedTxn", []):
			if txn.get("TxnType") == spec.doc_type:
				name = frappe.db.get_value(spec.ref_doctype,
					{"quickbooks_id": str(txn.get("TxnId")), "docstatus": 1, "is_return": 0}, "name")
				if name:
					lines.append((name, flt(line.get("Amount"))))
			elif txn.get("TxnType") == spec.credit_type:
				credits += flt(line.get("Amount"))
	journal_credits = qb_journal_links.credit_total(spec, record)
	if journal_credits and not qb_journal_links.is_from_erpnext(spec, record):
		credits += journal_credits  # G4: journal credits pay first
	# A Payment Entry's own deduction JournalEntry is a credit in the QuickBooks
	# payment, but in ERPNext it is part of the Payment Entry (deductions): the
	# allocations may use it on top of the money.
	money = flt(record.get("TotalAmt")) + _deduction_credits(record)
	out = {}
	for name, amount in lines:
		if credits > 0:  # the credit covers part of this invoice
			used = min(credits, amount)
			amount -= used
			credits -= used
		amount = min(amount, money)
		if amount > 0:
			out[name] = out.get(name, 0) + _money(amount)
			money -= amount
	return out


def _deduction_credits(record):
	"""
	Sum of the payment's JournalEntry lines that are a Payment Entry's own
	deduction or advance journal (Entity Map row on a Payment Entry).

	Parameters:
		record (dict, required): QuickBooks Payment / BillPayment.

	Returns:
		float: The amount those journals add to what the payment allocates.
	"""
	total = 0.0
	for line in record.get("Line", []):
		for txn in line.get("LinkedTxn", []):
			if txn.get("TxnType") != "JournalEntry":
				continue
			owner = frappe.db.get_value("QuickBooks Entity Map",
				{"qbo_entity": "JournalEntry", "qbo_id": str(txn.get("TxnId")), "reference_doctype": "Payment Entry"},
				"name")
			if owner:
				total += flt(line.get("Amount"))
	return total


def header_changes(ctx, spec, pe, record, party):
	"""
	Fields of a pulled Payment Entry that differ from its QuickBooks payment
	now: date, reference, party, currency (party account), bank / card
	account and exchange rates. Amounts and allocations are compared by _same.

	Parameters:
		ctx (PullContext, required): The running pull.
		spec (PaySpec, required): Payment or BillPayment spec.
		pe (Document, required): The submitted Payment Entry.
		record (dict, required): The QuickBooks payment.
		party (str, required): The ERPNext party of the QuickBooks payment.

	Returns:
		dict: {Payment Entry field: new value}; empty when nothing changed.
	"""
	from erpnext.accounts.party import get_party_account

	receive = spec.payment_type == "Receive"
	company_currency = frappe.get_cached_value("Company", pe.company, "default_currency")
	currency = (record.get("CurrencyRef") or {}).get("value") or company_currency
	bank_field, party_field = ("paid_to", "paid_from") if receive else ("paid_from", "paid_to")
	out = {}
	posting_date = getdate(record.get("TxnDate")) if record.get("TxnDate") else None
	if posting_date and getdate(pe.posting_date) != posting_date:
		out.update({"posting_date": posting_date, "reference_date": posting_date})
	ref_no = record.get("PaymentRefNum") or record.get("DocNumber")
	if ref_no and ref_no not in (pe.reference_no, qb_refs.doc_number(pe.reference_no)):
		out["reference_no"] = ref_no
	if party != pe.party or currency != frappe.get_cached_value("Account", pe.get(party_field), "account_currency"):
		party_account = get_party_account(spec.party_type, party, pe.company)
		if currency != company_currency:
			from quickbooks_connector.core import currency as qb_currency

			party_account = qb_currency.party_account(spec.party_type, party, pe.company, currency)
		out.update({"party": party, party_field: party_account})
	bank = __bank_account(ctx, spec, pe, record, currency, bank_field)
	if bank != pe.get(bank_field):
		out[bank_field] = bank
	rate = flt(record.get("ExchangeRate")) or 1
	bank_rate = rate if frappe.get_cached_value("Account", bank, "account_currency") == currency else 1
	rate_field, bank_rate_field = ("source_exchange_rate", "target_exchange_rate") if receive else (
		"target_exchange_rate", "source_exchange_rate")
	for field, value in ((rate_field, rate), (bank_rate_field, bank_rate)):
		if abs(flt(pe.get(field)) - value) > 0.000001:
			out[field] = value
	return out


def __bank_account(ctx, spec, pe, record, currency, bank_field):
	"""
	The bank / cash / card account the QuickBooks payment uses now. The
	Payment Entry's account is kept when it is the same QuickBooks account
	(through Account Links, the Entity Map or the push's account match), so
	an ERPNext payment pushed from another cash account is not moved.

	Parameters:
		ctx (PullContext, required): The running pull.
		spec (PaySpec, required): Payment or BillPayment spec.
		pe (Document, required): The Payment Entry.
		record (dict, required): The QuickBooks payment.
		currency (str, required): The payment currency.
		bank_field (str, required): paid_to (Receive) or paid_from (Pay).

	Returns:
		str: The ERPNext account (found or created).
	"""
	from quickbooks_connector.payments import accounts as qb_payment_accounts
	from quickbooks_connector.masters import accounts as qb_accounts

	current = pe.get(bank_field)
	ref = qb_payment_accounts.money_account_ref(record) or qb_payment_accounts.undeposited_ref(ctx)
	if ref:
		if qb_payment_accounts.linked_account(ctx.settings, pe.company, ref, currency) == current:
			return current
		try:
			if str((qb_accounts.qbo_account_for(ctx.api, ctx.settings, current) or {}).get("Id")) == str(ref["value"]):
				return current
		except Exception:
			frappe.clear_messages()
	return qb_payment_accounts.payment_account(ctx, pe.company, {**record, "_entity": spec.entity}, currency)


def _same(pe, allocations, total, spec):
	current = {}
	for r in pe.references:
		if r.reference_doctype == spec.ref_doctype:
			current[r.reference_name] = current.get(r.reference_name, 0) + _money(r.allocated_amount)
	paid = pe.paid_amount if spec.payment_type == "Receive" else pe.received_amount
	return current == {k: _money(v) for k, v in allocations.items()} and abs(_money(paid) - _money(total)) < 0.01


# ------------------------------------------------------------- build


def build_payment_entry(ctx, spec, record, party, allocations):
	"""Payment Entry in the party's currency; the bank side is in the company
	currency at QuickBooks' exchange rate."""
	from erpnext.accounts.party import get_party_account

	company = ctx.company
	company_currency = frappe.get_cached_value("Company", company, "default_currency")
	currency = (record.get("CurrencyRef") or {}).get("value") or company_currency
	rate = flt(record.get("ExchangeRate")) or 1
	party_account = get_party_account(spec.party_type, party, company)
	if currency != company_currency:
		from quickbooks_connector.core import currency as qb_currency

		party_account = qb_currency.party_account(spec.party_type, party, company, currency)
	from quickbooks_connector.payments import accounts as qb_payment_accounts

	bank = qb_payment_accounts.payment_account(ctx, company, {**record, "_entity": spec.entity}, currency)
	# a bank in the payment currency (EUR Petty Cash for a EUR payment) takes the payment amount
	bank_rate = rate if frappe.get_cached_value("Account", bank, "account_currency") == currency else 1
	total = flt(record.get("TotalAmt"))
	posting_date = getdate(record.get("TxnDate"))
	ref_no = record.get("PaymentRefNum") or record.get("DocNumber") or f"QB-{record['Id']}"

	pe = frappe.new_doc("Payment Entry")
	pe.flags.from_quickbooks = True
	pe.flags.ignore_permissions = True
	pe.update({
		"company": company,
		"payment_type": spec.payment_type,
		"party_type": spec.party_type,
		"party": party,
		"posting_date": posting_date,
		"reference_no": ref_no,
		"reference_date": posting_date,
		spec.id_field: str(record["Id"]),
		"quickbooks_sync_status": "Synced",
		"quickbooks_sync_timestamp": now_datetime(),
		"remarks": f"QuickBooks {spec.entity} {ref_no}",
	})
	if spec.payment_type == "Receive":
		pe.update({"paid_from": party_account, "paid_to": bank, "paid_amount": total,
			"source_exchange_rate": rate, "target_exchange_rate": bank_rate, "received_amount": flt(total * rate / bank_rate, 2)})
	else:
		pe.update({"paid_from": bank, "paid_to": party_account, "received_amount": total,
			"target_exchange_rate": rate, "source_exchange_rate": bank_rate, "paid_amount": flt(total * rate / bank_rate, 2)})
	_set_references(pe, spec, allocations)
	return pe


def _set_references(pe, spec, allocations):
	pe.set("references", [])
	for name, amount in allocations.items():
		outstanding = flt(frappe.db.get_value(spec.ref_doctype, name, "outstanding_amount"))
		amount = min(amount, outstanding) if outstanding > 0 else 0
		if amount > 0:
			pe.append("references", {"reference_doctype": spec.ref_doctype, "reference_name": name,
				"allocated_amount": amount})


def amend_payment(pe, allocations=None, total=None, record=None, ctx=None, spec=None, repoint=None, header=None):
	"""Cancel a Payment Entry and submit its amendment.

	allocations: the new {document: amount}; or repoint: {old doc: new doc}
	to move the same allocations to an amended invoice / bill (capped at its
	outstanding; any rest stays unallocated as an advance). header: fields
	changed in QuickBooks (header_changes), set on the amendment."""
	pe.flags.from_quickbooks = True
	pe.flags.ignore_permissions = True
	pe.cancel()

	new = _draft_copy(pe)
	if repoint is not None:
		kept = []
		for r in pe.references:
			name = repoint.get(r.reference_name, r.reference_name)
			if name is None:  # the document is gone: the money becomes an advance
				continue
			kept.append((r.reference_doctype, name, flt(r.allocated_amount)))
		new.set("references", [])
		for doctype, name, amount in kept:
			outstanding = flt(frappe.db.get_value(doctype, name, "outstanding_amount"))
			amount = min(amount, outstanding) if outstanding > 0 else 0
			if amount > 0:
				new.append("references", {"reference_doctype": doctype, "reference_name": name, "allocated_amount": amount})
	else:
		__apply_header(new, header or {})
		if total is not None:
			rate_from, rate_to = flt(new.source_exchange_rate) or 1, flt(new.target_exchange_rate) or 1
			if new.payment_type == "Receive":
				new.paid_amount, new.received_amount = total, flt(total * rate_from / rate_to, 2)
			else:
				new.received_amount, new.paid_amount = total, flt(total * rate_to / rate_from, 2)
		_set_references(new, spec, allocations or {})
	new.insert(ignore_permissions=True)
	new.submit()
	return new


def __apply_header(new, header):
	"""
	Set the fields changed in QuickBooks on a draft amendment, with the values
	that follow from them (party name, account currencies).

	Parameters:
		new (Document, required): The draft Payment Entry.
		header (dict, required): {field: value} from header_changes.

	Returns:
		None
	"""
	if not header:
		return
	new.update(header)
	if "party" in header:
		new.contact_person = new.contact_email = None
		new.party_balance = None
	for side in ("paid_from", "paid_to"):
		if side in header:  # validate fetches currency, balance and type again
			for suffix in ("account_currency", "account_balance", "account_type"):
				new.set(f"{side}_{suffix}", None)
	new.setup_party_account_field()


# ------------------------------------------------------------- paid documents


def payments_of(doctype, name):
	"""Submitted Payment Entries allocated to an invoice / bill."""
	return frappe.get_all("Payment Entry Reference",
		filters={"reference_doctype": doctype, "reference_name": name, "docstatus": 1},
		pluck="parent", distinct=True)


def cancel_payments(pe_names):
	"""Cancel the payments so their invoice can be cancelled; returns the
	cancelled documents (still holding their references)."""
	out = []
	for name in pe_names:
		pe = frappe.get_doc("Payment Entry", name)
		pe.flags.from_quickbooks = True
		pe.flags.ignore_permissions = True
		pe.cancel()
		out.append(pe)
	return out


def reissue_payments(cancelled, repoint):
	"""Amend cancelled payments: allocations moved per repoint ({old: new or
	None}); amounts without a target stay unallocated (advance)."""
	from quickbooks_connector.core import entity_map as qb_entity_map

	out = []
	for pe in cancelled:
		new = _draft_copy(pe)
		new.set("references", [])
		for r in pe.references:
			target = repoint.get(r.reference_name, r.reference_name)
			if not target:
				continue
			outstanding = flt(frappe.db.get_value(r.reference_doctype, target, "outstanding_amount"))
			amount = min(flt(r.allocated_amount), outstanding) if outstanding > 0 else 0
			if amount > 0:
				new.append("references", {"reference_doctype": r.reference_doctype, "reference_name": target,
					"allocated_amount": amount})
		new.insert(ignore_permissions=True)
		new.submit()
		# the amendment owns the same QuickBooks records (payment, supplier-advance
		# journal, deduction journal, $0 links): a later push updates them, not new ones
		moved = qb_entity_map.move_rows("Payment Entry", pe.name, new.name)
		qb_id = new.get("quickbooks_payment_id") or new.get("quickbooks_bill_payment_id")
		if qb_id and not moved:
			entity = "Payment" if new.get("quickbooks_payment_id") else "BillPayment"
			qb_entity_map.record("Payment Entry", new.name, entity, qb_id, "Pull")
		out.append(new)
	return out


def _draft_copy(pe):
	"""Amendment of a cancelled Payment Entry: a draft copy (copy_doc keeps
	the cancelled docstatus, which can't be inserted)."""
	new = frappe.copy_doc(pe)
	new.docstatus = 0
	for row in new.get_all_children():
		row.docstatus = 0
	new.amended_from = pe.name
	new.flags.from_quickbooks = True
	new.flags.ignore_permissions = True
	return new
