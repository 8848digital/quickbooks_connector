# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Repair for #87: purchase tax lines on the items' expense account.

Before #87 a US Purchase Invoice / Purchase Order with tax was pushed with
one "Sales tax" line on the expense account of the items (for example Cost
of Goods Sold), while ERPNext books the tax on the tax row's account. This
repair finds the documents pushed from ERPNext whose QuickBooks "Sales tax"
lines are not on the QuickBooks accounts of their tax rows and, for each one
it can fix, replaces those lines in QuickBooks with one line per tax row on
the row's account (the rule of the push since #87). The class and other
fields of the old line are kept. The ERPNext documents are not changed.

It skips, with the reason, a record not found in QuickBooks, a record
without a "Sales tax" line, and a record whose tax lines no longer add up to
the ERPNext tax (edited in QuickBooks: fix it by hand).

The dry run only reads: a tax account with no QuickBooks account yet is
shown as "create"; the real run creates it (as the push does).

Dry run by default (lists the plan, changes nothing):

	bench --site site1.local execute quickbooks_connector.repairs.issue_87_purchase_tax_lines.run
	bench --site site1.local execute quickbooks_connector.repairs.issue_87_purchase_tax_lines.run --kwargs "{'dry_run': 0}"
"""

import frappe
from frappe.utils import cint, flt

from quickbooks_connector.core.constants import MINOR_VERSION

MAP_DOCTYPE = "QuickBooks Entity Map"
DOCTYPES = ("Purchase Invoice", "Purchase Order")
ENTITIES = ("Bill", "VendorCredit", "Purchase", "PurchaseOrder")
FIX = "move tax lines"
# fields of the old line's detail kept on the new lines
KEPT_DETAIL = ("ClassRef", "TaxCodeRef", "BillableStatus", "CustomerRef", "MarkupInfo")


def pushed_documents():
	"""
	Submitted Purchase Invoices / Purchase Orders pushed from ERPNext, with
	their QuickBooks record.

	Returns:
		list: frappe._dict rows (doctype, name, entity, qbo_id), oldest first.
	"""
	rows = frappe.get_all(MAP_DOCTYPE, filters={"reference_doctype": ["in", DOCTYPES], "qbo_entity": ["in", ENTITIES],
		"origin": "ERPNext", "status": "Linked"}, fields=["reference_doctype", "reference_name", "qbo_entity",
		"qbo_id", "link_role"], order_by="creation asc")
	out = []
	for row in rows:
		if row.link_role not in (None, "", "Main"):
			continue
		if frappe.db.get_value(row.reference_doctype, row.reference_name, "docstatus") != 1:
			continue
		out.append(frappe._dict(doctype=row.reference_doctype, name=row.reference_name, entity=row.qbo_entity,
			qbo_id=str(row.qbo_id)))
	return out


def expected_lines(doc):
	"""
	The tax lines the push sends since #87: (ERPNext tax account, amount)
	per tax row.

	Parameters:
		doc (Document, required): The Purchase Invoice / Purchase Order.

	Returns:
		list: (account, amount) tuples.
	"""
	from quickbooks_connector.tax import payloads as qb_tax
	from quickbooks_connector.tax import totals as qb_totals

	return [(row.account_head, qb_totals.charge_amount(row, doc)) for row in qb_tax.us_tax_rows(doc)
		if qb_totals.charge_amount(row, doc) and getattr(row, "category", None) != "Valuation"]


def resolve(api, settings, account, cache):
	"""
	The QuickBooks account of an ERPNext account, read only: Account Links,
	Entity Map, then the same name (qb_accounts rules); else None (the
	real run creates it).

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		settings (Document, required): Quickbooks Setting.
		account (str, required): The ERPNext account.
		cache (dict, required): account -> result, filled here.

	Returns:
		dict: Id and FullyQualifiedName, or None.
	"""
	from quickbooks_connector.masters import accounts as qb_accounts

	if account in cache:
		return cache[account]
	found = None
	qbo_id = next((str(r.qbo_account_id) for r in settings.get("account_links") or []
		if r.erpnext_account == account and r.qbo_account_id), None)
	qbo_id = qbo_id or frappe.db.get_value(MAP_DOCTYPE, {"reference_doctype": "Account", "reference_name": account,
		"qbo_entity": "Account", "status": "Linked"}, "qbo_id")
	if qbo_id:
		found = api.make_request(f"account/{qbo_id}", params={"minorversion": MINOR_VERSION},
			missing_ok=True).get("Account")
	if not found:
		found = qb_accounts._qbo_account_by_name(api, frappe.get_cached_doc("Account", account))
	cache[account] = found
	return found


def tax_lines(record):
	"""
	The "Sales tax" account lines of a QuickBooks record.

	Parameters:
		record (dict, required): The QuickBooks Bill / VendorCredit / Purchase / PurchaseOrder.

	Returns:
		list: The lines.
	"""
	from quickbooks_connector.tax.payloads import PURCHASE_TAX_LINE

	return [line for line in record.get("Line") or [] if line.get("DetailType") == "AccountBasedExpenseLineDetail"
		and (line.get("Description") or "").strip() == PURCHASE_TAX_LINE]


def plan(api, settings):
	"""
	What the repair would do for each pushed document with tax.

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		settings (Document, required): Quickbooks Setting.

	Returns:
		list: dicts with doctype, name, entity, qbo_id, now (QuickBooks tax lines
			as "account amount"), wanted, action (FIX, "ok" or "skip") and reason.
	"""
	cache = {}
	out = []
	for row in pushed_documents():
		doc = frappe.get_doc(row.doctype, row.name)
		wanted = expected_lines(doc)
		if not wanted:
			continue
		record = api.make_request(f"{row.entity.lower()}/{row.qbo_id}", params={"minorversion": MINOR_VERSION},
			missing_ok=True).get(row.entity) or {}
		lines = tax_lines(record)
		now = sorted((str(line["AccountBasedExpenseLineDetail"]["AccountRef"].get("value")), flt(line.get("Amount"), 2))
			for line in lines)
		targets = []
		for account, amount in wanted:
			qbo = resolve(api, settings, account, cache)
			targets.append((account, str(qbo["Id"]) if qbo else None, (qbo or {}).get("FullyQualifiedName"), amount))
		item = {"doctype": row.doctype, "name": row.name, "entity": row.entity, "qbo_id": row.qbo_id,
			"now": now, "wanted": targets, "action": FIX, "reason": ""}
		if not record:
			item.update(action="skip", reason="not found in QuickBooks")
		elif not lines:
			item.update(action="skip", reason="no Sales tax line")
		elif abs(sum(a for _, a in now) - sum(t[3] for t in targets)) > 0.01:
			item.update(action="skip", reason="QuickBooks tax lines differ from the ERPNext tax (edited there?)")
		elif all(t[1] for t in targets) and now == sorted((t[1], flt(t[3], 2)) for t in targets):
			item["action"] = "ok"
		out.append(item)
	return out


def run(dry_run=1):
	"""
	Print the repair plan; with dry_run=0 also carry it out.

	Parameters:
		dry_run (int, optional): 1 (default) changes nothing.

	Returns:
		dict: The plan and, after a real run, the result for each document.
	"""
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings

	dry_run = cint(dry_run)
	api = QuickBooksAPI()
	settings = get_settings()
	steps = plan(api, settings)
	for step in steps:
		now = ", ".join(f"{acc} {amt:.2f}" for acc, amt in step["now"]) or "-"
		wanted = ", ".join(f"{t[0]} -> {t[1] or 'create'} {t[2] or ''} {t[3]:.2f}" for t in step["wanted"])
		print(f"{step['name']}: {step['entity']} {step['qbo_id']} tax lines on {now}; wanted {wanted} -> {step['action']}"
			+ (f" ({step['reason']})" if step["reason"] else ""))
	print(f"{len(steps)} pushed document(s) with tax; {sum(s['action'] == FIX for s in steps)} to fix, "
		f"{sum(s['action'] == 'ok' for s in steps)} already right, {sum(s['action'] == 'skip' for s in steps)} skipped.")
	if dry_run:
		print("Dry run: nothing changed.")
		return {"dry_run": 1, "plan": steps}
	done = []
	for step in steps:
		if step["action"] != FIX:
			continue
		try:
			done.append({"name": step["name"], **fix(api, settings, step)})
			frappe.db.commit()
		except Exception as e:
			frappe.db.rollback()
			done.append({"name": step["name"], "error": str(e)})
		print(done[-1])
	return {"dry_run": 0, "plan": steps, "done": done}


def fix(api, settings, step):
	"""
	Replace the "Sales tax" lines of one QuickBooks record with one line per
	tax row on the row's QuickBooks account, and record the new SyncToken so
	the pull sees the update as ours.

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		settings (Document, required): Quickbooks Setting.
		step (dict, required): A plan() row with action FIX.

	Returns:
		dict: The QuickBooks record, its new SyncToken and the new lines.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.tax import totals as qb_totals
	from quickbooks_connector.core.sync_log import log_action

	entity = step["entity"]
	record = api.make_request(f"{entity.lower()}/{step['qbo_id']}", params={"minorversion": MINOR_VERSION}).get(entity)
	old = tax_lines(record)
	keep = {k: v for k, v in old[0]["AccountBasedExpenseLineDetail"].items() if k in KEPT_DETAIL}
	new = []
	for account, _qbo_id, _name, amount in step["wanted"]:
		line = qb_totals.account_line(api, settings, account, amount, old[0].get("Description") or "Sales tax")
		line["AccountBasedExpenseLineDetail"].update(keep)
		new.append(line)
	lines = record["Line"]
	at = next(i for i, line in enumerate(lines) if any(line is o for o in old))
	rest = [line for line in lines if not any(line is o for o in old)]
	record["Line"] = rest[:at] + new + rest[at:]
	saved = api.make_request(entity.lower(), method="POST", data=record, params={"minorversion": MINOR_VERSION}).get(entity)
	qb_entity_map.record(step["doctype"], step["name"], entity, saved, "Push")
	qb_totals.forget_pushed()
	meta = frappe.get_meta(step["doctype"])
	if meta.has_field("quickbooks_sync_token"):
		frappe.db.set_value(step["doctype"], step["name"], "quickbooks_sync_token", str(saved.get("SyncToken")),
			update_modified=False)
	moved = [(l["AccountBasedExpenseLineDetail"]["AccountRef"]["value"], l["Amount"]) for l in new]
	log_action(f"QuickBooks {entity} tax lines moved to the tax account (#87 repair)",
		{"document": step["name"], "qb_id": step["qbo_id"], "before": step["now"], "after": moved},
		status="Info", entity_type=entity, entity_id=step["qbo_id"])
	return {"entity": entity, "qbo_id": step["qbo_id"], "sync_token": saved.get("SyncToken"), "lines": moved}
