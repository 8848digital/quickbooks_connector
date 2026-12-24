# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Reset between demo rehearsals: remove one run's records (#69).

The demo practice guide (docs/DEMO_PRACTICE_GUIDE.md) adds a run code to
every name it creates: "Sunrise Landscaping P1", item HOSE-P1, the memo
"December rent P1". This script finds the records of one run code and
takes them out of both systems:

1. Submitted documents, in an order ERPNext accepts (payments and journals
   before the invoices they settle, returns before their invoices):
   - made in ERPNext: cancelled in ERPNext; the connector's cancel hooks
     void or delete the QuickBooks record, as for any cancel;
   - made in QuickBooks (pulled): deleted in QuickBooks first, then
     cancelled in ERPNext only, as the pull does for a record deleted there.
2. The run's customers, suppliers and items: Disabled (the save makes them
   inactive in QuickBooks). The run's accounts made by the pull: disabled
   in ERPNext and made inactive in QuickBooks.
3. Open Sync Issues of those documents and parties: Resolved, with a note.

It finds a run's records by the run code as a whole word: in the customer,
supplier and account names, in item codes (HOSE-P1), and in the remarks and
reference numbers of documents that have no party (transfers, journals).

Dry run by default: it lists the plan and proves the cancel order by
cancelling everything in ERPNext with the QuickBooks hooks off, then
rolls back. Nothing is sent to QuickBooks and nothing is saved.

	bench --site site1.local execute quickbooks_connector.repairs.demo_reset.run --kwargs "{'run_code': 'P1'}"
	bench --site site1.local execute quickbooks_connector.repairs.demo_reset.run --kwargs "{'run_code': 'P1', 'dry_run': 0}"

Then run the balance check: bench --site site1.local execute quickbooks_connector.reports.reconcile.run
"""

import re

import frappe
from frappe.utils import cint, flt

PARTY_DOCTYPES = (("Customer", "customer_name"), ("Supplier", "supplier_name"))
ENTITY_MAP = "QuickBooks Entity Map"
SYNC_ISSUE = "QuickBooks Sync Issue"
EXCHANGE = "Exchange Gain Or Loss"
VOIDED_ENTITIES = ("Invoice", "SalesReceipt")  # voided (QuickBooks keeps a $0 copy); others are deleted


class SimulationCommit(Exception):
	"""Raised when code tries to commit during the dry-run simulation."""


def run(run_code, dry_run=1):
	"""
	Plan, and with dry_run=0 carry out, the reset of one demo run.

	Parameters:
		run_code (str, required): The run code of the guide, for example P1.
		dry_run (int, optional): 1 (default) lists the plan and simulates the
			cancels, then rolls back; 0 changes ERPNext and QuickBooks.

	Returns:
		dict: Counts: documents, blocked, masters, issues, and with dry_run=0
			the failed steps. The plan and results are printed.
	"""
	from quickbooks_connector.core.settings import get_settings

	code = _check_code(run_code)
	settings = get_settings()
	found = collect(code, settings.company)
	order, blocked = simulate(found["documents"])
	plan = {"run_code": code, "company": settings.company, "parties": found["parties"], "items": found["items"],
		"accounts": found["accounts"], "documents": order, "blocked": blocked, "issues": found["issues"]}
	_print_plan(plan, cint(dry_run))
	summary = {"run_code": code, "documents": len(order), "blocked": len(blocked), "masters": len(found["parties"])
		+ len(found["items"]) + len(found["accounts"]), "issues": len(found["issues"]), "dry_run": cint(dry_run)}
	if cint(dry_run) or blocked:
		if blocked and not cint(dry_run):
			print("\nStopped: fix the blocked documents first. Nothing was changed.")
		return summary
	results = execute(plan, settings)
	summary["failed"] = sum(1 for _, result in results if str(result).startswith("FAILED"))
	return summary


# ------------------------------------------------------------------ find


def collect(code, company):
	"""
	Every record of one run in the company.

	Parameters:
		code (str, required): The run code.
		company (str, required): The QuickBooks company in ERPNext.

	Returns:
		dict: parties (list of (doctype, name)), items, accounts, documents
			(list of dicts), issues (Sync Issue names).
	"""
	word = _word(code)
	parties = []
	for doctype, title in PARTY_DOCTYPES:
		for row in frappe.get_all(doctype, fields=["name", title]):
			if word.search(row.name) or word.search(row.get(title) or ""):
				parties.append((doctype, row.name))
	items = [r.name for r in frappe.get_all("Item", fields=["name"]) if word.search(r.name)]
	accounts = [r.name for r in frappe.get_all("Account", filters={"company": company, "is_group": 0},
		fields=["name", "account_name"]) if word.search(r.account_name)]
	names = {name for _, name in parties}
	documents = _documents(company, names, accounts, word)
	refs = {d["name"] for d in documents} | names | set(items)
	issues = frappe.get_all(SYNC_ISSUE, filters={"resolution": "Open", "reference_name": ["in", list(refs) or [""]]},
		pluck="name")
	return {"parties": parties, "items": items, "accounts": accounts, "documents": documents, "issues": issues}


def _documents(company, parties, accounts, word):
	"""
	Submitted documents of the run, with their origin and QuickBooks record.

	Parameters:
		company (str, required): Company.
		parties (set, required): Customer and Supplier names of the run.
		accounts (list, required): Account names of the run.
		word (Pattern, required): The run code as a whole word.

	Returns:
		list: dicts doctype, name, party, total, voucher_type, is_return, origin, entity, qbo_id.
	"""
	base = {"company": company, "docstatus": 1}
	found = []
	for doctype, party in (("Sales Invoice", "customer"), ("Purchase Invoice", "supplier")):
		for r in frappe.get_all(doctype, filters={**base, party: ["in", list(parties) or [""]]},
				fields=["name", f"{party} as party", "grand_total as total", "is_return"]):
			found.append({"doctype": doctype, **r})
	for r in frappe.get_all("Payment Entry", filters=base, fields=["name", "party", "paid_amount as total",
			"reference_no", "remarks", "paid_from", "paid_to"]):
		if r.party in parties or (not r.party and (r.paid_from in accounts or r.paid_to in accounts
				or word.search(r.reference_no or "") or word.search(r.remarks or ""))):
			found.append({"doctype": "Payment Entry", "name": r.name, "party": r.party, "total": r.total})
	for r in frappe.get_all("Journal Entry", filters=base, fields=["name", "voucher_type", "user_remark", "cheque_no",
			"total_debit as total"]):
		rows = frappe.get_all("Journal Entry Account", filters={"parent": r.name}, fields=["party", "account"])
		if (any(x.party in parties or x.account in accounts for x in rows)
				or word.search(r.user_remark or "") or word.search(r.cheque_no or "")):
			party = next((x.party for x in rows if x.party), None)
			found.append({"doctype": "Journal Entry", "name": r.name, "party": party, "total": r.total,
				"voucher_type": r.voucher_type})
	for d in found:
		d.update(_quickbooks_record(d["doctype"], d["name"]))
	return found


def _quickbooks_record(doctype, name):
	"""
	The document's own QuickBooks record (Entity Map row of role Main).

	Parameters:
		doctype (str, required): ERPNext DocType.
		name (str, required): Document name.

	Returns:
		dict: origin ("ERPNext", "QuickBooks" or None), entity, qbo_id, and
			main (False when the document has only $0 link records).
	"""
	rows = frappe.get_all(ENTITY_MAP, filters={"reference_doctype": doctype, "reference_name": name,
		"status": "Linked"}, fields=["origin", "qbo_entity", "qbo_id", "link_role"], order_by="modified desc")
	main = next((r for r in rows if (r.link_role or "Main") == "Main"), None)
	if not main and rows:  # only $0 links, for example a credit note allocation
		return {"origin": rows[0].origin, "entity": f"{rows[0].link_role} {rows[0].qbo_entity}",
			"qbo_id": str(rows[0].qbo_id), "main": False}
	if not main:
		return {"origin": None, "entity": None, "qbo_id": None, "main": False}
	return {"origin": main.origin, "entity": main.qbo_entity, "qbo_id": str(main.qbo_id), "main": True}


# ------------------------------------------------------------------ order


def _phase(doc):
	"""
	Sort key: QuickBooks-made journals (deposits) first, then payments, then
	other journals, returns, invoices; exchange gain / loss journals last
	(ERPNext cancels them with their payment).

	Parameters:
		doc (dict, required): A document of collect().

	Returns:
		tuple: (phase, name).
	"""
	if doc["doctype"] == "Journal Entry":
		phase = 5 if doc.get("voucher_type") == EXCHANGE else (0 if doc["origin"] == "QuickBooks" else 2)
	elif doc["doctype"] == "Payment Entry":
		phase = 1
	else:
		phase = 3 if cint(doc.get("is_return")) else 4
	return (phase, doc["name"])


def simulate(documents):
	"""
	Cancel every document in ERPNext with the QuickBooks hooks off, in
	_phase order, repeating the ones ERPNext refuses until no more go
	through; then roll everything back. Commits and background jobs are
	blocked during the simulation.

	Parameters:
		documents (list, required): Documents of collect().

	Returns:
		tuple: (documents in a cancel order ERPNext accepts, with "auto" True
			for those ERPNext cancels by itself; blocked documents with the error).
	"""
	pending = sorted(documents, key=_phase)
	order, blocked = [], []
	own_commit = vars(frappe.db).get("commit")  # normally None: commit is a method of the class
	real_enqueue = frappe.enqueue
	frappe.db.commit = _no_commit
	frappe.enqueue = lambda *a, **k: None
	frappe.flags.in_quickbooks_pull = True
	try:
		while pending:
			errors, progress = {}, False
			for doc in list(pending):
				if frappe.db.get_value(doc["doctype"], doc["name"], "docstatus") == 2:
					order.append({**doc, "auto": True})
					pending.remove(doc)
					progress = True
					continue
				frappe.db.savepoint("demo_reset")
				try:
					frappe.get_doc(doc["doctype"], doc["name"]).cancel()
				except SimulationCommit:
					raise
				except Exception as e:
					frappe.db.rollback(save_point="demo_reset")
					frappe.clear_messages()
					errors[doc["name"]] = str(e)[:300]
					continue
				order.append({**doc, "auto": False})
				pending.remove(doc)
				progress = True
			if not progress:
				blocked = [{**d, "error": errors.get(d["name"])} for d in pending]
				break
	finally:
		frappe.db.rollback()
		frappe.flags.in_quickbooks_pull = False
		if own_commit is None:
			del frappe.db.commit
		else:
			frappe.db.commit = own_commit
		frappe.enqueue = real_enqueue
		frappe.clear_messages()
	return order, blocked


def _no_commit(*args, **kwargs):
	"""
	frappe.db.commit during the simulation: refuse, so nothing is saved.

	Raises:
		SimulationCommit: always.
	"""
	raise SimulationCommit("a commit was attempted during the dry-run simulation")


# ------------------------------------------------------------------ change


def execute(plan, settings):
	"""
	Carry out the plan: documents, then masters and accounts, then issues.
	Each step is committed on its own; a failure is reported and the rest
	goes on.

	Parameters:
		plan (dict, required): The plan of run().
		settings (Document, required): Quickbooks Setting.

	Returns:
		list: (step, result) pairs.
	"""
	from quickbooks_connector.core.client import QuickBooksAPI

	api = QuickBooksAPI()
	results = []
	for doc in plan["documents"]:
		results.append((f"{doc['doctype']} {doc['name']}", _step(lambda d=doc: _cancel(api, d))))
	for doctype, name in plan["parties"]:
		results.append((f"{doctype} {name}", _step(lambda dt=doctype, n=name: _disable(dt, n))))
	for name in plan["items"]:
		results.append((f"Item {name}", _step(lambda n=name: _disable("Item", n))))
	for name in plan["accounts"]:
		results.append((f"Account {name}", _step(lambda n=name: _disable_account(api, n))))
	note = f"Closed by the demo reset of run {plan['run_code']}: the record was removed."
	for name in plan["issues"]:
		results.append((f"Sync Issue {name}", _step(lambda n=name: _resolve(n, note))))
	print("\nResult")
	for step, result in results:
		print(f"  {step}: {result}")
	print("\nNext: bench --site <site> execute quickbooks_connector.reports.reconcile.run")
	return results


def _step(fn):
	"""
	Run one step and commit it; on failure roll it back and return the error.

	Parameters:
		fn (callable, required): The step.

	Returns:
		str: What happened.
	"""
	try:
		result = fn()
		frappe.db.commit()
		return result
	except Exception as e:
		frappe.db.rollback()
		frappe.clear_messages()
		return f"FAILED: {str(e)[:300]}"


def _cancel(api, doc):
	"""
	Cancel one document: through the connector when it was made in ERPNext;
	delete its QuickBooks record first, then cancel in ERPNext only, when it
	was made in QuickBooks.

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		doc (dict, required): A document of the plan.

	Returns:
		str: What happened.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	current = frappe.get_doc(doc["doctype"], doc["name"])
	if current.docstatus == 2:
		return "already cancelled (by ERPNext with its payment)"
	if doc["origin"] != "QuickBooks" or not doc.get("main"):
		current.cancel()
		status = frappe.db.get_value(doc["doctype"], doc["name"], "quickbooks_sync_status")
		return f"cancelled; QuickBooks Sync Status {status or '-'}"
	gone = _delete_in_quickbooks(api, doc["entity"], doc["qbo_id"])
	current.flags.from_quickbooks = True
	current.flags.ignore_permissions = True
	current.cancel()
	qb_entity_map.set_status(doc["entity"], doc["qbo_id"], "Deleted in QuickBooks")
	current.add_comment("Comment", f"Demo reset: QuickBooks {doc['entity']} {doc['qbo_id']} {gone}; "
		"cancelled in ERPNext only.")
	return f"QuickBooks {doc['entity']} {doc['qbo_id']} {gone}; cancelled in ERPNext"


def _delete_in_quickbooks(api, entity, qbo_id):
	"""
	Delete a QuickBooks record (an invoice is voided: QuickBooks keeps a $0 copy).

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		entity (str, required): QuickBooks entity.
		qbo_id (str, required): Its id.

	Returns:
		str: "deleted", "voided" or "was already gone".
	"""
	from quickbooks_connector.core.constants import MINOR_VERSION
	from quickbooks_connector.pull.fetch import fetch_one

	current = fetch_one(api, entity, qbo_id)
	if not current:
		return "was already gone"
	operation = "void" if entity in VOIDED_ENTITIES else "delete"
	api.make_request(entity.lower(), method="POST", data={"Id": str(qbo_id), "SyncToken": current["SyncToken"]},
		params={"minorversion": MINOR_VERSION, "operation": operation})
	return "voided" if operation == "void" else "deleted"


def _disable(doctype, name):
	"""
	Tick Disabled and save; the connector's save hook makes a linked
	customer, supplier or item inactive in QuickBooks.

	Parameters:
		doctype (str, required): Customer, Supplier or Item.
		name (str, required): Its name.

	Returns:
		str: What happened.
	"""
	doc = frappe.get_doc(doctype, name)
	if cint(doc.disabled):
		return "already disabled"
	doc.disabled = 1
	doc.save()
	return "disabled"


def _disable_account(api, name):
	"""
	Disable an account of the run in ERPNext and make its QuickBooks account
	inactive (QuickBooks refuses it while the account has a balance).

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		name (str, required): ERPNext Account name.

	Returns:
		str: What happened.
	"""
	from quickbooks_connector.core.constants import MINOR_VERSION
	from quickbooks_connector.pull.fetch import fetch_one

	frappe.db.set_value("Account", name, "disabled", 1)
	qbo_id = frappe.db.get_value("Account", name, "quickbooks_id")
	if not qbo_id:
		return "disabled (not in QuickBooks)"
	current = fetch_one(api, "Account", qbo_id)
	if not current or not current.get("Active", True):
		return "disabled; QuickBooks account already inactive"
	if flt(current.get("CurrentBalance")):
		return f"disabled; QuickBooks account {qbo_id} kept active: balance {current.get('CurrentBalance')}"
	current["Active"] = False
	api.make_request("account", method="POST", data=current, params={"minorversion": MINOR_VERSION})
	return f"disabled; QuickBooks account {qbo_id} made inactive"


def _resolve(name, note):
	"""
	Close an open Sync Issue of the run as Resolved.

	Parameters:
		name (str, required): Sync Issue name.
		note (str, required): Comment to add.

	Returns:
		str: What happened.
	"""
	from quickbooks_connector.core import issues as qb_issues

	if frappe.db.get_value(SYNC_ISSUE, name, "resolution") != "Open":
		return "already closed"
	qb_issues._close(name, "Resolved", note)
	return "resolved"


# ------------------------------------------------------------------ helpers


def _check_code(run_code):
	"""
	Validate the run code: 2 to 12 letters, digits or dashes.

	Parameters:
		run_code (str, required): The run code.

	Returns:
		str: The run code in capitals.
	"""
	code = (run_code or "").strip().upper()
	if not re.fullmatch(r"[A-Z0-9-]{2,12}", code):
		frappe.throw("run_code must be 2 to 12 letters, digits or dashes, for example P1")
	return code


def _word(code):
	"""
	Regular expression that finds the run code as a whole word.

	Parameters:
		code (str, required): The run code.

	Returns:
		Pattern
	"""
	return re.compile(rf"(?<![A-Za-z0-9]){re.escape(code)}(?![A-Za-z0-9])")


def _print_plan(plan, dry_run):
	"""
	Print the plan.

	Parameters:
		plan (dict, required): The plan of run().
		dry_run (int, required): 1 for a dry run.

	Returns:
		None
	"""
	print(f"Demo reset of run {plan['run_code']} · company {plan['company']} · "
		f"{'DRY RUN: nothing is changed' if dry_run else 'REAL RUN'}")
	print(f"\nDocuments, in cancel order ({len(plan['documents'])}; order proven by a rolled-back cancel in ERPNext)")
	for i, d in enumerate(plan["documents"], 1):
		qbo = f"{d['entity']} {d['qbo_id']}" if d.get("entity") else "no QuickBooks record"
		if d.get("auto"):
			how = "cancelled by ERPNext with its payment"
		elif d["origin"] == "QuickBooks" and d.get("main"):
			verb = "void" if d["entity"] in VOIDED_ENTITIES else "delete"
			how = f"{verb} {qbo} in QuickBooks, then cancel in ERPNext only"
		elif d.get("entity"):
			how = f"cancel in ERPNext; the connector removes {qbo}"
		else:
			how = "cancel in ERPNext (no QuickBooks record)"
		print(f"  {i:>2}. {d['doctype']} {d['name']} · {d.get('party') or '-'} · {flt(d.get('total')):.2f} · {how}")
	if plan["blocked"]:
		print("\nBlocked: ERPNext refuses to cancel these")
		for d in plan["blocked"]:
			print(f"  {d['doctype']} {d['name']}: {d.get('error')}")
	print("\nDisable (the save makes linked ones inactive in QuickBooks)")
	for doctype, name in plan["parties"]:
		print(f"  {doctype} {name}")
	for name in plan["items"]:
		print(f"  Item {name}")
	for name in plan["accounts"]:
		print(f"  Account {name} (and its QuickBooks account, when its balance is 0)")
	print(f"\nOpen Sync Issues to resolve ({len(plan['issues'])}): {', '.join(plan['issues']) or '-'}")
