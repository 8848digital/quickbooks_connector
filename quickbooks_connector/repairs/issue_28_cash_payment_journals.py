# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Repair for #28: ACC-PAY-2026-00185-1 and its extra QuickBooks journals.

Auto-retry of ACC-PAY-2026-00185-1 (supplier payment from Cash - UTC) made a
new $205 JournalEntry in QuickBooks every 5 minutes (1040-1064), and once more
at 15:20 (1065). None of them is linked to anything. Only 1065 is in the
Entity Map (role Main of ACC-PAY-2026-00185-1); that row is removed. The payment's real
records are the ones its first version made: JournalEntry 1010 and the $0
BillPayment 1015 that applies it to Bill 1011 (ACC-PINV-2026-00202-1).

The repair:

1. deletes the extra journals in QuickBooks (each checked: memo of
   ACC-PAY-2026-00185-1, no linked transaction, no Entity Map row other
   than one of ACC-PAY-2026-00185-1, which is removed);
2. moves the Entity Map rows of JournalEntry 1010 (Main) and BillPayment
   1015 (Advance Link) from the cancelled ACC-PAY-2026-00185 to
   ACC-PAY-2026-00185-1, and sets its QuickBooks fields;
3. resolves Sync Issue QBI-01748.

Exactly one journal of the payment remains (1010). Dry run by default:

	bench --site site1.local execute quickbooks_connector.repairs.issue_28_cash_payment_journals.run
	bench --site site1.local execute quickbooks_connector.repairs.issue_28_cash_payment_journals.run --kwargs "{'dry_run': 0}"
"""

import frappe
from frappe.utils import cint, flt, now_datetime

PAYMENT = "ACC-PAY-2026-00185-1"
OLD_PAYMENT = "ACC-PAY-2026-00185"
KEEP_JOURNAL = "1010"
KEEP_LINK = "1015"
ISSUE = "QBI-01748"
COMPANY = "US Test Co"
CASH_ACCOUNT = "Cash - UTC"
UNDEPOSITED_FUNDS = "4"
MEMO = f"ERPNext {PAYMENT}: supplier payment"
PARAMS = {"minorversion": 75}
MAP = "QuickBooks Entity Map"


def run(dry_run=1):
	"""
	Print the repair plan; with dry_run=0 also carry it out.

	Parameters:
		dry_run (int, optional): 1 (default) changes nothing.

	Returns:
		dict: The plan and, after a real run, the balances after it.
	"""
	from quickbooks_connector.core.client import QuickBooksAPI

	dry_run = cint(dry_run)
	api = QuickBooksAPI()
	pe = frappe.get_doc("Payment Entry", PAYMENT)
	vendor_id = frappe.db.get_value("Supplier", pe.party, "quickbooks_id")
	extra = _extra_journals(api)
	linked = _linked_journal_ids(api, vendor_id)
	rows = _map_rows([j["Id"] for j in extra])
	keep_journal = _get(api, "JournalEntry", KEEP_JOURNAL)
	keep_link = _get(api, "BillPayment", KEEP_LINK)
	before = balances(api, vendor_id, pe.party)

	print(f"{'DRY RUN' if dry_run else 'RUN'}: repair of {PAYMENT} (#28)\n")
	print("Journals to delete in QuickBooks:")
	print(f"  {'Id':>5} {'Amount':>8}  {'Linked txns':<12} {'Entity Map':<44} Memo / created")
	problems = []
	for j in extra:
		amount = _amount(j)
		link = ", ".join(linked.get(j["Id"], [])) or "none"
		row = rows.get(j["Id"])
		kept = f"yes, {row.link_role} of {row.reference_name}: removed" if row else "none"
		print(f"  {j['Id']:>5} {amount:>8.2f}  {link:<12} {kept:<44} {j.get('PrivateNote', '')[:52]} / {j['MetaData']['CreateTime']}")
		if link != "none" or (row and row.reference_name != PAYMENT) or not j.get("PrivateNote", "").startswith(MEMO):
			problems.append(j["Id"])
	total = round(sum(_amount(j) for j in extra), 2)
	print(f"  {len(extra)} journals, total {total:.2f}\n")

	print("Kept (the payment's own records):")
	print(f"  JournalEntry {KEEP_JOURNAL}: {_amount(keep_journal):.2f}, memo {keep_journal.get('PrivateNote', '')[:60]!r}")
	print(f"  BillPayment {KEEP_LINK}: {[(l['LinkedTxn'][0]['TxnType'], l['LinkedTxn'][0]['TxnId'], l['Amount']) for l in keep_link.get('Line', [])]}")
	print(f"  ERPNext {PAYMENT}: paid {pe.paid_amount}, allocated {[(r.reference_name, r.allocated_amount) for r in pe.references]}, "
		f"unallocated {pe.unallocated_amount}\n")

	moves = frappe.get_all(MAP, filters={"reference_doctype": "Payment Entry", "reference_name": OLD_PAYMENT,
		"qbo_id": ["in", [KEEP_JOURNAL, KEEP_LINK]], "status": "Linked"}, fields=["name", "qbo_entity", "qbo_id", "link_role"])
	print("Entity Map rows moved to", PAYMENT)
	for m in moves:
		print(f"  {m.qbo_entity} {m.qbo_id} ({m.link_role}): {OLD_PAYMENT} -> {PAYMENT}")
	fields = _payment_fields()
	print(f"\n{PAYMENT} fields set: {fields}")
	print(f"Sync Issue {ISSUE}: resolved\n")

	expected = {"vendor": round(before["qbo_vendor"] + total, 2), "undeposited_funds": round(before["qbo_undeposited"] + total, 2)}
	print("Balances                 QuickBooks now   QuickBooks after   ERPNext")
	print(f"  {pe.party:<22} {before['qbo_vendor']:>14.2f} {expected['vendor']:>18.2f} {before['erp_vendor']:>9.2f}")
	print(f"  Undeposited Funds      {before['qbo_undeposited']:>14.2f} {expected['undeposited_funds']:>18.2f} {before['erp_cash']:>9.2f}")

	checks = _checks(extra, problems, keep_journal, keep_link, moves, expected, before)
	for check, ok in checks:
		print(f"  {'✓' if ok else '✗'} {check}")
	plan = {"delete": [j["Id"] for j in extra], "drop_rows": [r.name for r in rows.values()], "total": total, "moves": moves,
		"before": before, "expected": expected,
		"checks_ok": all(ok for _c, ok in checks)}
	if dry_run:
		print("\nDry run: nothing changed.")
		return plan
	if not plan["checks_ok"]:
		frappe.throw("Repair stopped: a check failed (see ✗ above). Nothing changed.")
	return _apply(api, pe, extra, moves, fields, plan, vendor_id)


def _checks(extra, problems, keep_journal, keep_link, moves, expected, before):
	"""
	The conditions the real run needs.

	Returns:
		list: (description, ok) pairs.
	"""
	link_ids = {(l["LinkedTxn"][0]["TxnType"], l["LinkedTxn"][0]["TxnId"]) for l in keep_link.get("Line", [])}
	return [
		("every journal to delete has the memo of the payment, no linked transaction and no Entity Map row of another document",
			not problems),
		(f"JournalEntry {KEEP_JOURNAL} is not deleted and stays the only journal of the payment",
			bool(keep_journal) and KEEP_JOURNAL not in {j["Id"] for j in extra}),
		(f"BillPayment {KEEP_LINK} applies JournalEntry {KEEP_JOURNAL}", ("JournalEntry", KEEP_JOURNAL) in link_ids),
		("both Entity Map rows to move were found", len(moves) == 2),
		("after the repair QuickBooks matches ERPNext (vendor and Undeposited Funds)",
			abs(expected["vendor"] - before["erp_vendor"]) < 0.01 and abs(expected["undeposited_funds"] - before["erp_cash"]) < 0.01),
	]


def _apply(api, pe, extra, moves, fields, plan, vendor_id):
	"""
	Carry out the plan: delete the journals, move the rows, set the fields,
	resolve the issue.

	Returns:
		dict: The plan with the balances after the repair.
	"""
	from quickbooks_connector.core import issues as qb_issues
	from quickbooks_connector.core import push_registry as qb_push_registry

	for j in extra:
		current = _get(api, "JournalEntry", j["Id"])
		if not current:
			continue
		api.make_request("journalentry", method="POST", data={"Id": j["Id"], "SyncToken": current["SyncToken"]},
			params={**PARAMS, "operation": "delete"})
		qb_push_registry.remember_deleted("JournalEntry", j["Id"], "Payment Entry", PAYMENT)  # the pull must not flag it
		print(f"  deleted JournalEntry {j['Id']}")
	for name in plan["drop_rows"]:
		frappe.delete_doc(MAP, name, force=True, ignore_permissions=True)
	for m in moves:
		frappe.db.set_value(MAP, m.name, {"reference_name": PAYMENT, "last_synced_at": now_datetime()})
	frappe.db.set_value("Payment Entry", PAYMENT, fields, update_modified=False)
	note = f"Repaired (#28): extra journals {', '.join(plan['delete'])} deleted in QuickBooks; JournalEntry {KEEP_JOURNAL} and BillPayment {KEEP_LINK} moved here from {OLD_PAYMENT}."
	pe.add_comment("Comment", note)
	if frappe.db.get_value("QuickBooks Sync Issue", ISSUE, "resolution") == "Open":
		qb_issues._close(ISSUE, "Resolved", note)
	frappe.db.commit()
	after = balances(api, vendor_id, pe.party)
	print(f"\nAfter: QuickBooks vendor {after['qbo_vendor']:.2f} (ERPNext {after['erp_vendor']:.2f}), "
		f"Undeposited Funds {after['qbo_undeposited']:.2f} (ERPNext {after['erp_cash']:.2f})")
	return {**plan, "after": after}


def _payment_fields():
	"""The QuickBooks fields of the payment after the repair."""
	return {"quickbooks_entity": "JournalEntry", "quickbooks_journal_id": KEEP_JOURNAL, "quickbooks_sync_status": "Synced",
		"quickbooks_sync_error": "", "quickbooks_sync_timestamp": now_datetime()}


def _extra_journals(api):
	"""QuickBooks journals with the payment's memo, except the one to keep."""
	query = f"SELECT * FROM JournalEntry WHERE MetaData.CreateTime > '2026-12-16' MAXRESULTS 1000"
	rows = api.make_request("query", params={**PARAMS, "query": query}).get("QueryResponse", {}).get("JournalEntry", [])
	return sorted((r for r in rows if (r.get("PrivateNote") or "").startswith(f"ERPNext {PAYMENT}:") and r["Id"] != KEEP_JOURNAL),
		key=lambda r: int(r["Id"]))


def _linked_journal_ids(api, vendor_id):
	"""Journal id -> BillPayments of the vendor that apply it."""
	query = "SELECT * FROM BillPayment WHERE MetaData.LastUpdatedTime > '2026-12-01' MAXRESULTS 1000"
	linked = {}
	for bp in api.make_request("query", params={**PARAMS, "query": query}).get("QueryResponse", {}).get("BillPayment", []):
		for line in bp.get("Line", []):
			for txn in line.get("LinkedTxn", []):
				if txn.get("TxnType") == "JournalEntry":
					linked.setdefault(str(txn["TxnId"]), []).append(f"BP {bp['Id']}")
	return linked


def _map_rows(ids):
	"""Journal id -> Entity Map row, for the given journals."""
	rows = frappe.get_all(MAP, filters={"qbo_entity": "JournalEntry", "qbo_id": ["in", ids or ["-"]]},
		fields=["name", "qbo_id", "reference_name", "link_role"])
	return {r.qbo_id: r for r in rows}


def _amount(journal):
	"""Total of the debit lines."""
	return round(sum(flt(l.get("Amount")) for l in journal.get("Line", [])
		if (l.get("JournalEntryLineDetail") or {}).get("PostingType") == "Debit"), 2)


def _get(api, entity, qbo_id):
	return api.make_request(f"{entity.lower()}/{qbo_id}", params=PARAMS, missing_ok=True).get(entity) or {}


def balances(api, vendor_id, supplier):
	"""
	The vendor and Undeposited Funds balances in both systems.

	Returns:
		dict: qbo_vendor, qbo_undeposited, erp_vendor, erp_cash.
	"""
	vendor = _get(api, "Vendor", vendor_id)
	account = _get(api, "Account", UNDEPOSITED_FUNDS)
	erp_vendor = frappe.db.sql("""select sum(amount_in_account_currency) from `tabPayment Ledger Entry`
		where company = %s and party_type = 'Supplier' and party = %s and delinked = 0""", (COMPANY, supplier))
	erp_cash = frappe.db.sql("""select sum(debit_in_account_currency) - sum(credit_in_account_currency)
		from `tabGL Entry` where account = %s and company = %s and is_cancelled = 0""", (CASH_ACCOUNT, COMPANY))
	return {"qbo_vendor": flt(vendor.get("Balance"), 2), "qbo_undeposited": flt(account.get("CurrentBalance"), 2),
		"erp_vendor": flt(erp_vendor[0][0], 2), "erp_cash": flt(erp_cash[0][0], 2)}
