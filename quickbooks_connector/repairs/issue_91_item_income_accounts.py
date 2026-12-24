# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Repair for #91: item income accounts that differ between ERPNext and
QuickBooks.

For each ERPNext item linked to QuickBooks (charge items left out), the side
that made the item wins (qb_item_accounts):

- made in ERPNext: the QuickBooks item's IncomeAccountRef becomes the
  QuickBooks account of the ERPNext income account (Item Default, Item Group
  default, Brand default, company default);
- made in QuickBooks: the ERPNext Item Default income account (for the
  company) becomes the ERPNext account of IncomeAccountRef. When QuickBooks
  has an income account that ERPNext doesn't have yet, it is created as the
  pull creates accounts (same name, parent group for its type).

Afterwards the item snapshots are updated, so the next sync does not see a
change. Documents already posted keep their accounts.

It skips, with the reason, an item not found in QuickBooks, an item made in
ERPNext whose income account has no QuickBooks account, an item without an
income account in QuickBooks, and an item without an Entity Map origin.

The dry run only reads: no account is created and no link is saved.

Dry run by default (lists the plan, changes nothing):

	bench --site site1.local execute quickbooks_connector.repairs.issue_91_item_income_accounts.run
	bench --site site1.local execute quickbooks_connector.repairs.issue_91_item_income_accounts.run --kwargs "{'dry_run': 0}"
"""

from types import SimpleNamespace

import frappe
from frappe.utils import cint

from quickbooks_connector.masters import item_accounts as qb_item_accounts

TO_QBO = "set QuickBooks"
TO_ERP = "set ERPNext"


def items():
	"""
	ERPNext items linked to QuickBooks.

	Returns:
		list: frappe._dict rows (name, quickbooks_id), by name.
	"""
	return frappe.get_all("Item", filters={"quickbooks_id": ["is", "set"]}, fields=["name", "quickbooks_id"],
		order_by="name asc")


def plan(api, settings):
	"""
	What the repair would do for each linked item.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		settings (Document, required): Quickbooks Setting.

	Returns:
		list: dicts with item, qbo_id, origin, qbo_now (id, name), erp_now,
			action (TO_QBO, TO_ERP, "ok" or "skip"), target, target_name,
			create (TO_ERP: the account must be created) and reason.
	"""
	from quickbooks_connector.masters import accounts as qb_accounts

	ctx = SimpleNamespace(company=settings.company, api=api)
	out = []
	for row in items():
		item = {"item": row.name, "qbo_id": str(row.quickbooks_id), "origin": None, "qbo_now": None, "erp_now": None,
			"action": "skip", "target": None, "target_name": None, "create": False, "reason": ""}
		out.append(item)
		if qb_item_accounts.is_charge_item(row.name):
			item["reason"] = "charge item"
			continue
		item["origin"] = qb_item_accounts.origin(row.name)
		record = qb_item_accounts.qbo_item(api, row.quickbooks_id)
		if not record:
			item["reason"] = "not found in QuickBooks"
			continue
		ref = record.get("IncomeAccountRef") or {}
		item["qbo_now"] = (str(ref.get("value") or ""), ref.get("name"))
		item["erp_now"] = qb_item_accounts.erpnext_income_account(row.name, settings.company)
		if item["origin"] == "ERPNext":
			target = qb_item_accounts.qbo_income_id(api, settings, row.name, read_only=True)
			if not target:
				item["reason"] = f"ERPNext income account {item['erp_now']} has no QuickBooks account"
				continue
			if not ref.get("value"):
				item["reason"] = "no income account in QuickBooks (purchase-only item)"
				continue
			item.update(target=target, target_name=qb_accounts.qbo_account(ctx, target).get("FullyQualifiedName"),
				action="ok" if target == item["qbo_now"][0] else TO_QBO)
		elif item["origin"] == "QuickBooks":
			if not ref.get("value"):
				item["reason"] = "no income account in QuickBooks"
				continue
			account = qb_item_accounts.erpnext_account_for(ctx, ref["value"], create=False)
			if not account:
				qbo = qb_accounts.qbo_account(ctx, ref["value"])
				item.update(action=TO_ERP, create=True, target_name=qb_accounts.new_account_name(settings.company,
					(qbo.get("Name") or "").strip(), qbo))
			else:
				item.update(target=account, target_name=account, action="ok" if account == item["erp_now"] else TO_ERP)
		else:
			item["reason"] = "no Entity Map origin"
	return out


def run(dry_run=1):
	"""
	Print the repair plan; with dry_run=0 also carry it out.

	Parameters:
		dry_run (int, optional): 1 (default) changes nothing.

	Returns:
		dict: The plan and, after a real run, the result for each item.
	"""
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings

	dry_run = cint(dry_run)
	api = QuickBooksAPI()
	settings = get_settings()
	steps = plan(api, settings)
	for step in steps:
		now = step["qbo_now"] and f"QuickBooks {step['qbo_now'][1]} [{step['qbo_now'][0]}], ERPNext {step['erp_now']}"
		if step["action"] == TO_QBO:
			change = f"QuickBooks -> {step['target_name']} [{step['target']}]"
		elif step["action"] == TO_ERP:
			change = f"ERPNext -> {step['target_name']}" + (" (account created)" if step["create"] else "")
		else:
			change = step["reason"]
		print(f"{step['item']} ({step['origin'] or '-'}): {now or '-'}: {step['action']}" + (f": {change}" if change else ""))
	count = lambda action: sum(s["action"] == action for s in steps)
	accounts = sorted({s["target_name"] for s in steps if s["create"]})
	print(f"{len(steps)} linked item(s): {count(TO_QBO)} to change in QuickBooks, {count(TO_ERP)} to change in ERPNext, "
		f"{count('ok')} already the same, {count('skip')} skipped.")
	if accounts:
		print(f"ERPNext accounts to create ({len(accounts)}): {', '.join(accounts)}")
	if dry_run:
		print("Dry run: nothing changed.")
		return {"dry_run": 1, "plan": steps}
	done = []
	for step in steps:
		if step["action"] not in (TO_QBO, TO_ERP):
			continue
		try:
			done.append({"item": step["item"], **fix(api, settings, step)})
			frappe.db.commit()
		except Exception as e:
			frappe.db.rollback()
			done.append({"item": step["item"], "error": str(e)})
		print(done[-1])
	return {"dry_run": 0, "plan": steps, "done": done}


def fix(api, settings, step):
	"""
	Apply one step and store the item snapshots.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		settings (Document, required): Quickbooks Setting.
		step (dict, required): A plan() row with action TO_QBO or TO_ERP.

	Returns:
		dict: What changed.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.masters import sync_push as ms
	from quickbooks_connector.core.constants import MINOR_VERSION

	record = qb_item_accounts.qbo_item(api, step["qbo_id"])
	if step["action"] == TO_QBO:
		payload = {k: v for k, v in record.items() if k != "MetaData"}
		payload["IncomeAccountRef"] = {"value": step["target"]}
		record = api.make_request("item", method="POST", data=payload, params={"minorversion": MINOR_VERSION})["Item"]
		qb_entity_map.record("Item", step["item"], "Item", record, "Push")
		result = {"quickbooks": step["target"]}
	else:
		ctx = SimpleNamespace(company=settings.company, api=api)
		account = qb_item_accounts.erpnext_account_for(ctx, record["IncomeAccountRef"]["value"], create=True)
		qb_item_accounts.set_item_income_account(step["item"], settings.company, account)
		result = {"erpnext": account}
	ms.set_snapshots("Item", step["qbo_id"], ms.erp_values(frappe.get_doc("Item", step["item"])), record)
	return result
