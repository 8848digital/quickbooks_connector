"""QuickBooks payment line on a JournalEntry → reconcile that Journal Entry
in ERPNext (gap G4).

A QuickBooks payment can have lines on a JournalEntry:

- a credit (the journal credits the customer or debits the vendor), applied
  to invoices or bills, often in a $0 payment. In ERPNext the Journal
  Entry's party row is reconciled against the invoice (apply_credits).
- a charge (the journal debits the customer or credits the vendor) that the
  payment's money pays. In ERPNext the Payment Entry is reconciled against
  the Journal Entry (apply_charges).

Both use ERPNext's reconcile_against_document, as the Payment
Reconciliation tool does. Only journals linked to an ERPNext Journal Entry
count; a payment pushed from ERPNext is left alone (is_from_erpnext).

A Payment Entry's own deduction or advance journal is not handled here
(qb_payment_relink.apply_journal_credits does that). Lowering or removing a
link that is already in ERPNext opens a "Not supported yet" Sync Issue.
"""

import frappe
from frappe import _
from frappe.utils import flt

ROLE = "Credit Link"  # with reference doctype Journal Entry (a Payment Entry's own journals use Payment Entry)


def journal_lines(spec, record):
	"""
	The payment's JournalEntry lines whose record is a submitted ERPNext
	Journal Entry that is not a Payment Entry's own journal.

	A journal that credits the party (a customer credit, a vendor debit) is a
	credit: it pays invoices. One that charges the party is paid by the
	payment's money, like an invoice.

	Parameters:
		spec (PaySpec, required): Payment or BillPayment spec.
		record (dict, required): QuickBooks Payment or BillPayment.

	Returns:
		list: (Journal Entry, QuickBooks id, amount, "credit" | "charge"), in line order.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	out = []
	for line in record.get("Line", []):
		for txn in line.get("LinkedTxn", []):
			if txn.get("TxnType") != "JournalEntry":
				continue
			found = qb_entity_map.linked_document("JournalEntry", txn.get("TxnId"), ("Journal Entry",))
			if found and found[2] == 1:
				out.append((found[1], str(txn.get("TxnId")), flt(line.get("Amount")), __kind(spec, found[1])))
	return out


def credit_total(spec, record):
	"""
	Sum of the payment's lines that apply an ERPNext journal credit.

	Parameters:
		spec (PaySpec, required): Payment or BillPayment spec.
		record (dict, required): QuickBooks Payment or BillPayment.

	Returns:
		float: What the journal credits pay; the money pays the rest.
	"""
	return sum(line[2] for line in journal_lines(spec, record) if line[3] == "credit")


def apply_credits(ctx, spec, record, party):
	"""
	Reconcile the journal credits this QuickBooks payment applies against the
	invoices or bills it pays. Runs before the Payment Entry is made, so the
	money allocates only what is left. A link already in ERPNext stays.

	Parameters:
		ctx (PullContext, required): The running pull.
		spec (PaySpec, required): Payment or BillPayment spec.
		record (dict, required): The QuickBooks payment.
		party (str, required): The ERPNext customer or supplier.

	Returns:
		tuple: (Journal Entry names, True when a link was added).
	"""
	from quickbooks_connector.payments.push import not_supported

	credits = [line for line in journal_lines(spec, record) if line[3] == "credit"]
	if not credits:
		return [], False
	plan, left = __plan(spec, record, credits)
	if left > 0.005:
		not_supported(_("QuickBooks {0} {1} applies a journal credit to something that is not an invoice or bill ({2} left)").format(
			spec.entity, record.get("Id"), round(left, 2)))
	changed = False
	for je, document, amount in plan:
		changed = __link_journal(spec, record, party, je, document, amount) or changed
	return sorted({line[0] for line in credits}), changed


def apply_charges(spec, record, pe):
	"""
	Allocate the Payment Entry's unallocated money to the journal charges the
	QuickBooks payment pays (a Journal Entry that debits the customer or
	credits the vendor). Runs after the Payment Entry is made or amended.

	Parameters:
		spec (PaySpec, required): Payment or BillPayment spec.
		record (dict, required): The QuickBooks payment.
		pe (Document, required): The submitted Payment Entry.

	Returns:
		list: Names of the Journal Entries allocated.
	"""
	charges = [line for line in journal_lines(spec, record) if line[3] == "charge"]
	for je, _id, amount, _kind in charges:
		__allocate_payment(spec, record, frappe.get_doc("Payment Entry", pe.name), je, amount)
	return [line[0] for line in charges]


def is_from_erpnext(spec, record):
	"""
	True when the QuickBooks payment was pushed from ERPNext: ERPNext made its
	links itself, the pull must not add them again.

	Parameters:
		spec (PaySpec, required): Payment or BillPayment spec.
		record (dict, required): The QuickBooks payment.

	Returns:
		bool
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.core import push_registry as qb_push_registry

	row = qb_entity_map.get(spec.entity, record.get("Id"))
	if row and row.origin == "ERPNext":
		return True
	return bool(qb_push_registry.pushed_from_erpnext(spec.entity, record))


def record_link(spec, record, journals):
	"""
	Entity Map row for a payment that only links journals ($0 payment), so a
	delete in QuickBooks can be found later.

	Parameters:
		spec (PaySpec, required): Payment or BillPayment spec.
		record (dict, required): The QuickBooks payment.
		journals (list, required): Journal Entry names from apply_credits().

	Returns:
		None
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	qb_entity_map.record("Journal Entry", journals[0], spec.entity, record, "Pull", origin="QuickBooks", role=ROLE)


def linked_journal(entity, qbo_id):
	"""
	The Journal Entry a $0 QuickBooks payment linked (record_link), if any.

	Parameters:
		entity (str, required): "Payment" or "BillPayment".
		qbo_id (str, required): The QuickBooks id.

	Returns:
		str | None: The Journal Entry name.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	row = qb_entity_map.get(entity, qbo_id)
	if row and row.link_role == ROLE and row.reference_doctype == "Journal Entry" and row.status == "Linked":
		return row.reference_name
	return None


def deleted(entity, record):
	"""
	A $0 QuickBooks payment that linked journals was deleted or voided.
	ERPNext keeps the links: a "Not supported yet" Sync Issue asks a person
	to remove them with Unreconcile Payment.

	Parameters:
		entity (str, required): "Payment" or "BillPayment".
		record (dict, required): The QuickBooks payment (at least Id).

	Returns:
		bool: False when the payment was not such a link (nothing to do),
		True when its links are already gone in ERPNext.
	"""
	from quickbooks_connector.payments.push import not_supported

	from quickbooks_connector.core import entity_map as qb_entity_map

	je = linked_journal(entity, record.get("Id"))
	if not je:
		return False
	if not __still_linked(je):  # a person removed the links (or cancelled the journal): done
		qb_entity_map.set_status(entity, record.get("Id"), "Cancelled")
		return True
	not_supported(_("QuickBooks {0} {1} was deleted or voided, but it linked Journal Entry {2} to invoices or bills; "
		"remove that link in ERPNext with Unreconcile Payment on {2}").format(entity, record.get("Id"), je))


def __still_linked(je):
	"""
	True while the submitted Journal Entry still references an invoice or bill.

	Parameters:
		je (str, required): The Journal Entry.

	Returns:
		bool
	"""
	if frappe.db.get_value("Journal Entry", je, "docstatus") != 1:
		return False
	return bool(frappe.db.exists("Journal Entry Account", {"parent": je,
		"reference_type": ["in", ["Sales Invoice", "Purchase Invoice"]]}))


def __plan(spec, record, credits):
	"""
	Pair the journal credits with the invoice lines, in order, after the
	credit memos (or vendor credits) of the same payment.

	Parameters:
		spec (PaySpec, required): Payment or BillPayment spec.
		record (dict, required): The QuickBooks payment.
		credits (list, required): Credit lines from journal_lines().

	Returns:
		tuple: ([(Journal Entry, document, amount)], credit left unpaired).
	"""
	charges, memo_credits = [], 0.0
	for line in record.get("Line", []):
		for txn in line.get("LinkedTxn", []):
			if txn.get("TxnType") == spec.credit_type:
				memo_credits += flt(line.get("Amount"))
			elif txn.get("TxnType") == spec.doc_type:
				name = frappe.db.get_value(spec.ref_doctype,
					{"quickbooks_id": str(txn.get("TxnId")), "docstatus": 1, "is_return": 0}, "name")
				if not name:
					frappe.throw(_("{0} {1} of QuickBooks {2} {3} is missing in ERPNext").format(
						spec.doc_type, txn.get("TxnId"), spec.entity, record.get("Id")))
				charges.append([name, flt(line.get("Amount"))])
	from quickbooks_connector.payments import pull as qb_payments

	memo_credits += qb_payments._deduction_credits(record)  # Payment Entries' own journals (apply_journal_credits)
	for charge in charges:  # those credits pay the first documents (as desired_allocations)
		used = min(memo_credits, charge[1])
		charge[1] -= used
		memo_credits -= used
	plan, left = [], 0.0
	for je, _id, amount, _kind in credits:
		for charge in charges:
			use = round(min(amount, charge[1]), 2)
			if use <= 0:
				continue
			plan.append((je, charge[0], use))
			charge[1] -= use
			amount -= use
		left += max(amount, 0)
	return plan, left


def __link_journal(spec, record, party, je, document, amount):
	"""
	Reconcile one Journal Entry party row against a document for an amount.

	Parameters:
		spec (PaySpec, required): Payment or BillPayment spec.
		record (dict, required): The QuickBooks payment.
		party (str, required): The customer or supplier.
		je (str, required): The Journal Entry.
		document (str, required): The invoice or bill.
		amount (float, required): What the journal pays on the document.

	Returns:
		bool: True when a link was added.
	"""
	from erpnext.accounts.utils import reconcile_against_document

	from quickbooks_connector.payments.push import not_supported

	side = "credit_in_account_currency" if spec.payment_type == "Receive" else "debit_in_account_currency"
	rows = frappe.get_all("Journal Entry Account", filters={"parent": je, "party_type": spec.party_type, "party": party},
		fields=["name", "account", "reference_type", "reference_name", side, "cost_center", "exchange_rate"], order_by="idx")
	linked = sum(flt(r[side]) for r in rows if r.reference_type == spec.ref_doctype and r.reference_name == document)
	need = round(amount - linked, 2)
	if need < -0.005:
		not_supported(_("lowering the amount QuickBooks {0} {1} applies from Journal Entry {2} to {3} ({4} in ERPNext, {5} in QuickBooks)").format(
			spec.entity, record.get("Id"), je, document, linked, amount))
	if need <= 0.005:
		return False
	free = [r for r in rows if not r.reference_type and flt(r[side]) >= need - 0.005]
	if not free:
		frappe.throw(_("Journal Entry {0} has no {1} row for {2} with {3} left to link to {4} (QuickBooks {5} {6})").format(
			je, side.split("_")[0], party, need, document, spec.entity, record.get("Id")))
	row = free[0]
	reconcile_against_document([frappe._dict({
		"voucher_type": "Journal Entry", "voucher_no": je, "voucher_detail_no": row.name,
		"against_voucher_type": spec.ref_doctype, "against_voucher": document,
		"account": row.account, "party_type": spec.party_type, "party": party,
		"exchange_rate": flt(row.exchange_rate) or 1, "is_advance": "No", "dr_or_cr": side,
		"unreconciled_amount": flt(row[side]), "unadjusted_amount": flt(row[side]),
		"allocated_amount": need, "difference_amount": 0, "cost_center": row.cost_center,
	})])
	frappe.get_doc("Journal Entry", je).add_comment("Comment", _("Linked to {0} ({1}) as in QuickBooks {2} {3}.").format(
		document, need, spec.entity, record.get("Id")))
	return True


def __allocate_payment(spec, record, pe, je, amount):
	"""
	Allocate part of the Payment Entry's unallocated amount to a journal charge.

	Parameters:
		spec (PaySpec, required): Payment or BillPayment spec.
		record (dict, required): The QuickBooks payment.
		pe (Document, required): The Payment Entry, fresh from the database.
		je (str, required): The Journal Entry the payment pays.
		amount (float, required): What QuickBooks applies to it.

	Returns:
		None
	"""
	from erpnext.accounts.utils import reconcile_against_document

	from quickbooks_connector.payments.push import not_supported

	linked = sum(flt(r.allocated_amount) for r in pe.references
		if r.reference_doctype == "Journal Entry" and r.reference_name == je)
	need = round(amount - linked, 2)
	if need < -0.005:
		not_supported(_("lowering the amount QuickBooks {0} {1} pays on Journal Entry {2} ({3} in ERPNext, {4} in QuickBooks)").format(
			spec.entity, record.get("Id"), je, linked, amount))
	if need <= 0.005:
		return
	if need > flt(pe.unallocated_amount) + 0.005:
		frappe.throw(_("Payment Entry {0} has {1} unallocated, QuickBooks {2} {3} pays {4} on Journal Entry {5}").format(
			pe.name, pe.unallocated_amount, spec.entity, record.get("Id"), need, je))
	receive = spec.payment_type == "Receive"
	pe.flags.from_quickbooks = True
	reconcile_against_document([frappe._dict({
		"voucher_type": "Payment Entry", "voucher_no": pe.name, "voucher_detail_no": None,
		"against_voucher_type": "Journal Entry", "against_voucher": je,
		"account": pe.paid_from if receive else pe.paid_to, "party_type": pe.party_type, "party": pe.party,
		"exchange_rate": 1, "is_advance": 0,
		"dr_or_cr": "credit_in_account_currency" if receive else "debit_in_account_currency",
		"unreconciled_amount": flt(pe.unallocated_amount),
		"unadjusted_amount": flt(pe.paid_amount if receive else pe.received_amount),
		"allocated_amount": need, "difference_amount": 0, "cost_center": pe.cost_center,
	})])


def __kind(spec, je):
	"""
	"credit" when the Journal Entry credits the customer (or debits the
	vendor) more than it charges, otherwise "charge".

	Parameters:
		spec (PaySpec, required): Payment or BillPayment spec.
		je (str, required): The Journal Entry.

	Returns:
		str
	"""
	rows = frappe.get_all("Journal Entry Account", filters={"parent": je, "party_type": spec.party_type},
		fields=["sum(debit_in_account_currency) as debit", "sum(credit_in_account_currency) as credit"])
	row = rows[0] if rows else frappe._dict()
	debit, credit = flt(row.debit), flt(row.credit)
	if spec.payment_type == "Receive":
		return "credit" if credit > debit else "charge"
	return "credit" if debit > credit else "charge"
