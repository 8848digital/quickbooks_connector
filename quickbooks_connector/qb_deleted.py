# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Documents made in ERPNext whose QuickBooks record is deleted in QuickBooks.

Pull (CDC reports a deleted record): the Entity Map tells which ERPNext
document owns the record and in which role (Main, Deduction, Advance Link,
Credit Link, Reference Link). Only documents made in ERPNext (origin
ERPNext) are handled here; documents made in QuickBooks are cancelled by
the normal pull, as before.

| Deleted record | Setting "Keep and flag" (default)  | Setting "Cancel in ERPNext"     |
|----------------|------------------------------------|---------------------------------|
| Main           | status Deleted, comment, open      | document cancelled, comment     |
|                | Sync Issue "Deleted in QuickBooks" |                                 |
| other roles    | comment, open Sync Issue           | same (the document stays: its   |
|                |                                    | own record is still there)      |

Push (button, Sync Issue Retry): resend_check() first reads the linked
records. When the Main record is gone, the push creates the document
again (new id in the Entity Map, comment); a link record that is gone is
made again by the normal link sync. The Sync Issue closes when the
document is pushed again or cancelled in ERPNext.
"""

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, get_datetime, now_datetime

SETTING = "deleted_in_quickbooks_action"
KEEP = "Keep and flag"
CANCEL = "Cancel in ERPNext"
GONE = "Deleted in QuickBooks"  # Entity Map status and Sync Issue error type
ID_FIELDS = ("quickbooks_id", "quickbooks_payment_id", "quickbooks_bill_payment_id", "quickbooks_journal_id")
ROLE_LABELS = {"Deduction": "deduction journal", "Advance Link": "$0 bill payment that applies the advance",
	"Credit Link": "$0 payment that links the credit notes", "Reference Link": "$0 payment that applies the journal",
	"Advance": "advance journal"}
_PENDING = "qb_deleted_resend"


def action(settings=None):
	"""
	What the pull does with a document made in ERPNext whose QuickBooks
	record was deleted in QuickBooks.

	Parameters:
		settings (Document, optional): Quickbooks Setting.

	Returns:
		str: KEEP or CANCEL.
	"""
	if settings is None:
		from quickbooks_connector.api import get_settings

		settings = get_settings()
	return CANCEL if settings.get(SETTING) == CANCEL else KEEP


# ------------------------------------------------------------------ pull


def handle(ctx, entity, record):
	"""
	A record deleted in QuickBooks (CDC): handle it when a document made in
	ERPNext owns it.

	Parameters:
		ctx (PullContext, required): The running pull.
		entity (str, required): QuickBooks entity.
		record (dict, required): The CDC record (Id, status Deleted).

	Returns:
		bool: True when handled here; False lets the normal pull handle it.
	"""
	from quickbooks_connector import qb_entity_map, qb_push_registry

	row = qb_entity_map.get(entity, record.get("Id"))
	if not row or row.origin != "ERPNext":
		return False
	if row.status != "Linked":
		# flagged by an earlier pull (the pull windows overlap) or sent again since:
		# the normal pull must not cancel the kept document now
		return row.status == GONE and frappe.db.get_value(row.reference_doctype, row.reference_name, "docstatus") == 1
	pushed = qb_push_registry.deleted_by_push(entity, record.get("Id"))
	if pushed:  # our own push removed it; its transaction may not be committed yet
		ctx.note("skipped", entity, record, "deleted by the push of {0} {1}".format(*pushed))
		return True
	if frappe.db.get_value(row.reference_doctype, row.reference_name, "docstatus") != 1:
		qb_entity_map.set_status(entity, record.get("Id"), GONE)  # the document is cancelled already
		return True
	main = (row.link_role or "Main") == "Main"
	fn = cancel if main and action(ctx.settings) == CANCEL else flag
	ctx.run_in_savepoint(entity, record, lambda: fn(ctx, row, entity, record), operation="Delete")
	return True


def flag(ctx, row, entity, record):
	"""
	Keep the document; say that its QuickBooks record was deleted: status
	Deleted (own record only), a comment and an open Sync Issue.

	Parameters:
		ctx (PullContext, required): The running pull.
		row (Document, required): The Entity Map row of the deleted record.
		entity (str, required): QuickBooks entity.
		record (dict, required): The CDC record.

	Returns:
		None
	"""
	from quickbooks_connector import qb_entity_map

	doctype, name, qbo_id = row.reference_doctype, row.reference_name, str(record.get("Id"))
	qb_entity_map.set_status(entity, qbo_id, GONE)
	role = row.link_role or "Main"
	if role == "Main":
		message = _("QuickBooks {0} {1} was deleted in QuickBooks. This {2} was made in ERPNext, so it is kept. "
			"Cancel it here, or click Push to QuickBooks to send it again.").format(entity, qbo_id, _(doctype))
		_set_values(doctype, name, {"quickbooks_sync_status": "Deleted", "quickbooks_sync_error": message})
	else:
		message = _("QuickBooks {0} {1} (the {2} of this {3}) was deleted in QuickBooks. Click Update in QuickBooks "
			"to send it again.").format(entity, qbo_id, _(ROLE_LABELS.get(role, role)), _(doctype))
	frappe.get_doc(doctype, name).add_comment("Comment", message)
	open_issue(doctype, name, entity, qbo_id, message)
	ctx.note("updated", entity, record, "deleted in QuickBooks: kept and flagged", name, doctype=doctype)


def cancel(ctx, row, entity, record):
	"""
	Setting "Cancel in ERPNext": cancel the document whose own QuickBooks
	record was deleted, through the normal pull path where one exists
	(invoices: their payments become advances; payments: their credits and
	deduction journals follow).

	Parameters:
		ctx (PullContext, required): The running pull.
		row (Document, required): The Entity Map row (role Main).
		entity (str, required): QuickBooks entity.
		record (dict, required): The CDC record.

	Returns:
		None
	"""
	from quickbooks_connector import qb_entity_map, qb_payments, qb_pull

	doctype, name = row.reference_doctype, row.reference_name
	if doctype in ("Sales Invoice", "Purchase Invoice") and entity in qb_pull.SPECS:
		return ctx.cancel_linked(qb_pull.SPECS[entity], name, record, "Deleted")
	if doctype == "Payment Entry" and entity in qb_payments.PAY_SPECS:
		return qb_payments.cancel_payment(ctx, qb_payments.PAY_SPECS[entity], name, record, "Deleted")
	doc = frappe.get_doc(doctype, name)
	doc.flags.from_quickbooks = True
	doc.flags.ignore_permissions = True
	doc.cancel()
	_set_values(doctype, name, {"quickbooks_sync_status": "Deleted"})
	qb_entity_map.set_status(entity, record.get("Id"), GONE)
	doc.add_comment("Comment", _("Cancelled because QuickBooks {0} {1} was deleted in QuickBooks.").format(
		entity, record.get("Id")))
	ctx.note("updated", entity, record, "deleted in QuickBooks: cancelled", name, doctype=doctype)


def open_issue(doctype, name, entity, qbo_id, message):
	"""
	Open the Sync Issue "Deleted in QuickBooks" of a document. It waits for a
	person: no automatic retry (that would send the document again).

	Parameters:
		doctype (str, required): The ERPNext doctype.
		name (str, required): The document.
		entity (str, required): QuickBooks entity of the deleted record.
		qbo_id (str, required): Its id.
		message (str, required): What happened.

	Returns:
		str: The Sync Issue name, or None.
	"""
	from quickbooks_connector import qb_issues

	issue = qb_issues.record_failure("Push", message, entity=entity, qbo_id=qbo_id, reference_doctype=doctype,
		reference_name=name, operation="Delete", status="Partial", error_type=GONE)
	if issue:
		frappe.db.set_value(qb_issues.DOCTYPE, issue, "next_retry_at", None, update_modified=False)
	return issue


def close_issue(doctype, name, note):
	"""
	Close the open "Deleted in QuickBooks" Sync Issue of a document.

	Parameters:
		doctype (str, required): The ERPNext doctype.
		name (str, required): The document.
		note (str, required): Why it is closed.

	Returns:
		None
	"""
	from quickbooks_connector import qb_issues

	for issue in frappe.get_all(qb_issues.DOCTYPE, filters={"resolution": "Open", "error_type": GONE,
			"reference_doctype": doctype, "reference_name": name}, pluck="name"):
		qb_issues._close(issue, "Resolved", note)


def on_cancel(doc, method=None):
	"""
	Cancel hook (Sales / Purchase Invoice, Payment Entry, Journal Entry):
	the document is cancelled in ERPNext, so its "Deleted in QuickBooks"
	issue is closed.

	Parameters:
		doc (Document, required): The cancelled document.
		method (str, optional): Hook event name.

	Returns:
		None
	"""
	try:
		close_issue(doc.doctype, doc.name, _("Closed: the document was cancelled in ERPNext."))
	except Exception as e:
		frappe.log_error("QuickBooks Sync Issue", f"close deleted issue of {doc.doctype} {doc.name}: {e}")


def own_record_gone(doc):
	"""
	True when the document's own QuickBooks record was deleted in QuickBooks
	(Entity Map row Main, status Deleted in QuickBooks): a cancel then has
	nothing to remove there.

	Parameters:
		doc (Document, required): The document.

	Returns:
		bool
	"""
	from quickbooks_connector import qb_entity_map

	row = qb_entity_map.for_document(doc.doctype, doc.name)
	return bool(row and row.status == GONE and doc.get("quickbooks_sync_status") == "Deleted")


def rescan(since, dry_run=1):
	"""
	Find records deleted in QuickBooks since a date (CDC, at most 30 days
	back) that belong to documents made in ERPNext, and handle them as the
	pull does now. For deletes made before this code was installed.
	Touches only documents made in ERPNext.

	Usage:
		bench --site <site> execute quickbooks_connector.qb_deleted.rescan --kwargs "{'since': '2026-12-17'}"
		... --kwargs "{'since': '2026-12-17', 'dry_run': 0}" after the dry run is approved.

	Parameters:
		since (str, required): Date or datetime to look back to.
		dry_run (int, optional): 1 (default) lists what would change, changes nothing.

	Returns:
		dict: plan (list of changes) and, after a real run, the pull summary.
	"""
	from quickbooks_connector import qb_entity_map
	from quickbooks_connector.api import QuickBooksAPI, get_settings
	from quickbooks_connector.qb_pull import CDC_MAX_DAYS, MINOR_VERSION, PULL_ORDER, PullContext, qbo_datetime, records_of

	settings = get_settings()
	since = max(get_datetime(since), add_to_date(now_datetime(), days=-CDC_MAX_DAYS))
	ctx = PullContext(QuickBooksAPI(), settings)
	response = ctx.api.make_request("cdc", params={"entities": ",".join(PULL_ORDER),
		"changedSince": qbo_datetime(since), "minorversion": MINOR_VERSION})
	deleted = [(entity, record) for cdc in response.get("CDCResponse", []) for block in cdc.get("QueryResponse", [])
		for entity in PULL_ORDER for record in records_of(block, entity) if record.get("status") == "Deleted"]
	plan = []
	for entity, record in deleted:
		row = qb_entity_map.get(entity, record.get("Id"))
		if row and row.origin == "ERPNext" and row.status == "Linked":
			main = (row.link_role or "Main") == "Main"
			plan.append({"qbo": f"{entity} {record.get('Id')}", "role": row.link_role or "Main",
				"document": f"{row.reference_doctype} {row.reference_name}",
				"action": "cancel" if main and action(settings) == CANCEL else "keep and flag"})
	print(f"{'DRY RUN: ' if cint(dry_run) else ''}{len(plan)} document(s) made in ERPNext, deleted in QuickBooks since {since}")
	for item in plan:
		print(item)
	if cint(dry_run):
		return {"plan": plan}
	frappe.flags.in_quickbooks_pull = True
	try:
		for entity, record in deleted:
			handle(ctx, entity, record)
	finally:
		frappe.flags.in_quickbooks_pull = False
	frappe.db.commit()
	return {"plan": plan, "summary": ctx.summary()}


# ------------------------------------------------------------------ push


def resend_check(doctype, name, api):
	"""
	Before a push of a document already linked to QuickBooks: check that its
	records still exist there. A record that is gone is marked "Deleted in
	QuickBooks" in the Entity Map, so the push makes it again. When the
	document's own record is gone, its other records (links, deduction
	journal) are removed too: they belonged to the deleted record.

	Parameters:
		doctype (str, required): The ERPNext doctype.
		name (str, required): The document.
		api (QuickBooksAPI, required): The QuickBooks client.

	Returns:
		frappe._dict: The deleted Main row (the push creates the document
		again), or None.
	"""
	from quickbooks_connector import qb_entity_map

	main = qb_entity_map.for_document(doctype, name)
	if not main:
		return None
	if main.status == "Linked" and not exists(api, main.qbo_entity, main.qbo_id):
		qb_entity_map.set_status(main.qbo_entity, main.qbo_id, GONE)
		main.status = GONE
	gone = main.status == GONE
	for row in qb_entity_map.rows_for_document(doctype, name):
		if (row.link_role or "Main") == "Main":
			continue
		if exists(api, row.qbo_entity, row.qbo_id):
			if not gone:
				continue
			_delete_quietly(api, row.qbo_entity, row.qbo_id)
		qb_entity_map.set_status(row.qbo_entity, row.qbo_id, GONE)
	if not gone:
		return None
	pending = getattr(frappe.local, _PENDING, None)
	if pending is None:
		pending = {}
		setattr(frappe.local, _PENDING, pending)
	pending[(doctype, name)] = main
	return main


def prepare_resend(doc, api=None):
	"""
	resend_check() for the invoice pushes, which skip a document that has a
	QuickBooks id: when its record is gone, clear the id so the push creates
	it again.

	Parameters:
		doc (Document, required): Sales / Purchase Invoice.
		api (QuickBooksAPI, optional): The QuickBooks client.

	Returns:
		frappe._dict: The deleted Main row, or None.
	"""
	if not getattr(doc, "quickbooks_id", None):
		return None
	from quickbooks_connector.api import QuickBooksAPI

	gone = resend_check(doc.doctype, doc.name, api or QuickBooksAPI())
	if gone:
		clear_ids(doc)
	return gone


def clear_ids(doc):
	"""
	Remove the QuickBooks ids of a deleted record from the document.

	Parameters:
		doc (Document, required): The document.

	Returns:
		None
	"""
	values = {f: None for f in ID_FIELDS + ("quickbooks_sync_token",) if doc.meta.has_field(f)}
	frappe.db.set_value(doc.doctype, doc.name, values, update_modified=False)
	for key, value in values.items():
		doc.set(key, value)


def after_push(doctype, name, entity, saved):
	"""
	Called when a push saved the document's own record: after a resend, add
	the comment and close the "Deleted in QuickBooks" issue.

	Parameters:
		doctype (str, required): The ERPNext doctype.
		name (str, required): The document.
		entity (str, required): QuickBooks entity saved.
		saved (dict | str, required): The saved record, or its id.

	Returns:
		None
	"""
	old = (getattr(frappe.local, _PENDING, None) or {}).pop((doctype, name), None)
	if not old:
		return
	new_id = saved.get("Id") if isinstance(saved, dict) else saved
	message = _("QuickBooks {0} {1} was deleted in QuickBooks; sent again as {2} {3}.").format(
		old.qbo_entity, old.qbo_id, entity, new_id)
	frappe.get_doc(doctype, name).add_comment("Comment", message)
	close_issue(doctype, name, message)


def exists(api, entity, qbo_id):
	"""
	True when the QuickBooks record exists (also when voided).

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		entity (str, required): QuickBooks entity.
		qbo_id (str, required): Its id.

	Returns:
		bool
	"""
	from quickbooks_connector.qb_pull import fetch_one

	return bool(fetch_one(api, entity, qbo_id))


def _delete_quietly(api, entity, qbo_id):
	"""
	Delete a QuickBooks record; a failure is only logged.

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		entity (str, required): QuickBooks entity.
		qbo_id (str, required): Its id.

	Returns:
		None
	"""
	from quickbooks_connector.qb_pull import MINOR_VERSION, fetch_one

	try:
		current = fetch_one(api, entity, qbo_id)
		if current:
			api.make_request(entity.lower(), method="POST", data={"Id": str(qbo_id), "SyncToken": current["SyncToken"]},
				params={"minorversion": MINOR_VERSION, "operation": "delete"})
	except Exception as e:
		frappe.log_error("QuickBooks resend", f"could not delete {entity} {qbo_id}: {e}")


def _set_values(doctype, name, values):
	"""
	Set the QuickBooks status fields the doctype has.

	Parameters:
		doctype (str, required): The ERPNext doctype.
		name (str, required): The document.
		values (dict, required): Field values.

	Returns:
		None
	"""
	meta = frappe.get_meta(doctype)
	values = {k: v for k, v in values.items() if meta.has_field(k)}
	if values:
		frappe.db.set_value(doctype, name, values, update_modified=False)
