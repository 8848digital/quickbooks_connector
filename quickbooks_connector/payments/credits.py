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

from quickbooks_connector.core import push_registry as qb_push_registry

ENTITY = "CreditApplication"


def link_credit_notes(ctx, spec, record, credit_links):
	"""spec: qb_payments.PaySpec; credit_links: [(credit QuickBooks id, amount)]."""
	# (document, amount QuickBooks applied to it in this payment), in line
	# order. Every applied document must be in ERPNext: otherwise its share
	# of the credit would land on the others.
	targets, line_amount = [], {}
	for line in record.get("Line", []):
		for txn in line.get("LinkedTxn", []):
			if txn.get("TxnType") == spec.doc_type:
				name = frappe.db.get_value(spec.ref_doctype,
					{"quickbooks_id": str(txn.get("TxnId")), "docstatus": 1, "is_return": 0}, "name")
				if not name:
					frappe.throw(_("QuickBooks {0} {1} applied by {2} {3} is not in ERPNext").format(
						spec.doc_type, txn.get("TxnId"), spec.entity, record.get("Id")))
				if name not in line_amount:
					targets.append(name)
				line_amount[name] = line_amount.get(name, 0) + flt(line.get("Amount"))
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
			from quickbooks_connector.pull.specs import SPECS

			ctx.partial(SPECS[spec.entity], record, note.name, _(
				"QuickBooks applied {0} of {1} {2} ({3}) to {4}, but only {5} of its credit is open in ERPNext"
				" (already used against {6}). Check the credit in both systems: mismatch").format(
				wanted, spec.credit_type, credit_id, note.name, ", ".join(targets) or "-", open_credit,
				note.return_against or "-"), "Total Mismatch")
		for target in targets:
			if remaining <= 0:
				break
			outstanding = flt(frappe.db.get_value(spec.ref_doctype, target, "outstanding_amount"))
			# never more than QuickBooks applied to this document in this payment
			room = line_amount[target] - already_applied(note.name, target)
			allocate = min(remaining, outstanding, room)
			line_amount[target] -= max(allocate, 0)
			if allocate <= 0:
				continue
			je = _allocation_entry(spec, note.name, target, allocate, record, key)
			ctx.note("updated", spec.entity, record, f"credit {note.name} applied to {target} ({allocate})", je.name,
				doctype="Journal Entry")
			remaining -= allocate


def entries_of_payment(qbo_payment_id):
	"""
	Submitted credit Journal Entries the pull made for one QuickBooks payment.

	Parameters:
		qbo_payment_id (str, required): The QuickBooks Payment / BillPayment id.

	Returns:
		list: Journal Entry names.
	"""
	return frappe.get_all("Journal Entry", filters={"quickbooks_entity": ENTITY, "docstatus": 1,
		"quickbooks_id": ["like", f"{qbo_payment_id}-%"]}, pluck="name", order_by="creation desc")


def cancel_for_payment(ctx, spec, record, how):
	"""
	Cancel the credit Journal Entries of a QuickBooks payment that was deleted
	or voided (gap audit G5): QuickBooks no longer applies the credit, so the
	credit note is open again in ERPNext too. ERPNext only; QuickBooks is not
	called.

	Parameters:
		ctx (PullContext, required): The running pull.
		spec (PaySpec, required): The payment spec.
		record (dict, required): The QuickBooks payment (at least Id).
		how (str, required): "Deleted" or "Voided".

	Returns:
		list: The cancelled Journal Entry names.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	names = entries_of_payment(record.get("Id"))
	for name in names:
		je = frappe.get_doc("Journal Entry", name)
		je.flags.from_quickbooks = True
		je.flags.ignore_permissions = True
		je.cancel()
		je.add_comment("Comment", _("Cancelled because the QuickBooks {0} {1} that applied this credit was {2}.").format(
			spec.entity, record.get("Id"), how.lower()))
		qb_entity_map.record("Journal Entry", name, ENTITY, {"Id": je.quickbooks_id}, "Pull", origin="QuickBooks",
			status="Deleted in QuickBooks" if how == "Deleted" else "Cancelled")
		ctx.note("updated", spec.entity, record, f"{how.lower()} in QuickBooks: credit entry cancelled", name,
			doctype="Journal Entry")
	return names


def already_applied(note_name, target):
	"""Amount of the credit note already allocated to target, by any voucher
	(Payment Ledger: vouchers that touch both the note and the target)."""
	via_others = abs(flt(frappe.db.sql("""
		select sum(t.amount) from `tabPayment Ledger Entry` t
		where t.against_voucher_no = %(target)s and t.delinked = 0 and t.voucher_no != %(target)s
			and t.voucher_no in (select n.voucher_no from `tabPayment Ledger Entry` n
				where n.against_voucher_no = %(note)s and n.delinked = 0 and n.voucher_no != %(note)s)
	""", {"target": target, "note": note_name})[0][0]))
	# a return applied to its own original ("Update Outstanding for Self" unticked)
	direct = abs(flt(frappe.db.sql("""
		select sum(amount) from `tabPayment Ledger Entry`
		where voucher_no = %(note)s and against_voucher_no = %(target)s and delinked = 0
	""", {"target": target, "note": note_name})[0][0]))
	return via_others + direct


def _allocation_entry(spec, note_name, target, amount, record, key):
	from quickbooks_connector.core import entity_map as qb_entity_map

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


# ------------------------------------------------------------- push


PUSHED = {
	# doctype: (original entity, credit entity, payment endpoint, party ref)
	"Sales Invoice": ("Invoice", "CreditMemo", "payment", "CustomerRef"),
	"Purchase Invoice": ("Bill", "VendorCredit", "billpayment", "VendorRef"),
}


def apply_pushed_credit(api, doc, credit_id):
	"""A credit / debit note pushed from ERPNext that ERPNext applied to its
	original ("Update Outstanding for Self" unticked): apply the QuickBooks
	CreditMemo / VendorCredit to the same Invoice / Bill, through a $0
	payment, the way QuickBooks' own "apply credit" does. Otherwise the
	credit sits unapplied in QuickBooks while ERPNext shows it applied.
	Returns the QuickBooks payment id, or None when there is nothing to do."""
	from frappe.utils import cint

	from quickbooks_connector.core.constants import MINOR_VERSION

	if not doc.get("is_return") or not doc.get("return_against") or cint(doc.get("update_outstanding_for_self")):
		return None
	original_entity, credit_entity, endpoint, party_ref = PUSHED[doc.doctype]
	original_id = frappe.db.get_value(doc.doctype, doc.return_against, "quickbooks_id")
	if not original_id:
		return None
	params = {"minorversion": MINOR_VERSION}
	original = api.make_request(f"{original_entity.lower()}/{original_id}", params=params, missing_ok=True).get(original_entity)
	credit = api.make_request(f"{credit_entity.lower()}/{credit_id}", params=params, missing_ok=True).get(credit_entity)
	if not original or not credit:
		return None
	open_credit = flt(credit.get("RemainingCredit") if credit.get("RemainingCredit") is not None else credit.get("Balance"))
	amount = min(open_credit, flt(original.get("Balance")))
	if amount <= 0:
		return None
	payload = {
		party_ref: original[party_ref],
		"TotalAmt": 0,
		"PrivateNote": f"ERPNext {doc.name} applied to {doc.return_against}",
		"Line": [
			{"Amount": amount, "LinkedTxn": [{"TxnId": str(original_id), "TxnType": original_entity}]},
			{"Amount": amount, "LinkedTxn": [{"TxnId": str(credit_id), "TxnType": credit_entity}]},
		],
	}
	if original.get("CurrencyRef"):
		payload["CurrencyRef"] = original["CurrencyRef"]
	if endpoint == "billpayment":
		payload.update({"PayType": "Check", "CheckPayment": {"BankAccountRef": {"value": _bank_account_id(api)}}})
	entity = "BillPayment" if endpoint == "billpayment" else "Payment"
	payment = qb_push_registry.post(api, entity, payload, doc.doctype, doc.name, params)
	doc.add_comment("Comment", _("Applied to {0} in QuickBooks too ({1} {2} → {3} {4}, {5}).").format(
		doc.return_against, credit_entity, credit_id, original_entity, original_id, amount))
	return payment.get("Id")


def _bank_account_id(api):
	"""A QuickBooks bank account for the $0 bill payment (no money moves)."""
	from quickbooks_connector.core.constants import MINOR_VERSION

	rows = api.make_request("query", params={"query": "SELECT * FROM Account WHERE AccountType = 'Bank' MAXRESULTS 1",
		"minorversion": MINOR_VERSION}).get("QueryResponse", {}).get("Account", [])
	if not rows:
		frappe.throw(_("QuickBooks has no bank account to apply the vendor credit with"))
	return rows[0]["Id"]
