# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Check for #93: submitted Sales Invoices, Purchase Invoices and Journal
Entries whose classes or location differ from their QuickBooks record.

It reads QuickBooks and ERPNext only and changes nothing. It uses the same
test as the pull (qb_classes.changes): item rows, the charge rows and the
US purchase tax rows the push sends as lines, and the header class with
one class per transaction.

A listed document is not changed here: a pull amends it the next time its
QuickBooks record is edited, or it is amended by hand.

	bench --site site1.local execute quickbooks_connector.repairs.issue_93_class_check.run
"""

from types import SimpleNamespace

import frappe

from quickbooks_connector.core.constants import MINOR_VERSION

MAP_DOCTYPE = "QuickBooks Entity Map"
DOCTYPES = ("Sales Invoice", "Purchase Invoice", "Journal Entry")
ENTITIES = ("Invoice", "CreditMemo", "SalesReceipt", "RefundReceipt", "Bill", "VendorCredit", "Purchase",
	"JournalEntry")
PAGE = 1000


def run():
	"""
	Print each linked, submitted document whose class or location differs
	from QuickBooks, and a count.

	Returns:
		list: One dict per document that differs.
	"""
	from quickbooks_connector.masters import classes as qb_classes
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings

	settings = get_settings()
	api = QuickBooksAPI()
	ctx = SimpleNamespace(settings=settings, api=api, company=settings.company)
	st = qb_classes.ctx_state(ctx)
	if not (st.classes or st.locations):
		print("Sync Classes and Sync Locations are off: nothing to check.")
		return []
	found = check(ctx, records(api))
	for row in found:
		print(f"{row['doctype']} {row['name']} ({row['entity']} {row['qbo_id']}): {', '.join(row['changes'])}")
		print(f"    QuickBooks classes: {row['qbo']}  ERPNext classes: {row['erp']}")
	print(f"{len(found)} document(s) differ.")
	return found


def check(ctx, by_entity):
	"""
	The linked, submitted documents whose class or location differs.

	Parameters:
		ctx (SimpleNamespace, required): settings, api, company.
		by_entity (dict, required): {entity: {Id: record}}.

	Returns:
		list: dicts (doctype, name, entity, qbo_id, changes, qbo, erp).
	"""
	from quickbooks_connector.masters import classes as qb_classes

	found = []
	for link in frappe.get_all(MAP_DOCTYPE, filters={"status": "Linked", "reference_doctype": ["in", DOCTYPES],
			"qbo_entity": ["in", ENTITIES]}, fields=["reference_doctype", "reference_name", "qbo_entity", "qbo_id"],
			order_by="reference_doctype, reference_name"):
		record = by_entity.get(link.qbo_entity, {}).get(str(link.qbo_id))
		if not record or frappe.db.get_value(link.reference_doctype, link.reference_name, "docstatus") != 1:
			continue
		doc = frappe.get_doc(link.reference_doctype, link.reference_name)
		changes = qb_classes.changes(doc, record, ctx)
		if changes:
			found.append({"doctype": doc.doctype, "name": doc.name, "entity": link.qbo_entity,
				"qbo_id": link.qbo_id, "changes": changes, "qbo": _names(qb_classes.qbo_class_ids(record)),
				"erp": _names(qb_classes.erp_class_ids(doc, ctx.settings))})
	return found


def records(api):
	"""
	Every QuickBooks record of the checked entities, by Id.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.

	Returns:
		dict: {entity: {Id: record}}.
	"""
	out = {}
	for entity in ENTITIES:
		rows, start = {}, 1
		while True:
			query = f"SELECT * FROM {entity} STARTPOSITION {start} MAXRESULTS {PAGE}"
			page = api.make_request("query", params={"query": query, "minorversion": MINOR_VERSION}).get(
				"QueryResponse", {}).get(entity) or []
			rows.update({str(r["Id"]): r for r in page})
			if len(page) < PAGE:
				break
			start += PAGE
		out[entity] = rows
	return out


def _names(ids):
	"""Class Ids as cost center names where the Entity Map links them."""
	from quickbooks_connector.masters import classes as qb_classes

	return sorted(qb_classes._linked_name("Class", i, "Cost Center") or i for i in ids)
