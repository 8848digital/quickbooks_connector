"""ERPNext Payment Entry → QuickBooks (push).

| ERPNext Payment Entry                     | QuickBooks                                   |
|-------------------------------------------|----------------------------------------------|
| Receive, Customer                         | Payment (Line per invoice / credit memo)     |
| Pay, Supplier, with allocations           | BillPayment (Check or CreditCard); any       |
|                                           | unallocated rest stays as vendor credit      |
| Pay, Supplier, nothing allocated          | JournalEntry "advance" (Dr A/P vendor,       |
|                                           | Cr bank); a $0 BillPayment links it to the   |
|                                           | bills once it is allocated in ERPNext        |
| deductions (write-off, discount, charges) | JournalEntry applied inside the payment      |
| Internal Transfer                         | Transfer (qb_transfer_push); cancel deletes  |
| Pay, Customer / Receive, Supplier         | Check / Deposit (qb_refund_push)             |

Sandbox behaviour behind these choices: docs/FULL_TWO_WAY_PLAN.md §3.

Every QuickBooks record made for a Payment Entry gets an Entity Map row
(role Main / Deduction / Advance / Advance Link) with the SyncToken we
wrote, so the pull skips it as our own push. Anything this module can't
send yet raises NotSupported ("Not supported yet: ..."), which the push
tracking turns into a Sync Issue; nothing is skipped silently.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, now_datetime

from quickbooks_connector.core import entity_map as qb_entity_map
from quickbooks_connector.core import issues as qb_issues
from quickbooks_connector.core import push_registry as qb_push_registry
from quickbooks_connector.core import refs as qb_refs
from quickbooks_connector.pull import deleted as qb_deleted
from quickbooks_connector.core.constants import MINOR_VERSION

DOCTYPE = "Payment Entry"
ROLES = ("System Manager", "Accounts Manager")
BULK_INLINE_LIMIT = 20
PARAMS = {"minorversion": MINOR_VERSION}


class NotSupported(frappe.ValidationError):
	pass


def not_supported(what):
	raise NotSupported(_("Not supported yet: {0}").format(what))


# (payment kind) -> what it pays and how
KINDS = {
	"receive": {
		"entity": "Payment", "id_field": "quickbooks_payment_id", "party_ref": "CustomerRef",
		"party_doctype": "Customer", "ref_doctype": "Sales Invoice", "doc": "Invoice", "credit": "CreditMemo",
		"entity_type": "Customer", "endpoint": "payment",
	},
	"pay": {
		"entity": "BillPayment", "id_field": "quickbooks_bill_payment_id", "party_ref": "VendorRef",
		"party_doctype": "Supplier", "ref_doctype": "Purchase Invoice", "doc": "Bill", "credit": "VendorCredit",
		"entity_type": "Vendor", "endpoint": "billpayment",
	},
}


# ------------------------------------------------------------------ entry


@frappe.whitelist()
def push_payment_entry(payment_entry):
	"""Button "QuickBooks → Push to QuickBooks" (also re-sends allocations of
	a Payment Entry already in QuickBooks)."""
	frappe.only_for(ROLES)
	try:
		result = push(payment_entry)
	except Exception as e:
		frappe.clear_messages()
		return {"success": False, "error": str(e)}
	return {"success": result.get("status") != "skipped", **result}


def push_in_background(payment_entry):
	"""Job queued after commit by the submit / update hooks. When another
	push still holds the document after the wait, the job is queued again."""
	from quickbooks_connector.core import push_lock as qb_push_lock

	try:
		push(payment_entry)
	except qb_push_lock.PushBusy:
		frappe.db.rollback()
		qb_push_lock.enqueue_now(DOCTYPE, payment_entry, "quickbooks_connector.payments.push.push_in_background",
			{"payment_entry": payment_entry})
		return
	except Exception as e:
		# the rollback also drops the Error status written by push(); the
		# Sync Issue survives on its own, the status is written again here
		frappe.db.rollback()
		frappe.clear_messages()
		_mark(frappe._dict(name=payment_entry), "Error", str(e)[:1000])
	frappe.db.commit()


@frappe.whitelist()
def bulk_push_payment_entries(names=None):
	"""List action: push the selected submitted Payment Entries. More than
	BULK_INLINE_LIMIT run as a background job."""
	frappe.only_for(ROLES)
	names = frappe.parse_json(names) if isinstance(names, str) else (names or [])
	if len(names) > BULK_INLINE_LIMIT:
		frappe.enqueue("quickbooks_connector.payments.push.run_bulk_push", queue="long", timeout=3600, names=names)
		return {"queued": True, "count": len(names)}
	return run_bulk_push(names)


def run_bulk_push(names):
	summary = {"pushed": 0, "skipped": 0, "failed": 0, "errors": []}
	for name in names:
		try:
			result = push(name)
			summary["skipped" if result.get("status") == "skipped" else "pushed"] += 1
			frappe.db.commit()
		except Exception as e:
			frappe.db.rollback()
			frappe.clear_messages()
			summary["failed"] += 1
			summary["errors"].append({"name": name, "error": str(e)[:300]})
			frappe.db.commit()
	return summary


@qb_issues.track_push(DOCTYPE)
def push(payment_entry, api=None):
	"""Send a submitted Payment Entry to QuickBooks: create it, or (when it
	is already there) bring its allocations up to date."""
	from quickbooks_connector.core import push_lock as qb_push_lock
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings

	# one push per document: a second one waits, then sees the first one's map rows
	qb_push_lock.hold(DOCTYPE, payment_entry if isinstance(payment_entry, str) else payment_entry.name)
	pe = frappe.get_doc(DOCTYPE, payment_entry) if isinstance(payment_entry, str) else payment_entry
	settings = get_settings()
	if not settings.is_connected:
		frappe.throw(_("Not connected to QuickBooks"))
	if pe.docstatus != 1:
		frappe.throw(_("Payment Entry {0} is not submitted").format(pe.name))
	if pe.company != settings.company:
		return {"status": "skipped", "message": _("{0} belongs to company {1}; QuickBooks is linked to {2}").format(
			pe.name, pe.company, settings.company)}
	api = api or QuickBooksAPI()
	try:
		from quickbooks_connector.pull import deleted as qb_deleted
		from quickbooks_connector.payments import checks as qb_payment_checks

		qb_payment_checks.check_before_push(pe)  # a QuickBooks rule: fail with the fix, no QuickBooks call

		if qb_deleted.resend_check(DOCTYPE, pe.name, api):  # deleted in QuickBooks: send it again
			qb_deleted.clear_ids(pe)
		if pe.payment_type == "Internal Transfer":
			from quickbooks_connector.payments import transfer_push as qb_transfer_push

			return qb_transfer_push.push_transfer(pe, api, settings)
		from quickbooks_connector.masters import employee_payment
		from quickbooks_connector.payments import refund_push as qb_refund_push

		if employee_payment.applies(pe):
			return employee_payment.push(pe, api, settings)
		if qb_refund_push.is_refund(pe):
			return qb_refund_push.push_refund(pe, api, settings)
		row = main_row(pe.name)
		if row and row.status not in qb_deleted.REMOVED:
			_resend_deduction(pe, api, settings)
			result = update_allocations(pe, api, settings)
		else:
			result = create(pe, api, settings)
	except Exception as e:
		_mark(pe, "Error", str(e)[:1000])
		raise
	return result


# ------------------------------------------------------------------ kind


def kind_of(pe):
	"""receive / pay, or NotSupported with the reason (Internal Transfer: qb_transfer_push;
	refunds to a customer / from a supplier: qb_refund_push)."""
	if pe.party_type not in ("Customer", "Supplier"):
		not_supported(_("Payment Entries for party type {0}").format(pe.party_type))
	if pe.get("taxes"):
		not_supported(_("taxes on a Payment Entry"))
	if cint(pe.get("book_advance_payments_in_separate_party_account")):
		not_supported(_("advances booked in a separate party account"))
	return "receive" if pe.payment_type == "Receive" else "pay"


def party_currency_and_rate(pe, kind):
	"""The party side of the payment: QuickBooks pays in the party currency."""
	if kind == "receive":
		return pe.paid_from_account_currency, flt(pe.source_exchange_rate) or 1, flt(pe.paid_amount)
	return pe.paid_to_account_currency, flt(pe.target_exchange_rate) or 1, flt(pe.received_amount)


def _currency_fields(pe, currency, rate):
	home = frappe.get_cached_value("Company", pe.company, "default_currency")
	if currency and currency != home:
		return {"CurrencyRef": {"value": currency}, "ExchangeRate": rate}
	return {}


# ------------------------------------------------------------------ lines


def ensure_reference(doctype, name, api):
	"""(QuickBooks entity, id) of an invoice / bill / note, pushing it now
	when it isn't in QuickBooks yet."""
	from quickbooks_connector.purchases import bill_push as bill_push
	from quickbooks_connector.purchases import manual as purchase_manual
	from quickbooks_connector.sales import invoice_push as invoice_push
	from quickbooks_connector.sales import manual as sales_manual

	fields = ["quickbooks_id", "quickbooks_entity", "is_return", "docstatus"]
	values = frappe.db.get_value(doctype, name, fields, as_dict=True)
	if not values or values.docstatus != 1:
		frappe.throw(_("{0} {1} is not submitted").format(doctype, name))
	if not values.quickbooks_id:
		doc = frappe.get_doc(doctype, name)
		if doctype == "Sales Invoice":
			result = sales_manual.manual_create_credit_memo(name) if values.is_return else invoice_push.create_qb_invoice_from_sales_invoice(doc)
		else:
			result = purchase_manual.manual_create_vendor_credit(name) if values.is_return else bill_push.create_qb_bill_from_purchase_invoice(doc)
		if isinstance(result, dict) and result.get("success") is False:
			frappe.throw(_("Could not send {0} {1} to QuickBooks first: {2}").format(doctype, name, result.get("error")))
		values = frappe.db.get_value(doctype, name, fields, as_dict=True)
		if not values.quickbooks_id:
			frappe.throw(_("Could not send {0} {1} to QuickBooks first").format(doctype, name))
	entity = values.quickbooks_entity or {
		("Sales Invoice", 0): "Invoice", ("Sales Invoice", 1): "CreditMemo",
		("Purchase Invoice", 0): "Bill", ("Purchase Invoice", 1): "VendorCredit"}[(doctype, cint(values.is_return))]
	if entity not in ("Invoice", "CreditMemo", "Bill", "VendorCredit"):
		not_supported(_("a payment against {0} {1}, which is a QuickBooks {2}").format(doctype, name, entity))
	return entity, str(values.quickbooks_id)


def reference_lines(pe, kind, api):
	"""QuickBooks payment lines for the Payment Entry's references: one per
	invoice / bill (amount = allocated) and per credit / debit note (amount =
	the credit used). Order references have no QuickBooks counterpart: that
	money stays unapplied."""
	spec = KINDS[kind]
	totals = {}
	for ref in pe.get("references"):
		if ref.reference_doctype in ("Sales Order", "Purchase Order"):
			continue
		amount = abs(flt(ref.allocated_amount))
		if ref.reference_doctype == "Journal Entry":
			if not amount:
				continue
			from quickbooks_connector.journals import push as qb_journal_push

			# the JournalEntry is applied like an invoice (A/R or A/P debit) or a credit
			entity, qb_id = "JournalEntry", qb_journal_push.ensure_pushed(ref.reference_name, api)
			totals[(entity, qb_id)] = totals.get((entity, qb_id), 0) + amount
			continue
		if ref.reference_doctype != spec["ref_doctype"]:
			not_supported(_("a payment allocated to {0} {1}").format(ref.reference_doctype, ref.reference_name))
		if not amount:
			continue
		entity, qb_id = ensure_reference(ref.reference_doctype, ref.reference_name, api)
		totals[(entity, qb_id)] = totals.get((entity, qb_id), 0) + amount
	return [line(amount, qb_id, entity) for (entity, qb_id), amount in totals.items()]


def line(amount, txn_id, txn_type):
	return {"Amount": flt(amount, 2), "LinkedTxn": [{"TxnId": str(txn_id), "TxnType": txn_type}]}


# ------------------------------------------------------------------ create


def create(pe, api, settings):
	from quickbooks_connector.masters import ensure as qb_masters

	kind = kind_of(pe)
	spec = KINDS[kind]
	party_id = qb_masters.ensure_master(spec["party_doctype"], pe.party, api)
	lines = reference_lines(pe, kind, api)
	currency, rate, amount = party_currency_and_rate(pe, kind)
	reused = amended_original(pe) if kind == "receive" else None
	# QuickBooks pays bills only from a bank or card account: a supplier payment
	# from another account (Cash - UTC = Undeposited Funds) goes out as a
	# JournalEntry, applied to its bills by a $0 BillPayment, like an advance
	as_journal = kind == "pay" and bool(lines) and not can_pay_bills(api, settings, pe.paid_from)

	deduction = None
	if deductions(pe):
		if kind == "pay" and not lines:
			not_supported(_("deductions on a supplier advance"))
		if as_journal:
			not_supported(_("deductions on a supplier payment from {0}, which can't pay bills in QuickBooks").format(pe.paid_from))
		deduction = _deduction_for(pe, kind, api, settings, party_id, currency, rate)
		# QuickBooks refuses a credit in a payment that pays no invoice: the
		# JournalEntry of an advance stays on its own until an invoice is paid
		if lines:
			lines.append(line(deduction["amount"], deduction["Id"], "JournalEntry"))

	try:
		if kind == "pay" and (not lines or as_journal):
			saved = push_advance_journal(pe, api, settings, party_id, currency, rate, amount,
				label=_("supplier payment") if as_journal else None)
			entity, role = "JournalEntry", "Main"
		else:
			payload = payment_payload(pe, kind, api, settings, party_id, lines, currency, rate, amount)
			if reused:
				current = _get(api, "Payment", reused)
				payload.update({"Id": reused, "SyncToken": current["SyncToken"]})
			saved = _post(api, spec["entity"], payload, pe)
			entity, role = spec["entity"], "Main"
	except Exception:
		if deduction:  # nothing applies it yet: remove it again (kept for the retry if that fails)
			_take_back(api, "JournalEntry", deduction["Id"])
		raise

	_saved(pe, entity, saved, role)
	what = _("updated (amendment)") if reused else _("created")
	message = _("QuickBooks {0} {1} {2}").format(entity, saved["Id"], what)
	if deduction:
		message += _("; deductions as Journal Entry {0}").format(deduction["Id"])
	pe.add_comment("Comment", message)
	_log(f"ERPNext Payment Entry -> QuickBooks {entity} {'updated' if reused else 'created'}", pe, entity, saved,
		{"lines": lines})
	if as_journal:  # a failure here leaves the journal linked: Retry / Update in QuickBooks makes the link
		# the journal is in QuickBooks: keep its Entity Map row even if the link
		# fails and the caller rolls back, or the next retry makes a second journal
		frappe.db.commit()
		link = _sync_advance_link(pe, api, settings, frappe._dict(qbo_entity="JournalEntry", qbo_id=str(saved["Id"])))
		message += "; " + link["message"]
	return {"status": "synced", "entity": entity, "qb_id": saved["Id"], "message": message}


def payment_payload(pe, kind, api, settings, party_id, lines, currency, rate, amount):
	from quickbooks_connector.masters import accounts as qb_accounts

	spec = KINDS[kind]
	payload = {
		spec["party_ref"]: {"value": party_id},
		"TxnDate": str(getdate(pe.posting_date)),
		"TotalAmt": flt(amount, 2),
		"PrivateNote": qb_refs.private_note(pe.name, pe.get("remarks")),
		"Line": lines,
		**_currency_fields(pe, currency, rate),
	}
	number = reference_number(pe, spec["entity"])
	if kind == "receive":
		deposit = qb_accounts.qbo_account_for(api, settings, pe.paid_to)
		payload["DepositToAccountRef"] = {"value": str(deposit["Id"])}
		payload["PaymentRefNum"] = number
		method = qb_accounts.payment_method_for(api, pe.mode_of_payment)
		if method:
			payload["PaymentMethodRef"] = {"value": method}
	else:
		payload["DocNumber"] = number
		payload.update(bill_payment_source(api, settings, pe.paid_from))
	return payload


def bill_payment_source(api, settings, account, zero_amount=False):
	"""PayType + account of a BillPayment, from the QuickBooks type of the
	account it is paid from (sandbox V6: Check and CreditCard both work).
	zero_amount: a $0 BillPayment that only links records moves no money, so
	an account that is neither bank nor card (e.g. Undeposited Funds) is
	replaced by a QuickBooks bank account, as for the other $0 links."""
	from quickbooks_connector.masters import accounts as qb_accounts

	qbo = qb_accounts.qbo_account_for(api, settings, account)
	if qbo.get("AccountType") == "Credit Card":
		return {"PayType": "CreditCard", "CreditCardPayment": {"CCAccountRef": {"value": str(qbo["Id"])}}}
	if qbo.get("AccountType") == "Bank":
		return {"PayType": "Check", "CheckPayment": {"BankAccountRef": {"value": str(qbo["Id"])}}}
	if zero_amount:
		from quickbooks_connector.payments import credits as qb_credits

		return {"PayType": "Check", "CheckPayment": {"BankAccountRef": {"value": str(qb_credits._bank_account_id(api))}}}
	frappe.throw(_("QuickBooks can't pay bills from {0} ({1} account {2}): link {3} to a Bank or Credit Card account in "
		"Quickbooks Setting → Account Links").format(qbo.get("Name"), qbo.get("AccountType"), qbo.get("Id"), account))


def reference_number(pe, entity):
	"""PaymentRefNum / DocNumber: the bank reference when there is one, else
	the Payment Entry name; at most 21 characters (sandbox V10)."""
	if pe.get("reference_no"):
		return qb_refs.doc_number(pe.reference_no)
	return qb_refs.doc_number(pe.name, entity, DOCTYPE)


def amended_original(pe):
	"""QuickBooks Payment id of the cancelled Payment Entry this one amends.
	Cancel set it to $0 (QuickBooks can't void it); the amendment fills the
	same Payment again instead of making a second one."""
	if not pe.get("amended_from"):
		return None
	row = frappe.db.get_value(qb_entity_map.DOCTYPE, {"reference_doctype": DOCTYPE, "reference_name": pe.amended_from,
		"qbo_entity": "Payment", "link_role": ["in", ["Main", "", None]]}, ["qbo_id", "status"], as_dict=True)
	if row and row.status not in qb_deleted.REMOVED:  # deleted or voided in QuickBooks: a new one is made
		return row.qbo_id
	return None


# ------------------------------------------------------------------ journals


def deductions(pe):
	"""Deduction rows QuickBooks gets (exchange gain / loss rows are left
	out: QuickBooks books its own on the payment)."""
	return [d for d in pe.get("deductions") or [] if flt(d.amount) and not cint(d.get("is_exchange_gain_loss"))]


def push_deduction_journal(pe, kind, api, settings, party_id, currency, rate):
	"""The deductions as one QuickBooks JournalEntry: each row on its own
	account (debit when ERPNext debits it), balanced on the party's A/R or
	A/P account with the party as Entity. Applied in the payment like a
	credit (sandbox V3, F2, G3)."""
	from quickbooks_connector.masters import accounts as qb_accounts

	rows = deductions(pe)
	net = sum(flt(d.amount) for d in rows)
	# Receive: a deduction must lower what the customer pays (net debit).
	# Pay: it must lower what is paid to the supplier (net credit).
	if (kind == "receive" and net <= 0) or (kind == "pay" and net >= 0):
		not_supported(_("deductions that add to the amount owed (net {0})").format(net))
	# the deduction in party currency: what the allocations need beyond the money
	_c, _r, amount = party_currency_and_rate(pe, kind)
	party_amount = flt(flt(pe.total_allocated_amount) + flt(pe.unallocated_amount) - amount, 2) if kind == "receive" \
		else flt(amount - flt(pe.total_allocated_amount) - flt(pe.unallocated_amount), 2)
	party_amount = abs(party_amount) or flt(abs(net) / rate, 2)

	lines, used = [], 0
	for i, d in enumerate(rows):
		share = flt(party_amount - used, 2) if i == len(rows) - 1 else flt(abs(flt(d.amount)) / abs(net) * party_amount, 2)
		used += share
		account = qb_accounts.qbo_account_for(api, settings, d.account, create=True)
		lines.append(_je_line(share, "Debit" if flt(d.amount) > 0 else "Credit", account["Id"], description=d.get("description")))
	party_account = pe.paid_from if kind == "receive" else pe.paid_to
	party_qbo = qb_accounts.qbo_account_for(api, settings, party_account)
	entity_type = KINDS[kind]["entity_type"]
	lines.append(_je_line(party_amount, "Credit" if kind == "receive" else "Debit", party_qbo["Id"],
		entity=(entity_type, party_id)))
	payload = {
		"TxnDate": str(getdate(pe.posting_date)),
		"DocNumber": qb_refs.doc_number(f"{pe.name}-D", "JournalEntry", DOCTYPE),
		"PrivateNote": qb_refs.private_note(pe.name, _("deductions of the payment")),
		"Line": lines,
		**_currency_fields(pe, currency, rate),
	}
	saved = _post(api, "JournalEntry", payload, pe)
	return {"Id": str(saved["Id"]), "amount": party_amount, "record": saved}


def _deduction_for(pe, kind, api, settings, party_id, currency, rate):
	"""
	The deduction JournalEntry of the payment: the one an earlier, failed
	push made (its Entity Map row, still in QuickBooks), else a new one. A
	new one is recorded at once, before the payment is sent (#31).

	Parameters:
		pe (Document, required): The Payment Entry.
		kind (str, required): "receive" or "pay".
		api (QuickBooksAPI, required): The QuickBooks client.
		settings (Document, required): Quickbooks Setting.
		party_id (str, required): QuickBooks customer or vendor id.
		currency (str, required): Party currency.
		rate (float, required): Exchange rate.

	Returns:
		dict: Id, amount (party currency) and record.
	"""
	row = qb_entity_map.for_document(DOCTYPE, pe.name, role="Deduction")
	if row and row.status == "Linked":
		current = _get(api, "JournalEntry", row.qbo_id, missing_ok=True)
		if current:
			amount = next((flt(l.get("Amount"), 2) for l in current.get("Line", [])
				if (l.get("JournalEntryLineDetail") or {}).get("Entity")), 0)
			return {"Id": str(current["Id"]), "amount": amount, "record": current}
	deduction = push_deduction_journal(pe, kind, api, settings, party_id, currency, rate)
	qb_entity_map.record(DOCTYPE, pe.name, "JournalEntry", deduction["record"], "Push", origin="ERPNext", role="Deduction")
	# shown on the form; its Entity Map row (role Deduction) drives cancel
	frappe.db.set_value(DOCTYPE, pe.name, "quickbooks_journal_id", str(deduction["Id"]), update_modified=False)
	pe.set("quickbooks_journal_id", str(deduction["Id"]))
	return deduction


def can_pay_bills(api, settings, account):
	"""
	True when QuickBooks can pay bills from the account (a BillPayment needs
	a Bank or Credit Card account).

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		settings (Document, required): Quickbooks Setting.
		account (str, required): ERPNext account paid from.

	Returns:
		bool
	"""
	from quickbooks_connector.masters import accounts as qb_accounts

	return qb_accounts.qbo_account_for(api, settings, account).get("AccountType") in ("Bank", "Credit Card")


def push_advance_journal(pe, api, settings, party_id, currency, rate, amount, label=None):
	"""A supplier payment with nothing allocated: QuickBooks needs a bill on
	every BillPayment (sandbox V6b), so the money goes out as a JournalEntry
	(Dr A/P with the vendor, Cr bank). Linked to bills later by a $0
	BillPayment (sandbox F2, G4). Also a supplier payment from an account
	QuickBooks can't pay bills from (label "supplier payment"), linked to its
	bills at once."""
	from quickbooks_connector.masters import accounts as qb_accounts

	payable = qb_accounts.qbo_account_for(api, settings, pe.paid_to)
	bank = qb_accounts.qbo_account_for(api, settings, pe.paid_from)
	payload = {
		"TxnDate": str(getdate(pe.posting_date)),
		"DocNumber": reference_number(pe, "JournalEntry"),
		"PrivateNote": qb_refs.private_note(pe.name, (label or _("supplier advance")) + (f" - {pe.remarks}" if pe.get("remarks") else "")),
		"Line": [
			_je_line(amount, "Debit", payable["Id"], entity=("Vendor", party_id)),
			_je_line(amount, "Credit", bank["Id"]),
		],
		**_currency_fields(pe, currency, rate),
	}
	return _post(api, "JournalEntry", payload, pe)


def _je_line(amount, posting, account_id, entity=None, description=None):
	detail = {"PostingType": posting, "AccountRef": {"value": str(account_id)}}
	if entity:
		detail["Entity"] = {"Type": entity[0], "EntityRef": {"value": str(entity[1])}}
	out = {"Amount": flt(amount, 2), "DetailType": "JournalEntryLineDetail", "JournalEntryLineDetail": detail}
	if description:
		out["Description"] = str(description)[:4000]
	return out


# ------------------------------------------------------------------ update


def main_row(name):
	return qb_entity_map.for_document(DOCTYPE, name) if name else None


def _linked_main(name):
	row = main_row(name)
	return row if row and row.status == "Linked" else None


def update_allocations(pe, api, settings):
	"""The Payment Entry's allocations changed in ERPNext (reconciliation,
	advances allocated on an invoice, unreconcile): rewrite the QuickBooks
	payment's lines, keeping everything else as it is in QuickBooks."""
	row = _linked_main(pe.name)
	if not row:
		return {"status": "skipped", "message": _("{0} is not linked to a live QuickBooks record").format(pe.name)}
	kind = kind_of(pe)
	if row.qbo_entity == "JournalEntry":
		result = _sync_advance_link(pe, api, settings, row)
		_mark_synced(pe)  # the update hook set Pending; the advance's JE itself is unchanged
		return result
	current = _get(api, row.qbo_entity, row.qbo_id)
	lines = reference_lines(pe, kind, api)
	lines += _deduction_lines(api, pe, current, lines)
	if row.origin == "QuickBooks" and any(_txn(l)[0] in ("CreditMemo", "VendorCredit", "JournalEntry")
			for l in current.get("Line", [])):
		lines = _keep_credit_lines(kind, row, current, lines)
	if _same_lines(current.get("Line", []), lines):
		_saved(pe, row.qbo_entity, current, "Main")
		return {"status": "synced", "entity": row.qbo_entity, "qb_id": row.qbo_id,
			"message": _("QuickBooks {0} {1} already has these allocations").format(row.qbo_entity, row.qbo_id)}
	if row.qbo_entity == "BillPayment" and not lines:
		return _bill_payment_to_advance(pe, api, settings, row, current)
	saved = _post(api, row.qbo_entity, {"Id": row.qbo_id, "SyncToken": current["SyncToken"], "sparse": True, "Line": lines,
		**({"VendorRef": current["VendorRef"], "PayType": current["PayType"]} if row.qbo_entity == "BillPayment"
			else {"CustomerRef": current["CustomerRef"]})}, pe)
	_saved(pe, row.qbo_entity, saved, "Main")
	message = _("QuickBooks {0} {1}: allocations updated").format(row.qbo_entity, row.qbo_id)
	pe.add_comment("Comment", message)
	_log(f"ERPNext Payment Entry allocations -> QuickBooks {row.qbo_entity}", pe, row.qbo_entity, saved, {"lines": lines})
	return {"status": "synced", "entity": row.qbo_entity, "qb_id": row.qbo_id, "message": message}


def _deduction_lines(api, pe, current, invoice_lines):
	"""The payment line that applies the deduction JournalEntry, or none.

	QuickBooks refuses a credit in a payment that pays no invoice, so the
	JournalEntry stays out of the payment while nothing is allocated, and is
	applied again once an invoice is (advance allocated later).

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		pe (Document, required): The Payment Entry.
		current (dict, required): The QuickBooks payment as it is now.
		invoice_lines (list, required): The payment lines for the allocations.

	Returns:
		list: Zero or one payment line.
	"""
	deduction = qb_entity_map.for_document(DOCTYPE, pe.name, role="Deduction")
	if not invoice_lines or not deduction or deduction.status != "Linked":
		return []
	je_id = str(deduction.qbo_id)
	applied = [l for l in current.get("Line", []) if _txn(l) == ("JournalEntry", je_id)]
	if applied:
		return applied[:1]
	journal = _get(api, "JournalEntry", je_id)
	amount = sum(flt(l.get("Amount")) for l in journal.get("Line", [])
		if (l.get("JournalEntryLineDetail") or {}).get("Entity"))
	return [line(amount, je_id, "JournalEntry")]


def _sync_advance_link(pe, api, settings, row):
	"""Supplier advance (JournalEntry): one $0 BillPayment applies it to the
	bills ERPNext allocated it to; deleted when nothing is allocated."""
	from quickbooks_connector.masters import ensure as qb_masters

	lines = reference_lines(pe, "pay", api)
	link = qb_entity_map.for_document(DOCTYPE, pe.name, role="Advance Link")
	link = link if link and link.status == "Linked" else None
	if not lines:
		if link:
			_delete(api, pe, "BillPayment", link.qbo_id)
			qb_entity_map.set_status("BillPayment", link.qbo_id, "Deleted in QuickBooks")
		return {"status": "synced", "entity": "JournalEntry", "qb_id": row.qbo_id,
			"message": _("Supplier advance {0} is not allocated in QuickBooks").format(row.qbo_id)}
	total = sum(l["Amount"] for l in lines)
	currency, rate, _amount = party_currency_and_rate(pe, "pay")
	payload = {
		"VendorRef": {"value": qb_masters.ensure_master("Supplier", pe.party, api)},
		"TxnDate": str(getdate(pe.posting_date)),
		"TotalAmt": 0,
		"PrivateNote": qb_refs.private_note(pe.name, _("supplier advance applied to bills")),
		"Line": lines + [line(total, row.qbo_id, "JournalEntry")],
		**bill_payment_source(api, settings, pe.paid_from, zero_amount=True),  # links only: no money moves
		**_currency_fields(pe, currency, rate),
	}
	if link:
		current = _get(api, "BillPayment", link.qbo_id)
		if _same_lines(current.get("Line", []), payload["Line"]):
			return {"status": "synced", "entity": "BillPayment", "qb_id": link.qbo_id,
				"message": _("Supplier advance already applied in QuickBooks")}
		payload.update({"Id": link.qbo_id, "SyncToken": current["SyncToken"]})
	saved = _post(api, "BillPayment", payload, pe)
	qb_entity_map.record(DOCTYPE, pe.name, "BillPayment", saved, "Push", origin="ERPNext", role="Advance Link")
	message = _("Supplier advance (Journal Entry {0}) applied to bills in QuickBooks by BillPayment {1}").format(
		row.qbo_id, saved["Id"])
	pe.add_comment("Comment", message)
	_log("ERPNext advance allocation -> QuickBooks BillPayment", pe, "BillPayment", saved, {"lines": payload["Line"]})
	return {"status": "synced", "entity": "BillPayment", "qb_id": saved["Id"], "message": message}


def _keep_credit_lines(kind, row, current, money_lines):
	"""
	New lines for a payment made in QuickBooks that also applies credits (C4).
	The credits stay applied: their lines, and the part of the invoice lines
	they pay, are kept; the Payment Entry's allocations give the money
	lines. Credits pay the first invoices of the payment, as the pull
	assumed when it allocated the money (qb_payments.desired_allocations).

	Parameters:
		kind (str, required): "receive" or "pay".
		row (dict, required): The Entity Map row of the payment.
		current (dict, required): The payment as QuickBooks has it.
		money_lines (list, required): Lines from the Payment Entry's allocations.

	Returns:
		list: The payment's new lines.
	"""
	from quickbooks_connector.payments import pull as qb_payments
	from quickbooks_connector.journals import links as qb_journal_links

	spec = KINDS[kind]
	journal_kinds = {qbo_id: what for _je, qbo_id, _amount, what in
		qb_journal_links.journal_lines(qb_payments.PAY_SPECS[spec["entity"]], current)}
	credits, charges = [], []
	for qb_line in current.get("Line", []):
		txn_type, txn_id = _txn(qb_line)
		if txn_type == spec["credit"] or journal_kinds.get(txn_id) == "credit":
			credits.append(line(qb_line.get("Amount"), txn_id, txn_type))
		elif txn_type == spec["doc"]:
			charges.append((txn_id, flt(qb_line.get("Amount"))))
		elif txn_type == "JournalEntry" and txn_id not in journal_kinds:
			not_supported(_("re-allocating QuickBooks {0} {1}, which applies JournalEntry {2} that is not in ERPNext").format(
				row.qbo_entity, row.qbo_id, txn_id))
	left, share = sum(flt(c["Amount"]) for c in credits), {}
	for txn_id, amount in charges:
		used = round(min(left, amount), 2)
		if used > 0:
			share[txn_id] = round(share.get(txn_id, 0) + used, 2)
			left -= used
	if left > 0.005:
		not_supported(_("re-allocating QuickBooks {0} {1}: its credits pay more than its {2} lines").format(
			row.qbo_entity, row.qbo_id, spec["doc"]))
	out = []
	for qb_line in money_lines:
		txn_type, txn_id = _txn(qb_line)
		if txn_type == spec["doc"] and txn_id in share:
			qb_line = line(flt(qb_line["Amount"]) + share.pop(txn_id), txn_id, txn_type)
		out.append(qb_line)
	out += [line(amount, txn_id, spec["doc"]) for txn_id, amount in share.items()]
	money = sum(flt(l["Amount"]) for l in out) - sum(flt(c["Amount"]) for c in credits)
	if row.qbo_entity == "BillPayment" and money < flt(current.get("TotalAmt")) - 0.005:
		not_supported(_("leaving money unallocated on QuickBooks BillPayment {0}, which also applies vendor credits").format(row.qbo_id))
	return out + credits


def _txn(qb_line):
	txn = (qb_line.get("LinkedTxn") or [{}])[0]
	return txn.get("TxnType"), str(txn.get("TxnId"))


def _same_lines(current, wanted):
	def key(lines):
		return sorted((_txn(l), flt(l.get("Amount"), 2)) for l in lines)
	return key(current) == key(wanted)


# ------------------------------------------------------------------ cancel


# what is removed first: links, then the payment, then the journals it applies
_CANCEL_ORDER = {"Advance Link": 0, "Credit Link": 0, "Reference Link": 0, "Main": 1, "": 1, None: 1,
	"Deduction": 2, "Advance": 2}


def remove_from_quickbooks(pe, api=None):
	"""Payment Entry cancelled: take its QuickBooks records out, links first,
	then the payment, then the journal entries it applied (a journal entry
	deleted while a payment still applies it silently shrinks that payment,
	sandbox V9). A customer Payment is set to $0 (QuickBooks refuses void,
	sandbox V5); BillPayments and JournalEntries are deleted, after a comment
	and Sync Log entry recording what they were. Never raises: failures
	become Sync Issues."""
	from quickbooks_connector.core import push_lock as qb_push_lock
	from quickbooks_connector.core.client import QuickBooksAPI

	# wait for a running push, then read its rows too (no commit inside on_cancel)
	qb_push_lock.hold(DOCTYPE, pe.name, fresh=False)
	rows = qb_entity_map.rows_for_document(DOCTYPE, pe.name, latest=True)
	known = {(r.qbo_entity, str(r.qbo_id)) for r in rows}
	# deleted or voided in QuickBooks already: nothing to remove (a voided payment can't be voided again)
	known |= {(r.qbo_entity, str(r.qbo_id)) for r in qb_entity_map.rows_for_document(DOCTYPE, pe.name, status=None)
		if r.status in qb_deleted.REMOVED}
	for field, entity in (("quickbooks_payment_id", "Payment"), ("quickbooks_bill_payment_id", "BillPayment"),
			("quickbooks_journal_id", "JournalEntry")):
		if pe.get(field) and (entity, str(pe.get(field))) not in known:
			rows.append(frappe._dict(qbo_entity=entity, qbo_id=str(pe.get(field)), link_role="Main"))
	if pe.get("quickbooks_id") and pe.get("quickbooks_entity") and (pe.quickbooks_entity, str(pe.quickbooks_id)) not in known:
		rows.append(frappe._dict(qbo_entity=pe.quickbooks_entity, qbo_id=str(pe.quickbooks_id), link_role="Main"))
	if not rows:
		return []
	api = api or QuickBooksAPI()
	done = []
	main_failed = False
	for row in sorted(rows, key=lambda r: _CANCEL_ORDER.get(r.link_role, 1)):
		role = row.link_role or "Main"
		if role in ("Deduction", "Advance") and main_failed:
			continue  # still applied by the payment: removing it would change the payment
		try:
			# the pull must not take our own void / $0 / delete for one made in QuickBooks
			qb_push_registry.remember_deleted(row.qbo_entity, row.qbo_id, DOCTYPE, pe.name)
			how = _remove(api, pe, row.qbo_entity, row.qbo_id, role)
		except Exception as e:
			frappe.clear_messages()
			if role == "Main":
				main_failed = True
			frappe.log_error("QB Payment Entry Cancel Error", f"{pe.name}: {row.qbo_entity} {row.qbo_id}: {e}")
			qb_issues.record_failure("Push", _("Could not remove QuickBooks {0} {1}: {2}").format(row.qbo_entity, row.qbo_id, e),
				entity=row.qbo_entity, qbo_id=row.qbo_id, reference_doctype=DOCTYPE, reference_name=pe.name, operation="Cancel",
				details={"error": str(e), "traceback": frappe.get_traceback()})
			continue
		done.append((row.qbo_entity, row.qbo_id, how))
		qb_entity_map.set_status(row.qbo_entity, row.qbo_id, "Cancelled" if how == "set to 0" else "Deleted in QuickBooks")
	if done and not main_failed:
		qb_issues.resolve("Push", reference_doctype=DOCTYPE, reference_name=pe.name)
		main = next((d for d in done if d[2] in ("set to 0", "deleted")), None)
		frappe.db.set_value(DOCTYPE, pe.name, {"quickbooks_sync_status": "Voided" if main and main[2] == "set to 0" else "Deleted",
			"quickbooks_sync_error": ""}, update_modified=False)
	return done


def _remove(api, pe, entity, qb_id, role):
	if entity == "Payment" and role == "Main":
		return _zero_payment(api, pe, qb_id)
	_delete(api, pe, entity, qb_id)
	return "deleted"


def _zero_payment(api, pe, qb_id):
	"""Void, else (error 6000, every time on the sandbox) an update to $0 with
	no lines, which frees the invoices the same way."""
	current = _get(api, "Payment", qb_id, missing_ok=True)
	if not current:
		return "already gone"
	body = {"Id": str(qb_id), "SyncToken": str(current["SyncToken"]), "sparse": True}
	try:
		api.make_request("payment", method="POST", data=body, params={**PARAMS, "operation": "void"})
		how = "voided"
	except frappe.ValidationError:
		frappe.clear_messages()
		current = _get(api, "Payment", qb_id)
		saved = api.make_request("payment", method="POST", data={"Id": str(qb_id), "SyncToken": str(current["SyncToken"]),
			"sparse": True, "TotalAmt": 0, "Line": [], "PrivateNote": qb_refs.private_note(pe.name, _("cancelled in ERPNext"))},
			params=PARAMS).get("Payment") or {}
		qb_entity_map.record(DOCTYPE, pe.name, "Payment", saved, "Push", status="Cancelled")
		how = "set to 0"
	_log(f"ERPNext Payment Entry Cancelled -> QuickBooks Payment {how}", pe, "Payment", {"Id": qb_id}, {})
	frappe.msgprint(_("QuickBooks payment {0} {1}.").format(qb_id, how), indicator="green", alert=True)
	return "set to 0" if how == "set to 0" else "voided"


def _delete(api, pe, entity, qb_id):
	"""Delete with a record of what it was (comment + Sync Log), like bills."""
	from quickbooks_connector.core.cancel import _record_qb_deletion

	current = _get(api, entity, qb_id, missing_ok=True)
	if not current:
		return
	_record_qb_deletion(pe, entity, "delete", current)
	api.make_request(entity.lower(), method="POST", data={"Id": str(qb_id), "SyncToken": str(current["SyncToken"])},
		params={**PARAMS, "operation": "delete"})


def _delete_quietly(api, entity, qb_id):
	"""
	Delete a record the push has just created and nothing applies yet.
	Never raises.

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		entity (str, required): QuickBooks entity.
		qb_id (str, required): QuickBooks id.

	Returns:
		bool: True when the record is gone from QuickBooks.
	"""
	try:
		current = _get(api, entity, qb_id, missing_ok=True)
		if current:
			api.make_request(entity.lower(), method="POST", data={"Id": str(qb_id), "SyncToken": str(current["SyncToken"])},
				params={**PARAMS, "operation": "delete"})
		return True
	except Exception as e:
		frappe.clear_messages()
		frappe.log_error("QB cleanup failed", f"{entity} {qb_id}: {e}")
		return False


def _take_back(api, entity, qb_id):
	"""
	A later step failed: delete the record just created and drop its Entity
	Map row. When the delete fails the row stays, so a retry reuses the
	record instead of making another one.

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		entity (str, required): QuickBooks entity.
		qb_id (str, required): QuickBooks id.

	Returns:
		None
	"""
	if _delete_quietly(api, entity, qb_id):
		qb_entity_map.forget(entity, qb_id)


def _bill_payment_to_advance(pe, api, settings, row, current):
	"""
	A supplier payment lost every allocation in ERPNext (C3). QuickBooks
	refuses a BillPayment without a bill, so the money becomes a supplier
	advance JournalEntry (as create() pushes an unallocated supplier
	payment) and the BillPayment is deleted. The journal is posted first;
	when the delete fails, the journal is removed again.

	Parameters:
		pe (Document, required): The Payment Entry, now without allocations.
		api (QuickBooksAPI, required): The API client.
		settings (Document, required): Quickbooks Setting.
		row (dict, required): The Entity Map row of the BillPayment.
		current (dict, required): The BillPayment as QuickBooks has it.

	Returns:
		dict: The push result.
	"""
	from quickbooks_connector.masters import ensure as qb_masters

	if deductions(pe):
		not_supported(_("deductions on a supplier advance"))
	party_id = qb_masters.ensure_master("Supplier", pe.party, api)
	currency, rate, amount = party_currency_and_rate(pe, "pay")
	saved = push_advance_journal(pe, api, settings, party_id, currency, rate, amount)
	try:
		qb_push_registry.remember_deleted("BillPayment", row.qbo_id, DOCTYPE, pe.name)
		api.make_request("billpayment", method="POST", data={"Id": str(row.qbo_id), "SyncToken": str(current["SyncToken"])},
			params={**PARAMS, "operation": "delete"})
	except Exception:
		_delete_quietly(api, "JournalEntry", saved["Id"])
		raise
	qb_entity_map.set_status("BillPayment", row.qbo_id, "Cancelled")
	frappe.db.set_value(DOCTYPE, pe.name, "quickbooks_bill_payment_id", None, update_modified=False)
	pe.set("quickbooks_bill_payment_id", None)
	_saved(pe, "JournalEntry", saved, "Main")
	message = _("No allocations left: QuickBooks BillPayment {0} deleted, the money is now supplier advance Journal Entry {1}").format(
		row.qbo_id, saved["Id"])
	pe.add_comment("Comment", message)
	_log("ERPNext Payment Entry unallocated -> QuickBooks supplier advance", pe, "JournalEntry", saved,
		{"deleted_bill_payment": row.qbo_id})
	return {"status": "synced", "entity": "JournalEntry", "qb_id": str(saved["Id"]), "message": message}


# ------------------------------------------------------------------ helpers


def _get(api, entity, qb_id, missing_ok=False):
	return api.make_request(f"{entity.lower()}/{qb_id}", params=PARAMS, missing_ok=missing_ok).get(entity) or {}


def _post(api, entity, payload, pe):
	"""POST a record pushed from the Payment Entry; the push registry knows it
	before the push commits (qb_push_registry)."""
	saved = qb_push_registry.post(api, entity, payload, DOCTYPE, pe.name, PARAMS)
	if not saved or not saved.get("Id"):
		frappe.throw(_("QuickBooks returned no {0}").format(entity))
	return saved


def _saved(pe, entity, saved, role):
	"""Link fields on the Payment Entry + Entity Map row with the SyncToken."""
	field = {"Payment": "quickbooks_payment_id", "BillPayment": "quickbooks_bill_payment_id",
		"JournalEntry": "quickbooks_journal_id"}.get(entity, "quickbooks_id")
	values = {
		field: str(saved["Id"]),
		"quickbooks_entity": entity,
		"quickbooks_sync_token": str(saved.get("SyncToken") or ""),
		"quickbooks_sync_status": "Synced",
		"quickbooks_sync_error": "",
		"quickbooks_sync_timestamp": now_datetime(),
	}
	number = saved.get("PaymentRefNum") or saved.get("DocNumber")
	if number:
		values["quickbooks_doc_number"] = number
	frappe.db.set_value(DOCTYPE, pe.name, values, update_modified=False)
	for key, value in values.items():
		pe.set(key, value)
	qb_entity_map.record(DOCTYPE, pe.name, entity, saved, "Push", origin="ERPNext", role=role)
	if role == "Main":
		from quickbooks_connector.pull import deleted as qb_deleted

		qb_deleted.after_push(DOCTYPE, pe.name, entity, saved)


def _resend_deduction(pe, api, settings):
	"""
	The deduction JournalEntry was deleted in QuickBooks while the payment
	stays: make it again (update_allocations then applies it to the payment).

	Parameters:
		pe (Document, required): The Payment Entry.
		api (QuickBooksAPI, required): The QuickBooks client.
		settings (Document, required): Quickbooks Setting.

	Returns:
		None
	"""
	from quickbooks_connector.pull import deleted as qb_deleted
	from quickbooks_connector.masters import ensure as qb_masters

	row = qb_entity_map.for_document(DOCTYPE, pe.name, role="Deduction")
	if not row or row.status not in qb_deleted.REMOVED or not deductions(pe):
		return
	kind = kind_of(pe)
	party_id = qb_masters.ensure_master(KINDS[kind]["party_doctype"], pe.party, api)
	currency, rate, _amount = party_currency_and_rate(pe, kind)
	deduction = push_deduction_journal(pe, kind, api, settings, party_id, currency, rate)
	qb_entity_map.record(DOCTYPE, pe.name, "JournalEntry", deduction["record"], "Push", origin="ERPNext", role="Deduction")
	frappe.db.set_value(DOCTYPE, pe.name, "quickbooks_journal_id", str(deduction["Id"]), update_modified=False)
	pe.set("quickbooks_journal_id", str(deduction["Id"]))
	message = _("QuickBooks JournalEntry {0} (deductions) was {1} in QuickBooks; sent again as JournalEntry {2}.").format(
		row.qbo_id, _(qb_deleted.KINDS[row.status].verb), deduction["Id"])
	pe.add_comment("Comment", message)
	qb_deleted.close_issue(DOCTYPE, pe.name, message)


def _mark_synced(pe):
	values = {"quickbooks_sync_status": "Synced", "quickbooks_sync_error": "", "quickbooks_sync_timestamp": now_datetime()}
	frappe.db.set_value(DOCTYPE, pe.name, values, update_modified=False)
	for key, value in values.items():
		pe.set(key, value)


def _mark(pe, status, error):
	try:
		frappe.db.set_value(DOCTYPE, pe.name, {"quickbooks_sync_status": status, "quickbooks_sync_error": error},
			update_modified=False)
	except Exception:
		pass


def _log(action, pe, entity, saved, details):
	from quickbooks_connector.core.sync_log import log_action

	log_action(action, {"payment_entry": pe.name, "qb_id": saved.get("Id"), "sync_token": saved.get("SyncToken"),
		"total": saved.get("TotalAmt"), **details}, status="Success", entity_type=entity, entity_id=saved.get("Id"))
