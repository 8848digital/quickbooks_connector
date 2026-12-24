# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Repair for #85: Account Links for same-name accounts, and Depreciation
linked to a fixed asset account.

For each (ERPNext account, QuickBooks account id) pair the repair:

1. adds the "Account Links" row in Quickbooks Setting, or changes the
   QuickBooks account of the row that is there;
2. when the Entity Map links the ERPNext account to another QuickBooks
   account (the old match), moves that Entity Map row to the new id;
3. lists every document posted on the ERPNext account, with its QuickBooks
   record and the QuickBooks accounts on that record's lines. A document
   sent from ERPNext whose QuickBooks lines do not use the new account is
   marked "check": it was pushed with the old link.

It changes no document. It checks that each QuickBooks account exists, is
active, has the ERPNext account's currency and the same kind (Asset,
Liability, Equity, Income, Expense).

Dry run by default (lists the plan, changes nothing):

	bench --site site1.local execute quickbooks_connector.repairs.issue_85_account_links.run
	bench --site site1.local execute quickbooks_connector.repairs.issue_85_account_links.run --kwargs "{'dry_run': 0}"
"""

import frappe
from frappe.utils import cint

from quickbooks_connector.core.constants import MINOR_VERSION

LINK_DOCTYPE = "QuickBooks Account Link"
MAP_DOCTYPE = "QuickBooks Entity Map"

# The list approved for site1.local (US Test Co), from the Trial Balance Check of 23 Dec 2026
LINKS = (
	("Equipment Rental - UTC", "29"),
	("Decks and Patios - UTC", "64"),
	("Plants and Soil - UTC", "66"),
	("Sprinklers and Drip Systems - UTC", "67"),
	("Maintenance and Repair - UTC", "72"),
	("Exchange Gain/Loss - UTC", "94"),
	("Creditors EUR - UTC", "95"),
	("AZ State tax - UTC", "89"),
	("AZ - Tucson City - UTC", "89"),
	("Depreciation - UTC", "40"),
)


def plan(api, settings, links=LINKS):
	"""
	What the repair would do for each link.

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		settings (Document, required): Quickbooks Setting.
		links (iterable, optional): (ERPNext account, QuickBooks account id) pairs.

	Returns:
		list: dicts with account, qbo_id, qbo_name, action ("add", "change",
			"keep" or "skip"), reason, link_row, old_id, map_row, map_old_id.
	"""
	from quickbooks_connector.masters import accounts as qb_accounts

	out = []
	for account, qbo_id in links:
		qbo_id = str(qbo_id)
		acc = frappe.db.get_value("Account", account, ["name", "company", "is_group", "root_type",
			"account_currency"], as_dict=True)
		qbo = api.make_request(f"account/{qbo_id}", params={"minorversion": MINOR_VERSION},
			missing_ok=True).get("Account") or {}
		row = frappe.db.get_value(LINK_DOCTYPE, {"parenttype": "Quickbooks Setting", "parent": settings.name,
			"erpnext_account": account}, ["name", "qbo_account_id"], as_dict=True)
		mapped = frappe.db.get_value(MAP_DOCTYPE, {"reference_doctype": "Account", "reference_name": account,
			"qbo_entity": "Account", "status": "Linked"}, ["name", "qbo_id"], as_dict=True)
		item = {"account": account, "qbo_id": qbo_id, "qbo_name": qbo.get("FullyQualifiedName"),
			"qbo_type": qbo.get("AccountType"), "action": "add", "reason": "",
			"link_row": row.name if row else None, "old_id": str(row.qbo_account_id) if row else None,
			"map_row": None, "map_old_id": None}
		if row:
			item["action"] = "keep" if item["old_id"] == qbo_id else "change"
		if mapped and str(mapped.qbo_id) != qbo_id:
			item.update(map_row=mapped.name, map_old_id=str(mapped.qbo_id))
		reason = _skip_reason(acc, qbo, qb_accounts)
		if reason:
			item.update(action="skip", reason=reason)
		elif item["action"] == "keep" and item["map_row"]:
			item["action"] = "change"
		out.append(item)
	return out


def _skip_reason(acc, qbo, qb_accounts):
	"""
	Why a link can't be made, or "".

	Parameters:
		acc (frappe._dict, required): The ERPNext account (None when missing).
		qbo (dict, required): The QuickBooks Account ({} when missing).
		qb_accounts (module, required): quickbooks_connector.masters.accounts.

	Returns:
		str: The reason, or "".
	"""
	if not acc:
		return "ERPNext account not found"
	if acc.is_group:
		return "ERPNext account is a group"
	if not qbo:
		return "QuickBooks account not found"
	if not qbo.get("Active", True):
		return "QuickBooks account is inactive"
	home = frappe.get_cached_value("Company", acc.company, "default_currency")
	if ((qbo.get("CurrencyRef") or {}).get("value") or home) != (acc.account_currency or home):
		return "currencies differ"
	if not qb_accounts.compatible(qbo, acc.root_type):
		return "kinds differ ({0} / {1})".format(acc.root_type, qbo.get("Classification"))
	return ""


def documents(api, account, qbo_id):
	"""
	Documents posted on the ERPNext account, with the QuickBooks accounts on
	their QuickBooks record.

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		account (str, required): The ERPNext account.
		qbo_id (str, required): The QuickBooks account of the new link.

	Returns:
		list: dicts with voucher_type, voucher_no, amount, origin, qbo (entity
			id), qbo_accounts (ids on the lines) and status ("ok", "check",
			"pulled" or "not in QuickBooks").
	"""
	rows = frappe.db.sql("""select voucher_type, voucher_no, sum(debit - credit) as amount
		from `tabGL Entry` where account = %s and is_cancelled = 0
		group by voucher_type, voucher_no order by min(posting_date), voucher_no""", account, as_dict=True)
	out = []
	for row in rows:
		mapped = frappe.get_all(MAP_DOCTYPE, filters={"reference_doctype": row.voucher_type,
			"reference_name": row.voucher_no, "status": "Linked"}, fields=["qbo_entity", "qbo_id", "origin"])
		mapped = [m for m in mapped if "-" not in str(m.qbo_id)]  # not a CreditApplication link
		item = {"voucher_type": row.voucher_type, "voucher_no": row.voucher_no, "amount": row.amount,
			"origin": None, "qbo": None, "qbo_accounts": [], "status": "not in QuickBooks"}
		if mapped:
			m = mapped[0]
			record = api.make_request(f"{m.qbo_entity.lower()}/{m.qbo_id}", params={"minorversion": MINOR_VERSION},
				missing_ok=True).get(m.qbo_entity) or {}
			ids = sorted(set(_account_ids(record.get("Line") or [])))
			item.update(origin=m.origin, qbo=f"{m.qbo_entity} {m.qbo_id}", qbo_accounts=ids)
			if m.origin == "QuickBooks":
				item["status"] = "pulled"
			else:
				item["status"] = "ok" if qbo_id in ids else "check"
		out.append(item)
	return out


def _account_ids(value):
	"""
	Every AccountRef value in QuickBooks lines (any detail type).

	Parameters:
		value (list | dict, required): The lines, or a part of one.

	Returns:
		list: QuickBooks account ids.
	"""
	out = []
	if isinstance(value, list):
		for part in value:
			out += _account_ids(part)
	elif isinstance(value, dict):
		for key, part in value.items():
			if key == "AccountRef" and isinstance(part, dict) and part.get("value"):
				out.append(str(part["value"]))
			elif isinstance(part, (list, dict)):
				out += _account_ids(part)
	return out


def run(dry_run=1):
	"""
	Print the repair plan and the documents on each account; with
	dry_run=0 also change the Account Links and Entity Map rows.

	Parameters:
		dry_run (int, optional): 1 (default) changes nothing.

	Returns:
		dict: The plan, the documents and, after a real run, what changed.
	"""
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings

	dry_run = cint(dry_run)
	api = QuickBooksAPI()
	settings = get_settings()
	steps = plan(api, settings)
	docs = {}
	for step in steps:
		print(f"{step['account']} -> {step['qbo_id']} {step['qbo_name']} ({step['qbo_type']}): {step['action']}"
			+ (f" (row now {step['old_id']})" if step["action"] == "change" and step["old_id"] else "")
			+ (f" (Entity Map {step['map_row']}: {step['map_old_id']} -> {step['qbo_id']})" if step["map_row"] else "")
			+ (f" ({step['reason']})" if step["reason"] else ""))
		docs[step["account"]] = documents(api, step["account"], step["qbo_id"])
		for d in docs[step["account"]]:
			print(f"    {d['voucher_type']} {d['voucher_no']} {d['amount']:.2f} {d['qbo'] or ''} "
				f"lines on {','.join(d['qbo_accounts']) or '-'}: {d['status']}")
	print(f"{len(steps)} link(s): {sum(s['action'] == 'add' for s in steps)} to add, "
		f"{sum(s['action'] == 'change' for s in steps)} to change, {sum(s['action'] == 'skip' for s in steps)} skipped.")
	checks = [d for rows in docs.values() for d in rows if d["status"] == "check"]
	print(f"{len(checks)} document(s) sent from ERPNext with another QuickBooks account on the lines.")
	if dry_run:
		print("Dry run: nothing changed.")
		return {"dry_run": 1, "plan": steps, "documents": docs}
	done = [apply(settings, step) for step in steps if step["action"] in ("add", "change")]
	frappe.db.commit()
	frappe.clear_document_cache("Quickbooks Setting", settings.name)
	for line in done:
		print(line)
	return {"dry_run": 0, "plan": steps, "documents": docs, "done": done}


def apply(settings, step):
	"""
	Add or change the Account Link row and move the Entity Map row of one
	step. Rows are written directly: Quickbooks Setting itself is not saved.

	Parameters:
		settings (Document, required): Quickbooks Setting.
		step (dict, required): A plan() row with action "add" or "change".

	Returns:
		str: What changed.
	"""
	values = {"qbo_account_id": step["qbo_id"], "qbo_account_name": step["qbo_name"],
		"qbo_account_type": step["qbo_type"]}
	if step["link_row"]:
		frappe.db.set_value(LINK_DOCTYPE, step["link_row"], values, update_modified=False)
	else:
		idx = frappe.db.count(LINK_DOCTYPE, {"parent": settings.name, "parentfield": "account_links"}) + 1
		frappe.get_doc({"doctype": LINK_DOCTYPE, "parenttype": "Quickbooks Setting", "parent": settings.name,
			"parentfield": "account_links", "idx": idx, "erpnext_account": step["account"], **values}).db_insert()
	if step["map_row"]:
		frappe.db.set_value(MAP_DOCTYPE, step["map_row"], "qbo_id", step["qbo_id"], update_modified=False)
	return f"{step['account']}: Account Link -> {step['qbo_id']}" + (
		f"; Entity Map {step['map_row']} {step['map_old_id']} -> {step['qbo_id']}" if step["map_row"] else "")
