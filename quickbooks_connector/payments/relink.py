"""QuickBooks payment links changed, money unchanged -> re-link in ERPNext.

When a QuickBooks Payment / BillPayment keeps its total but its LinkedTxn
lines change (an invoice added, removed or paid by a different amount), the
Payment Entry is not amended. Its references are changed in place:

- a removed or reduced link: Unreconcile Payment for that document;
- an added or increased link: erpnext reconcile_against_document.

Runs inside the pull (frappe.flags.in_quickbooks_pull), so the Payment Entry
and Unreconcile Payment hooks do not call QuickBooks back.
"""

import frappe
from frappe.utils import flt


def relink(pe, allocations, total, spec):
	"""
	Change the references of a submitted Payment Entry to the allocations
	QuickBooks now shows, without cancelling it.

	Parameters:
		pe (Document, required): The submitted Payment Entry.
		allocations (dict, required): {document name: amount} wanted.
		total (float, required): The QuickBooks payment total.
		spec (PaySpec, required): Payment or BillPayment spec.

	Returns:
		bool: True when done; False when only an amend can apply the change
		(the amount changed, foreign currency, or not enough outstanding).
	"""
	if not __link_only(pe, total, spec):
		return False
	current = current_allocations(pe, spec)
	wanted = {name: __money(amount) for name, amount in allocations.items() if __money(amount) > 0}
	changed = [n for n in set(current) | set(wanted) if abs(current.get(n, 0) - wanted.get(n, 0)) >= 0.01]
	if not changed:
		return True
	add = {n: wanted[n] for n in changed if wanted.get(n)}
	if not __fits(pe, spec, current, wanted, add):
		return False
	drop = [n for n in changed if current.get(n)]
	if drop:
		__unreconcile(pe, spec, drop)
	if add:
		__reconcile(frappe.get_doc("Payment Entry", pe.name), spec, add)
	return True


def apply_journal_credits(ctx, spec, record):
	"""
	A $0 QuickBooks payment that applies Payment Entries' own deduction
	journals (credits) to invoices or bills, as QuickBooks "apply credits
	automatically" makes: allocate those Payment Entries' unallocated amounts
	to the same documents.

	Parameters:
		ctx (PullContext, required): The pull context.
		spec (PaySpec, required): Payment or BillPayment spec.
		record (dict, required): The QuickBooks payment.

	Returns:
		bool: True when the record was such a payment (handled or noted).
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	credits = __journal_credits(record)
	if not credits:
		return False
	row = qb_entity_map.get(spec.entity, record["Id"])
	if row:
		same = str(row.sync_token) == str(record.get("SyncToken"))
		ctx.note("skipped", spec.entity, record, "already in ERPNext" if same
			else "journal credits re-applied in QuickBooks: change the allocation in ERPNext by hand", row.reference_name)
		return True
	plan = __credit_plan(credits, __charges(spec, record))
	for pe_name, adds in plan.items():
		pe = frappe.get_doc("Payment Entry", pe_name)
		current = current_allocations(pe, spec)
		wanted = {n: current.get(n, 0) + a for n, a in adds.items()}
		if sum(adds.values()) > flt(pe.unallocated_amount) + 0.005 or not __fits(pe, spec, current, {**current, **wanted}, wanted):
			ctx.note("failed", spec.entity, record, f"not enough unallocated on {pe_name} for the QuickBooks credit link", pe_name)
			return True
		__reconcile(pe, spec, wanted)
	qb_entity_map.record("Payment Entry", next(iter(plan)), spec.entity, record, "Pull", role="Credit Link")
	ctx.note("updated", spec.entity, record, "journal credits applied in QuickBooks: Payment Entries allocated", ", ".join(plan))
	return True


def keep_journal_credit_allocations(pe, spec, allocations, record):
	"""
	Keep the allocations a Payment Entry's deductions pay outside its own
	QuickBooks payment. A deduction journal that is not applied inside the
	payment can be applied to invoices by another (often $0) QuickBooks
	payment; those allocations are in ERPNext but not in this payment's lines.

	Parameters:
		pe (Document, required): The submitted Payment Entry.
		spec (PaySpec, required): Payment or BillPayment spec.
		allocations (dict, required): {document: amount} from this payment.
		record (dict, required): The QuickBooks payment.

	Returns:
		dict: The allocations to compare with, the extra allocations kept
		when they fit within the deductions not applied in this payment.
	"""
	from quickbooks_connector.payments import pull as qb_payments

	spare = sum(flt(d.amount) for d in pe.get("deductions") or []) - qb_payments._deduction_credits(record)
	if spare <= 0.005:
		return allocations
	current = current_allocations(pe, spec)
	wanted = {n: __money(a) for n, a in allocations.items()}
	extra = sum(max(0, current.get(n, 0) - wanted.get(n, 0)) for n in current)
	if extra <= 0.005 or extra > spare + 0.005:
		return allocations
	return {n: max(wanted.get(n, 0), current.get(n, 0)) for n in set(wanted) | set(current)}


def current_allocations(pe, spec):
	"""
	The Payment Entry's allocations to invoices or bills.

	Parameters:
		pe (Document, required): The Payment Entry.
		spec (PaySpec, required): Payment or BillPayment spec.

	Returns:
		dict: {document name: allocated amount}.
	"""
	out = {}
	for ref in pe.references:
		if ref.reference_doctype == spec.ref_doctype:
			out[ref.reference_name] = __money(out.get(ref.reference_name, 0) + flt(ref.allocated_amount))
	return out


def __link_only(pe, total, spec):
	"""
	True when the change can be only a link change: same paid amount, and
	the party account in the company currency (no exchange difference).

	Parameters:
		pe (Document, required): The Payment Entry.
		total (float, required): The QuickBooks payment total.
		spec (PaySpec, required): Payment or BillPayment spec.

	Returns:
		bool: True when the Payment Entry can be re-linked in place.
	"""
	paid = pe.paid_amount if spec.payment_type == "Receive" else pe.received_amount
	if abs(__money(paid) - __money(total)) >= 0.01:
		return False
	company_currency = frappe.get_cached_value("Company", pe.company, "default_currency")
	return __party_account_currency(pe, spec) == company_currency


def __fits(pe, spec, current, wanted, add):
	"""
	True when the new allocations fit the payment (money plus deductions)
	and each document's outstanding after the old links are removed.

	Parameters:
		pe (Document, required): The Payment Entry.
		spec (PaySpec, required): Payment or BillPayment spec.
		current (dict, required): Allocations now.
		wanted (dict, required): Allocations wanted.
		add (dict, required): Allocations to make.

	Returns:
		bool: True when every allocation fits.
	"""
	paid = pe.paid_amount if spec.payment_type == "Receive" else pe.received_amount
	paid = flt(paid) + sum(flt(d.amount) for d in pe.get("deductions") or [])
	other = sum(flt(r.allocated_amount) for r in pe.references if r.reference_doctype != spec.ref_doctype)
	if sum(wanted.values()) + other > paid + 0.005:
		return False
	for name, amount in add.items():
		outstanding = flt(frappe.db.get_value(spec.ref_doctype, name, "outstanding_amount"))
		if outstanding + current.get(name, 0) < amount - 0.005:
			return False
	return True


def __unreconcile(pe, spec, names):
	"""
	Remove the Payment Entry's links to these documents with an Unreconcile
	Payment.

	Parameters:
		pe (Document, required): The Payment Entry.
		spec (PaySpec, required): Payment or BillPayment spec.
		names (list, required): Documents to unlink.

	Returns:
		None
	"""
	doc = frappe.new_doc("Unreconcile Payment")
	doc.update({"company": pe.company, "voucher_type": "Payment Entry", "voucher_no": pe.name})
	doc.add_references()
	doc.allocations = [a for a in doc.allocations
		if a.reference_doctype == spec.ref_doctype and a.reference_name in names]
	doc.flags.from_quickbooks = True
	doc.flags.ignore_permissions = True
	doc.insert()
	doc.submit()


def __reconcile(pe, spec, add):
	"""
	Allocate the Payment Entry's unallocated amount to these documents.

	Parameters:
		pe (Document, required): The Payment Entry, reloaded.
		spec (PaySpec, required): Payment or BillPayment spec.
		add (dict, required): {document name: amount} to allocate, as the
			total wanted for that document.

	Returns:
		None
	"""
	from erpnext.accounts.utils import reconcile_against_document

	pe.flags.from_quickbooks = True
	current = current_allocations(pe, spec)
	receive = spec.payment_type == "Receive"
	args = []
	for name, amount in add.items():
		amount = __money(amount - current.get(name, 0))
		if amount <= 0:
			continue
		args.append(frappe._dict({
			"voucher_type": "Payment Entry", "voucher_no": pe.name, "voucher_detail_no": None,
			"against_voucher_type": spec.ref_doctype, "against_voucher": name,
			"account": pe.paid_from if receive else pe.paid_to,
			"party_type": pe.party_type, "party": pe.party, "exchange_rate": 1, "is_advance": 0,
			"dr_or_cr": "credit_in_account_currency" if receive else "debit_in_account_currency",
			"unreconciled_amount": flt(pe.unallocated_amount),
			"unadjusted_amount": flt(pe.paid_amount if receive else pe.received_amount),
			"allocated_amount": amount, "difference_amount": 0, "cost_center": pe.cost_center,
		}))
	if args:
		reconcile_against_document(args)


def __journal_credits(record):
	"""
	The payment's JournalEntry lines that are a Payment Entry's own journal.

	Parameters:
		record (dict, required): The QuickBooks payment.

	Returns:
		list: (Payment Entry name, amount) pairs.
	"""
	out = []
	for line in record.get("Line", []):
		for txn in line.get("LinkedTxn", []):
			if txn.get("TxnType") != "JournalEntry":
				continue
			pe = frappe.db.get_value("QuickBooks Entity Map", {"qbo_entity": "JournalEntry",
				"qbo_id": str(txn.get("TxnId")), "reference_doctype": "Payment Entry"}, "reference_name")
			if pe and frappe.db.get_value("Payment Entry", pe, "docstatus") == 1:
				out.append((pe, flt(line.get("Amount"))))
	return out


def __charges(spec, record):
	"""
	The invoices or bills the payment applies to, as ERPNext documents.

	Parameters:
		spec (PaySpec, required): Payment or BillPayment spec.
		record (dict, required): The QuickBooks payment.

	Returns:
		list: (document name, amount) pairs.
	"""
	out = []
	for line in record.get("Line", []):
		for txn in line.get("LinkedTxn", []):
			if txn.get("TxnType") == spec.doc_type:
				name = frappe.db.get_value(spec.ref_doctype,
					{"quickbooks_id": str(txn.get("TxnId")), "docstatus": 1, "is_return": 0}, "name")
				if name:
					out.append((name, flt(line.get("Amount"))))
	return out


def __credit_plan(credits, charges):
	"""
	Pair each credit with the charges in order.

	Parameters:
		credits (list, required): (Payment Entry, amount) pairs.
		charges (list, required): (document, amount) pairs.

	Returns:
		dict: {Payment Entry: {document: amount}}.
	"""
	plan, charges = {}, [list(c) for c in charges]
	for pe, amount in credits:
		for charge in charges:
			use = __money(min(amount, charge[1]))
			if use <= 0:
				continue
			plan.setdefault(pe, {})[charge[0]] = __money(plan.get(pe, {}).get(charge[0], 0) + use)
			charge[1] -= use
			amount -= use
	return plan


def __party_account_currency(pe, spec):
	"""
	Currency of the Payment Entry's party account.

	Parameters:
		pe (Document, required): The Payment Entry.
		spec (PaySpec, required): Payment or BillPayment spec.

	Returns:
		str: The account currency.
	"""
	account = pe.paid_from if spec.payment_type == "Receive" else pe.paid_to
	return frappe.get_cached_value("Account", account, "account_currency")


def __money(value):
	"""
	Round to cents.

	Parameters:
		value (float, required): An amount.

	Returns:
		float: The amount rounded to 2 places.
	"""
	return round(flt(value), 2)
