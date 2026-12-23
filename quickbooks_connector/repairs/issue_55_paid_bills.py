# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Repair for #55: paid Purchase Invoices that were pushed as open Bills.

Before #55 a paid Purchase Invoice (Is Paid) went to QuickBooks as a Bill,
so QuickBooks shows the supplier unpaid. The fix sends it as a Purchase
(expense) paid from the invoice's Cash/Bank Account. This repair finds the
submitted paid Purchase Invoices whose QuickBooks record is a Bill and,
for each one it can fix:

1. deletes the Bill in QuickBooks (a comment on the invoice and a Sync Log
   entry keep what it was; the pull is told the delete is ours);
2. clears the invoice's QuickBooks fields and pushes it again, now as a
   Purchase.

It skips, with the reason, a Bill that has a payment or credit applied in
QuickBooks (deleting it would leave that payment unapplied: fix it by
hand), a Bill not found in QuickBooks, and an invoice the Purchase push
does not support yet.

Dry run by default (lists the plan, changes nothing):

	bench --site site1.local execute quickbooks_connector.repairs.issue_55_paid_bills.run
	bench --site site1.local execute quickbooks_connector.repairs.issue_55_paid_bills.run --kwargs "{'dry_run': 0}"
"""

import frappe
from frappe.utils import cint, flt

from quickbooks_connector.core.constants import MINOR_VERSION

DOCTYPE = "Purchase Invoice"
FIX = "delete Bill, push as Purchase"


def invoices():
	"""
	Submitted paid Purchase Invoices (not returns) whose QuickBooks record
	is a Bill.

	Returns:
		list: frappe._dict rows (name, quickbooks_id, supplier, grand_total,
			currency, cash_bank_account), oldest first.
	"""
	return frappe.get_all(DOCTYPE, filters={"docstatus": 1, "is_paid": 1, "is_return": 0, "quickbooks_entity": "Bill",
		"quickbooks_id": ["is", "set"]}, fields=["name", "quickbooks_id", "supplier", "grand_total", "currency",
		"cash_bank_account", "posting_date"], order_by="posting_date asc, name asc")


def plan(api):
	"""
	What the repair would do for each invoice.

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.

	Returns:
		list: dicts with invoice, bill, total, balance, action (FIX or "skip") and reason.
	"""
	from quickbooks_connector.purchases import expense_push as qb_purchase_push

	out = []
	for row in invoices():
		bill = api.make_request(f"bill/{row.quickbooks_id}", params={"minorversion": MINOR_VERSION},
			missing_ok=True).get("Bill") or {}
		item = {"invoice": row.name, "supplier": row.supplier, "bill": row.quickbooks_id,
			"total": flt(row.grand_total, 2), "currency": row.currency, "paid_from": row.cash_bank_account,
			"qbo_total": bill.get("TotalAmt"), "balance": bill.get("Balance"), "action": FIX, "reason": ""}
		reason = _skip_reason(row, bill, qb_purchase_push)
		if reason:
			item.update(action="skip", reason=reason)
		out.append(item)
	return out


def run(dry_run=1):
	"""
	Print the repair plan; with dry_run=0 also carry it out.

	Parameters:
		dry_run (int, optional): 1 (default) changes nothing.

	Returns:
		dict: The plan and, after a real run, the result for each invoice.
	"""
	from quickbooks_connector.core.client import QuickBooksAPI

	dry_run = cint(dry_run)
	api = QuickBooksAPI()
	steps = plan(api)
	for step in steps:
		print(f"{step['invoice']}: Bill {step['bill']} total {step['qbo_total']} balance {step['balance']} "
			f"({step['currency']} {step['total']}, paid from {step['paid_from']}) -> {step['action']}"
			+ (f" ({step['reason']})" if step["reason"] else ""))
	print(f"{len(steps)} paid Purchase Invoice(s) pushed as a Bill; {sum(s['action'] == FIX for s in steps)} to fix.")
	if dry_run:
		print("Dry run: nothing changed.")
		return {"dry_run": 1, "plan": steps}
	done = []
	for step in steps:
		if step["action"] != FIX:
			continue
		try:
			done.append({"invoice": step["invoice"], **fix(api, step["invoice"], step["bill"])})
			frappe.db.commit()
		except Exception as e:
			frappe.db.rollback()
			done.append({"invoice": step["invoice"], "error": str(e)})
		print(done[-1])
	return {"dry_run": 0, "plan": steps, "done": done}


def fix(api, name, bill_id):
	"""
	Delete the invoice's Bill in QuickBooks and push the invoice again as a
	Purchase.

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		name (str, required): The Purchase Invoice.
		bill_id (str, required): Its QuickBooks Bill.

	Returns:
		dict: The deleted Bill and the new Purchase id.
	"""
	from quickbooks_connector.core import cancel as qb_cancel
	from quickbooks_connector.core import sync_log as sync_log
	from quickbooks_connector.purchases import bill_push as bill_push
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.core import push_registry as qb_push_registry

	pi = frappe.get_doc(DOCTYPE, name)
	qb_push_registry.remember_deleted("Bill", bill_id, DOCTYPE, name)  # the pull must not flag the delete
	bill = {}
	qb_cancel.remove_qb_transaction(api, "Bill", bill_id, before_remove=lambda operation, qbo: bill.update(qbo))
	sync_log.log_action("QuickBooks Bill deleted (#55 repair: paid Purchase Invoice sent as a Purchase)",
		{"document": name, "qb_id": bill_id, "doc_number": bill.get("DocNumber"), "amount": bill.get("TotalAmt")},
		status="Info", entity_type="Bill", entity_id=bill_id)
	qb_entity_map.set_status("Bill", bill_id, "Deleted in QuickBooks")
	fields = {"quickbooks_id": None, "quickbooks_entity": None, "quickbooks_sync_token": None,
		"quickbooks_sync_status": None, "quickbooks_sync_error": ""}
	frappe.db.set_value(DOCTYPE, name, {f: v for f, v in fields.items() if pi.meta.has_field(f)}, update_modified=False)
	pi.reload()
	result = bill_push.create_qb_bill_from_purchase_invoice(pi)
	pi.add_comment("Comment", f"#55 repair: QuickBooks Bill {bill_id} (DocNumber {bill.get('DocNumber') or '-'}, "
		f"amount {bill.get('TotalAmt')}) deleted, because QuickBooks showed this paid invoice unpaid. Sent again as "
		f"QuickBooks Purchase {result.get('qb_bill_id')} (paid from {pi.cash_bank_account}).")
	return {"deleted_bill": bill_id, "purchase": result.get("qb_bill_id")}


def _skip_reason(row, bill, qb_purchase_push):
	"""
	Why an invoice is left as it is, or "".

	Parameters:
		row (dict, required): The invoice row from invoices().
		bill (dict, required): Its QuickBooks Bill ({} when not found).
		qb_purchase_push (module, required): The Purchase push.

	Returns:
		str
	"""
	if not bill:
		return "Bill not found in QuickBooks"
	if bill.get("LinkedTxn"):
		linked = ", ".join(f"{t.get('TxnType')} {t.get('TxnId')}" for t in bill["LinkedTxn"])
		return f"Bill has {linked} applied in QuickBooks: fix by hand"
	if abs(flt(bill.get("Balance")) - flt(bill.get("TotalAmt"))) > 0.005:
		return f"Bill balance {bill.get('Balance')} differs from its total {bill.get('TotalAmt')}: fix by hand"
	try:
		qb_purchase_push.check(frappe.get_doc(DOCTYPE, row.name))
	except qb_purchase_push.NotSupported as e:
		return str(e)
	return ""
