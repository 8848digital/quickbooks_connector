"""QuickBooks expenses (entity "Purchase": cash, cheque and card purchases)
→ ERPNext.

- Payee is a Vendor: a paid Purchase Invoice (is_paid, paid from the
  QuickBooks bank / card account).
- Otherwise (customer, employee or no payee): a Journal Entry, expense
  accounts debited, the bank / card account credited.

Card refunds / credits (Credit = true) are the reverse: a vendor payee
gives a paid Purchase Invoice return (debit note, money back into the
card account), any other payee a Journal Entry with the sides swapped.

Edits (new SyncToken with a financial change) cancel and amend; deletes
(CDC) cancel.
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate, now_datetime

from quickbooks_connector.masters import accounts as qb_accounts
from quickbooks_connector.masters import classes as qb_classes

ENTITY = "Purchase"
MODES = {"Cash": "Cash", "Check": "Cheque", "CreditCard": "Credit Card"}


def linked(record_id):
	"""(doctype, name, docstatus) of the ERPNext document for this expense."""
	for doctype in ("Purchase Invoice", "Journal Entry"):
		for docstatus in (1, 2):
			name = frappe.db.get_value(doctype, {"quickbooks_id": str(record_id), "quickbooks_entity": ENTITY,
				"docstatus": docstatus}, "name", order_by="creation desc")
			if name:
				return doctype, name, docstatus
	from quickbooks_connector.core import entity_map as qb_entity_map

	return qb_entity_map.linked_document(ENTITY, record_id, ("Purchase Invoice", "Journal Entry"))


def wants_purchase_invoice(record):
	return (record.get("EntityRef") or {}).get("type") == "Vendor"


def is_refund(record):
	return bool(record.get("Credit"))


def apply_purchase(ctx, record):
	reason = pushed_refund(record)
	if reason:
		ctx.note("skipped", ENTITY, record, reason)
		return
	found = linked(record["Id"])
	token = str(record.get("SyncToken"))
	if found:
		doctype, name, docstatus = found
		stored = frappe.db.get_value(doctype, name, "quickbooks_sync_token")
		if docstatus != 1 or stored == token:
			ctx.note("skipped", ENTITY, record, "already in ERPNext", name, doctype=doctype)
			return
		doc = frappe.get_doc(doctype, name)
		changes = financial_changes(doc, record) + qb_classes.changes(doc, record, ctx)
		if not changes:
			doc.db_set({"quickbooks_sync_token": token,
				**({"remarks": record["PrivateNote"]} if record.get("PrivateNote") and doctype == "Purchase Invoice" else {})})
			ctx.note("updated", ENTITY, record, "edited in QuickBooks (not financial): token updated", name, doctype=doctype)
			return
		cancel(doc)
		same_type = (doctype == "Purchase Invoice") == wants_purchase_invoice(record)
		new = build(ctx, record, amended_from=name if same_type else None)
		new.insert(ignore_permissions=True)
		new.submit()
		_record(new, record)
		new.add_comment("Comment", _("Replaces {0} {1}: the expense was edited in QuickBooks ({2}).").format(
			doctype, name, ", ".join(changes)))
		ctx.note("updated", ENTITY, record, f"edited in QuickBooks: amended ({', '.join(changes)})", new.name, doctype=new.doctype)
		return
	new = build(ctx, record)
	new.insert(ignore_permissions=True)
	new.submit()
	_record(new, record)
	ctx.note("created", ENTITY, record, "created", new.name, doctype=new.doctype)


def pushed_refund(record):
	"""
	Why a QuickBooks Purchase must not be pulled: a Check pushed for an
	ERPNext refund Payment Entry (qb_refund_push), or an expense pushed for
	a paid Purchase Invoice (qb_purchase_push) whose link is still being
	saved; or None.

	Parameters:
		record (dict, required): The QuickBooks Purchase.

	Returns:
		str | None
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.core import push_registry as qb_push_registry

	row = qb_entity_map.get(ENTITY, record["Id"])
	if row and row.reference_doctype == "Payment Entry":
		return _("linked to Payment Entry {0}").format(row.reference_name)
	origin = qb_push_registry.pushed_from_erpnext(ENTITY, record, ("Payment Entry", "Purchase Invoice"))
	if origin and not row:
		return _("pushed from ERPNext {0} {1} (push still saving its link)").format(*origin)
	return None


def cancel_deleted(ctx, record):
	found = linked(record["Id"])
	if not found or found[2] != 1:
		return
	doctype, name, _docstatus = found
	doc = frappe.get_doc(doctype, name)
	cancel(doc)
	doc.db_set("quickbooks_sync_token", None)
	from quickbooks_connector.core import entity_map as qb_entity_map

	qb_entity_map.record(doctype, name, ENTITY, record, "Pull", status="Deleted in QuickBooks")
	doc.add_comment("Comment", _("Cancelled because the expense was deleted in QuickBooks (Id {0}).").format(record.get("Id")))
	ctx.note("updated", ENTITY, record, "deleted in QuickBooks: cancelled", name, doctype=doctype)


def cancel(doc):
	doc.flags.from_quickbooks = True
	doc.flags.ignore_permissions = True
	doc.cancel()


def _record(doc, record):
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.core.sync_log import log_action

	qb_entity_map.record(doc.doctype, doc.name, ENTITY, record, "Pull", origin="QuickBooks")
	log_action(f"QuickBooks Expense -> ERPNext {doc.doctype}",
		{"qb_id": record.get("Id"), "document": doc.name, "total": record.get("TotalAmt")},
		status="Success", entity_type=ENTITY, entity_id=record.get("Id"))


# ------------------------------------------------------------- compare


def _lines(record):
	return sorted(round(flt(l.get("Amount")), 2) for l in record.get("Line", [])
		if l.get("DetailType") in ("AccountBasedExpenseLineDetail", "ItemBasedExpenseLineDetail"))


def financial_changes(doc, record):
	changes = []
	if doc.doctype == "Purchase Invoice":
		erp_lines = sorted(round(abs(flt(r.amount)), 2) for r in doc.items)
		total = abs(flt(doc.grand_total))
		qbo_lines, qbo_total = _lines(record), flt(record.get("TotalAmt"))
		same_lines = erp_lines == qbo_lines
	else:
		# company currency: rows may be in different currencies. Expense
		# lines are the debits (credits for a refund), the paying account
		# the other side.
		rate = flt(record.get("ExchangeRate")) or 1
		line_side, pay_side = ("credit", "debit") if is_refund(record) else ("debit", "credit")
		erp_lines = sorted(round(flt(r.get(line_side)), 2) for r in doc.accounts if flt(r.get(line_side)))
		qbo_lines = sorted(round(x * rate, 2) for x in _lines(record))
		total, qbo_total = sum(flt(r.get(pay_side)) for r in doc.accounts), flt(record.get("TotalAmt")) * rate
		# a cent of rounding may sit on one line (_absorb_rounding)
		same_lines = len(erp_lines) == len(qbo_lines) and all(abs(x - y) <= 0.011 for x, y in zip(erp_lines, qbo_lines))
	if not same_lines:
		changes.append("lines")
	if abs(round(flt(total), 2) - round(qbo_total, 2)) > 0.01 * max(1, len(getattr(doc, "accounts", None) or [])):
		changes.append("total")
	if record.get("TxnDate") and getdate(record["TxnDate"]) != getdate(doc.posting_date):
		changes.append("date")
	if (doc.doctype == "Purchase Invoice") != wants_purchase_invoice(record):
		changes.append("payee")
	elif doc.doctype == "Purchase Invoice" and bool(getattr(doc, "is_return", 0)) != is_refund(record):
		changes.append("refund")
	return changes


# ------------------------------------------------------------- build


def build(ctx, record, amended_from=None):
	return (_build_purchase_invoice if wants_purchase_invoice(record) else _build_journal_entry)(ctx, record, amended_from)


def _common(record):
	return {
		"quickbooks_id": str(record["Id"]),
		"quickbooks_entity": ENTITY,
		"quickbooks_sync_token": str(record.get("SyncToken")),
		"quickbooks_doc_number": record.get("DocNumber"),
	}


def _build_purchase_invoice(ctx, record, amended_from):
	from quickbooks_connector.pull.specs import SPECS

	pay_account = qb_accounts.ensure_account(ctx, record["AccountRef"])
	bill_like = dict(record)
	bill_like["VendorRef"] = record["EntityRef"]
	# a refund is a return (negative quantities), built like a vendor credit
	doc = ctx.build(SPECS["VendorCredit" if is_refund(record) else "Bill"], bill_like, amended_from=amended_from)
	doc.update({
		**_common(record),
		"is_paid": 1,
		"mode_of_payment": mode_of_payment(record.get("PaymentType"), ctx.company, pay_account),
		"cash_bank_account": pay_account,
		"bill_no": record.get("DocNumber") or f"QB-EXP-{record['Id']}",
	})
	doc.remarks = record.get("PrivateNote") or doc.remarks
	doc.run_method("set_missing_values")
	doc.run_method("calculate_taxes_and_totals")
	# paid in full from the QuickBooks bank / card account (a refund: negative,
	# i.e. the money goes back into that account)
	doc.paid_amount = doc.grand_total
	return doc


def _build_journal_entry(ctx, record, amended_from):
	pay_account = qb_accounts.ensure_account(ctx, record["AccountRef"])
	company_currency = frappe.get_cached_value("Company", ctx.company, "default_currency")
	rate = flt(record.get("ExchangeRate")) or 1
	je = frappe.new_doc("Journal Entry")
	je.flags.from_quickbooks = True
	je.flags.ignore_permissions = True
	payee = (record.get("EntityRef") or {}).get("name")
	je.update({
		"company": ctx.company,
		"voucher_type": "Journal Entry",
		"posting_date": getdate(record.get("TxnDate")),
		"user_remark": " · ".join(x for x in (
			f"QuickBooks {'card refund' if is_refund(record) else 'expense'} {record.get('DocNumber') or record['Id']}",
			f"payee {payee}" if payee else None, record.get("PrivateNote")) if x),
		**_common(record),
	})
	if amended_from:
		je.amended_from = amended_from
	cost_center = frappe.get_cached_value("Company", ctx.company, "cost_center")
	txn_currency = (record.get("CurrencyRef") or {}).get("value") or company_currency

	def row(account, debit=0.0, credit=0.0):
		"""QuickBooks amounts are in the expense's currency; each row is in
		its account's currency (e.g. a EUR bank account, USD expense accounts)."""
		currency = frappe.get_cached_value("Account", account, "account_currency") or company_currency
		if currency == txn_currency:
			factor, exchange_rate = 1, rate if currency != company_currency else 1
		elif currency == company_currency:
			factor, exchange_rate = rate, 1
		else:
			frappe.throw(_("QuickBooks expense {0} is in {1} but account {2} is in {3}").format(
				record.get("Id"), txn_currency, account, currency))
		r = {"account": account, "debit_in_account_currency": flt(debit * factor, 2),
			"credit_in_account_currency": flt(credit * factor, 2), "exchange_rate": exchange_rate}
		if frappe.get_cached_value("Account", account, "report_type") == "Profit and Loss":
			r["cost_center"] = cost_center
		return r

	total = 0.0
	location = qb_classes.header_location(record, ctx)
	for line in record.get("Line", []):
		kind = line.get("DetailType")
		amount = flt(line.get("Amount"))
		if kind == "AccountBasedExpenseLineDetail":
			account = qb_accounts.ensure_account(ctx, line[kind]["AccountRef"])
		elif kind == "ItemBasedExpenseLineDetail":
			item = ctx.ensure_item(line[kind]["ItemRef"])
			account = item_expense_account(item, ctx.company) or frappe.get_cached_value("Company", ctx.company, "default_expense_account")
		else:
			continue
		je.append("accounts", qb_classes.apply_to_journal_row(row(account, debit=amount), line[kind], ctx, location))
		total += amount
	if not total:
		frappe.throw(_("QuickBooks expense {0} has no lines ERPNext can use").format(record.get("Id")))
	je.append("accounts", qb_classes.apply_to_journal_row(row(pay_account, credit=total), {}, ctx, location))
	if is_refund(record):
		# money back into the paying account, expenses reduced
		for r in je.accounts:
			r.debit_in_account_currency, r.credit_in_account_currency = r.credit_in_account_currency, r.debit_in_account_currency
	if any(r.exchange_rate != 1 for r in je.accounts):
		je.multi_currency = 1
		_absorb_rounding(je)
	from quickbooks_connector.masters import employee_party

	employee_party.mark_payee(ctx, je, record)
	return je


def _absorb_rounding(je):
	"""Lines converted one by one can differ from the converted total by a
	cent or two: put the difference on the largest company-currency row."""
	base = lambda r, f: flt(flt(r.get(f + "_in_account_currency")) * flt(r.exchange_rate), 2)
	difference = flt(sum(base(r, "credit") - base(r, "debit") for r in je.accounts), 2)
	if not difference:
		return
	if abs(difference) > 0.01 * len(je.accounts):
		return  # not rounding: let ERPNext report the difference
	# company-currency expense rows: debits, or credits on a refund
	for field, sign in (("debit_in_account_currency", 1), ("credit_in_account_currency", -1)):
		rows = [r for r in je.accounts if r.exchange_rate == 1 and flt(r.get(field))]
		if rows:
			target = max(rows, key=lambda r: flt(r.get(field)))
			target.set(field, flt(flt(target.get(field)) + sign * difference, 2))
			return


def item_expense_account(item_code, company):
	return frappe.db.get_value("Item Default", {"parent": item_code, "company": company}, "expense_account")


def mode_of_payment(payment_type, company, account):
	name = MODES.get(payment_type, "Bank Draft")
	if not frappe.db.exists("Mode of Payment", name):
		mop = frappe.get_doc({"doctype": "Mode of Payment", "mode_of_payment": name,
			"type": "Cash" if payment_type == "Cash" else "Bank"})
		mop.flags.ignore_permissions = True
		mop.insert()
	if not frappe.db.exists("Mode of Payment Account", {"parent": name, "company": company}):
		mop = frappe.get_doc("Mode of Payment", name)
		mop.append("accounts", {"company": company, "default_account": account})
		mop.flags.ignore_permissions = True
		mop.save()
	return name
