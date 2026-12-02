"""Link credit notes / debit notes (pulled or pushed) to the invoice / bill
QuickBooks applied them to.

QuickBooks applies a CreditMemo to an Invoice (VendorCredit to a Bill)
through a Payment (BillPayment), often a $0 one created automatically
("link credits to charges"). ERPNext gets the same link as a Credit Note /
Debit Note Journal Entry that allocates the note against the invoice, the
way ERPNext's Payment Reconciliation does it. One entry per QuickBooks
payment + credit, so a repeat pull doesn't link twice.
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate

ENTITY = "CreditApplication"


def link_credit_notes(ctx, spec, record, credit_links):
	"""spec: qb_payments.PaySpec; credit_links: [(credit QuickBooks id, amount)]."""
	targets = []
	for line in record.get("Line", []):
		for txn in line.get("LinkedTxn", []):
			if txn.get("TxnType") == spec.doc_type:
				name = frappe.db.get_value(spec.ref_doctype,
					{"quickbooks_id": str(txn.get("TxnId")), "docstatus": 1, "is_return": 0}, "name")
				if name:
					targets.append(name)
	for credit_id, amount in credit_links:
		key = f"{record['Id']}-{credit_id}"
		if frappe.db.exists("Journal Entry", {"quickbooks_id": key, "quickbooks_entity": ENTITY, "docstatus": 1}):
			continue
		note = frappe.db.get_value(spec.ref_doctype, {"quickbooks_id": credit_id, "is_return": 1, "docstatus": 1},
			["name", "outstanding_amount", "return_against"], as_dict=True)
		if not note:
			frappe.throw(_("QuickBooks {0} {1} applied by {2} {3} is not in ERPNext").format(
				spec.credit_type, credit_id, spec.entity, record.get("Id")))
		# The note's own open credit decides, not return_against: a return
		# against an invoice that was already paid keeps its credit open on
		# itself (update_outstanding_for_self), and QuickBooks may apply it
		# to other invoices ("Automatically apply credits"). A return whose
		# credit already reduced its original has nothing left to apply.
		# Already applied to these invoices in ERPNext (by an earlier pull, or
		# by hand through Payment Reconciliation / a Credit Note entry)?
		applied = sum(already_applied(note.name, target) for target in targets)
		wanted = flt(amount) - applied
		if wanted <= 0.01:
			continue
		open_credit = abs(flt(note.outstanding_amount))
		remaining = min(wanted, open_credit)
		if wanted - remaining > 0.01:
			from quickbooks_connector.qb_pull import SPECS

			ctx.partial(SPECS[spec.entity], record, note.name, _(
				"QuickBooks applied {0} of {1} {2} ({3}) to {4}, but only {5} of its credit is open in ERPNext"
				" (already used against {6}). Check the credit in both systems: mismatch").format(
				wanted, spec.credit_type, credit_id, note.name, ", ".join(targets) or "-", open_credit,
				note.return_against or "-"), "Total Mismatch")
		for target in targets:
			if remaining <= 0:
				break
			outstanding = flt(frappe.db.get_value(spec.ref_doctype, target, "outstanding_amount"))
			allocate = min(remaining, outstanding)
			if allocate <= 0:
				continue
			je = _allocation_entry(spec, note.name, target, allocate, record, key)
			ctx.note("updated", spec.entity, record, f"credit {note.name} applied to {target} ({allocate})", je.name,
				doctype="Journal Entry")
			remaining -= allocate


def already_applied(note_name, target):
	"""Amount of the credit note already allocated to target, by any voucher
	(Payment Ledger: vouchers that touch both the note and the target)."""
	return abs(flt(frappe.db.sql("""
		select sum(t.amount) from `tabPayment Ledger Entry` t
		where t.against_voucher_no = %(target)s and t.delinked = 0 and t.voucher_no != %(target)s
			and t.voucher_no in (select n.voucher_no from `tabPayment Ledger Entry` n
				where n.against_voucher_no = %(note)s and n.delinked = 0 and n.voucher_no != %(note)s)
	""", {"target": target, "note": note_name})[0][0]))


def _allocation_entry(spec, note_name, target, amount, record, key):
	from quickbooks_connector import qb_entity_map

	note = frappe.get_doc(spec.ref_doctype, note_name)
	selling = spec.ref_doctype == "Sales Invoice"
	account = note.debit_to if selling else note.credit_to
	party_type, party = ("Customer", note.customer) if selling else ("Supplier", note.supplier)
	company_currency = frappe.get_cached_value("Company", note.company, "default_currency")
	account_currency = frappe.get_cached_value("Account", account, "account_currency") or company_currency
	rate = flt(note.conversion_rate) or 1
	# Customer: credit the invoice, debit the credit note. Supplier: the reverse.
	against, back = ("credit_in_account_currency", "debit_in_account_currency") if selling \
		else ("debit_in_account_currency", "credit_in_account_currency")
	je = frappe.get_doc({
		"doctype": "Journal Entry",
		"voucher_type": "Credit Note" if selling else "Debit Note",
		"company": note.company,
		"posting_date": getdate(record.get("TxnDate")) if record.get("TxnDate") else getdate(),
		"multi_currency": 1 if account_currency != company_currency else 0,
		"user_remark": _("QuickBooks applied {0} to {1}").format(note_name, target),
		"quickbooks_id": key,
		"quickbooks_entity": ENTITY,
		"accounts": [
			{"account": account, "party_type": party_type, "party": party, against: amount,
			 "reference_type": spec.ref_doctype, "reference_name": target,
			 "exchange_rate": rate if account_currency != company_currency else 1},
			{"account": account, "party_type": party_type, "party": party, back: amount,
			 "reference_type": spec.ref_doctype, "reference_name": note_name,
			 "exchange_rate": rate if account_currency != company_currency else 1},
		],
	})
	je.flags.from_quickbooks = True
	je.flags.ignore_permissions = True
	je.flags.ignore_exchange_rate = True
	je.insert()
	je.submit()
	qb_entity_map.record("Journal Entry", je.name, ENTITY, {"Id": key}, "Pull", origin="QuickBooks")
	return je
