# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Documents made in ERPNext whose QuickBooks record is deleted or voided in
QuickBooks.

Pull (CDC reports a deleted record; a voided one comes back with total 0
and a "Voided" memo): the Entity Map tells which ERPNext document owns the
record and in which role (Main, Deduction, Advance Link, Credit Link,
Reference Link). Only documents made in ERPNext (origin ERPNext) are
handled here; documents made in QuickBooks are cancelled by the normal
pull, as before. A void follows the same setting as a delete.

| Deleted / voided | Setting "Keep and flag" (default)    | Setting "Cancel in ERPNext"     |
|------------------|--------------------------------------|---------------------------------|
| Main             | status Deleted / Voided in           | document cancelled, comment     |
|                  | QuickBooks, comment, open Sync Issue |                                 |
|                  | "Deleted / Voided in QuickBooks"     |                                 |
| other roles      | comment, open Sync Issue             | same (the document stays: its   |
|                  |                                      | own record is still there)      |

A record the connector itself removed (a cancel in ERPNext voids an
invoice, sets a payment to $0 or deletes a bill) is skipped: the push
registers it first (qb_push_registry.remember_deleted), and after the
commit its Entity Map row is no longer Linked.

Push (button, Sync Issue Retry): resend_check() first reads the linked
records. When the Main record is gone or voided, the push creates the
document again as a new record (a voided record is not reused; new id in
the Entity Map, comment); a link record that is gone is made again by the
normal link sync. The Sync Issue closes when the document is pushed again
or cancelled in ERPNext.
"""

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, flt, get_datetime, now_datetime

SETTING = "deleted_or_voided_in_quickbooks_action"
KEEP = "Keep and flag"
CANCEL = "Cancel in ERPNext"
GONE = "Deleted in QuickBooks"  # Entity Map status and Sync Issue error type
VOIDED = "Voided in QuickBooks"  # Entity Map status, Sync Issue error type and document status
REMOVED = (GONE, VOIDED)
# per kind: the word in messages, the document status (own record), the Sync Issue operation, and
# how the normal pull calls the cancel
KINDS = {
	GONE: frappe._dict(verb="deleted", status="Deleted", operation="Delete", how="Deleted"),
	VOIDED: frappe._dict(verb="voided", status=VOIDED, operation="Void", how="Voided"),
}
VOIDABLE_PAYMENTS = ("Payment", "BillPayment")
ID_FIELDS = ("quickbooks_id", "quickbooks_payment_id", "quickbooks_bill_payment_id", "quickbooks_journal_id")
ROLE_LABELS = {"Deduction": "deduction journal", "Advance Link": "$0 bill payment that applies the advance",
	"Credit Link": "$0 payment that links the credit notes", "Reference Link": "$0 payment that applies the journal",
	"Advance": "advance journal"}
_PENDING = "qb_deleted_resend"


def action(settings=None):
	"""
	What the pull does with a document made in ERPNext whose QuickBooks
	record was deleted or voided in QuickBooks.

	Parameters:
		settings (Document, optional): Quickbooks Setting.

	Returns:
		str: KEEP or CANCEL.
	"""
	if settings is None:
		from quickbooks_connector.core.settings import get_settings

		settings = get_settings()
	return CANCEL if settings.get(SETTING) == CANCEL else KEEP


# ------------------------------------------------------------------ pull


def handle(ctx, entity, record, kind=GONE, savepoint=True):
	"""
	A record deleted (CDC) or voided in QuickBooks: handle it when a
	document made in ERPNext owns it.

	Parameters:
		ctx (PullContext, required): The running pull.
		entity (str, required): QuickBooks entity.
		record (dict, required): The record (Id; status Deleted for a delete).
		kind (str, optional): GONE (default) or VOIDED.
		savepoint (bool, optional): Run the change in its own savepoint; False
			when the caller already runs one (PullContext.apply).

	Returns:
		bool: True when handled here; False lets the normal pull handle it.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.core import push_registry as qb_push_registry

	row = qb_entity_map.get(entity, record.get("Id"))
	if not row or row.origin != "ERPNext":
		return False
	verb = KINDS[kind].verb
	if row.status != "Linked":
		# flagged by an earlier pull (the pull windows overlap) or sent again since:
		# the normal pull must not cancel the kept document now
		return row.status in REMOVED and _docstatus(row) == 1
	pushed = qb_push_registry.deleted_by_push(entity, record.get("Id"))
	if pushed:  # our own push removed it (a cancel); its transaction may not be committed yet
		ctx.note("skipped", entity, record, "{0} by the push of {1} {2}".format(verb, *pushed))
		return True
	if kind == VOIDED and qb_entity_map.is_own_push(entity, record):  # exactly what we last wrote
		ctx.note("skipped", entity, record, "own push from ERPNext (same SyncToken)")
		return True
	if _docstatus(row) != 1:
		qb_entity_map.set_status(entity, record.get("Id"), kind)  # the document is cancelled already
		return True
	main = (row.link_role or "Main") == "Main"
	fn = cancel if main and action(ctx.settings) == CANCEL else flag
	if savepoint:
		ctx.run_in_savepoint(entity, record, lambda: fn(ctx, row, entity, record, kind),
			operation=KINDS[kind].operation)
	else:
		fn(ctx, row, entity, record, kind)
	return True


def handle_void(ctx, entity, record, savepoint=True):
	"""
	A record voided in QuickBooks: handle it as a delete (same setting) when
	a document made in ERPNext owns it.

	Parameters:
		ctx (PullContext, required): The running pull.
		entity (str, required): QuickBooks entity.
		record (dict, required): The QuickBooks record.
		savepoint (bool, optional): See handle().

	Returns:
		bool: True when handled here; False lets the normal pull handle it.
	"""
	if not is_voided(entity, record):
		return False
	return handle(ctx, entity, record, VOIDED, savepoint)


def is_voided(entity, record):
	"""
	Whether a QuickBooks record is voided: amount 0 and a memo that starts
	with "Voided" (QuickBooks writes "Voided - <memo>", in the app and through
	the API). A payment voided through the API has no memo and no lines.

	Parameters:
		entity (str, required): QuickBooks entity.
		record (dict, required): The QuickBooks record.

	Returns:
		bool
	"""
	if record.get("status") == "Deleted":
		return False
	amount = record.get("TotalAmt", record.get("Amount"))
	if amount is None or flt(amount) != 0:
		return False
	if (record.get("PrivateNote") or "").strip().lower().startswith("voided"):
		return True
	return entity in VOIDABLE_PAYMENTS and not record.get("Line")


def flag(ctx, row, entity, record, kind=GONE):
	"""
	Keep the document; say that its QuickBooks record was deleted or voided:
	status Deleted / Voided in QuickBooks (own record only), a comment and an
	open Sync Issue.

	Parameters:
		ctx (PullContext, required): The running pull.
		row (Document, required): The Entity Map row of the record.
		entity (str, required): QuickBooks entity.
		record (dict, required): The QuickBooks record.
		kind (str, optional): GONE (default) or VOIDED.

	Returns:
		None
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	doctype, name, qbo_id = row.reference_doctype, row.reference_name, str(record.get("Id"))
	verb = KINDS[kind].verb
	qb_entity_map.set_status(entity, qbo_id, kind)
	role = row.link_role or "Main"
	if role == "Main":
		message = _("QuickBooks {0} {1} was {2} in QuickBooks. This {3} was made in ERPNext, so it is kept. "
			"Cancel it here, or click Push to QuickBooks to send it again as a new QuickBooks record.").format(
			entity, qbo_id, _(verb), _(doctype))
		_set_values(doctype, name, {"quickbooks_sync_status": KINDS[kind].status, "quickbooks_sync_error": message})
	else:
		message = _("QuickBooks {0} {1} (the {2} of this {3}) was {4} in QuickBooks. Click Update in QuickBooks "
			"to send it again.").format(entity, qbo_id, _(ROLE_LABELS.get(role, role)), _(doctype), _(verb))
	frappe.get_doc(doctype, name).add_comment("Comment", message)
	open_issue(doctype, name, entity, qbo_id, message, kind)
	ctx.note("updated", entity, record, f"{verb} in QuickBooks: kept and flagged", name, doctype=doctype)


def cancel(ctx, row, entity, record, kind=GONE):
	"""
	Setting "Cancel in ERPNext": cancel the document whose own QuickBooks
	record was deleted or voided, through the normal pull path where one
	exists (invoices: their payments become advances; payments: their
	credits and deduction journals follow).

	Parameters:
		ctx (PullContext, required): The running pull.
		row (Document, required): The Entity Map row (role Main).
		entity (str, required): QuickBooks entity.
		record (dict, required): The QuickBooks record.
		kind (str, optional): GONE (default) or VOIDED.

	Returns:
		None
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.payments import pull as qb_payments
	from quickbooks_connector.pull import specs as pull_specs

	doctype, name, how = row.reference_doctype, row.reference_name, KINDS[kind].how
	if doctype in ("Sales Invoice", "Purchase Invoice") and entity in pull_specs.SPECS:
		return ctx.cancel_linked(pull_specs.SPECS[entity], name, record, how)
	if doctype == "Payment Entry" and entity in qb_payments.PAY_SPECS:
		return qb_payments.cancel_payment(ctx, qb_payments.PAY_SPECS[entity], name, record, how)
	doc = frappe.get_doc(doctype, name)
	doc.flags.from_quickbooks = True
	doc.flags.ignore_permissions = True
	doc.cancel()
	_set_values(doctype, name, {"quickbooks_sync_status": "Deleted" if kind == GONE else "Voided"})
	qb_entity_map.set_status(entity, record.get("Id"), GONE if kind == GONE else "Cancelled")
	doc.add_comment("Comment", _("Cancelled because QuickBooks {0} {1} was {2} in QuickBooks.").format(
		entity, record.get("Id"), _(KINDS[kind].verb)))
	ctx.note("updated", entity, record, f"{KINDS[kind].verb} in QuickBooks: cancelled", name, doctype=doctype)


def open_issue(doctype, name, entity, qbo_id, message, kind=GONE):
	"""
	Open the Sync Issue "Deleted in QuickBooks" or "Voided in QuickBooks" of
	a document. It waits for a person: no automatic retry (that would send
	the document again).

	Parameters:
		doctype (str, required): The ERPNext doctype.
		name (str, required): The document.
		entity (str, required): QuickBooks entity of the record.
		qbo_id (str, required): Its id.
		message (str, required): What happened.
		kind (str, optional): GONE (default) or VOIDED: the error type.

	Returns:
		str: The Sync Issue name, or None.
	"""
	from quickbooks_connector.core import issues as qb_issues

	issue = qb_issues.record_failure("Push", message, entity=entity, qbo_id=qbo_id, reference_doctype=doctype,
		reference_name=name, operation=KINDS[kind].operation, status="Partial", error_type=kind)
	if issue:
		frappe.db.set_value(qb_issues.DOCTYPE, issue, "next_retry_at", None, update_modified=False)
	return issue


def close_issue(doctype, name, note):
	"""
	Close the open "Deleted in QuickBooks" / "Voided in QuickBooks" Sync
	Issue of a document.

	Parameters:
		doctype (str, required): The ERPNext doctype.
		name (str, required): The document.
		note (str, required): Why it is closed.

	Returns:
		None
	"""
	from quickbooks_connector.core import issues as qb_issues

	for issue in frappe.get_all(qb_issues.DOCTYPE, filters={"resolution": "Open", "error_type": ["in", REMOVED],
			"reference_doctype": doctype, "reference_name": name}, pluck="name"):
		qb_issues._close(issue, "Resolved", note)


def on_cancel(doc, method=None):
	"""
	Cancel hook (Sales / Purchase Invoice, Payment Entry, Journal Entry):
	the document is cancelled in ERPNext, so its "Deleted in QuickBooks" /
	"Voided in QuickBooks" issue is closed.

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
	True when the document's own QuickBooks record was deleted or voided in
	QuickBooks (Entity Map row Main, status Deleted / Voided in QuickBooks):
	a cancel then has nothing to remove there.

	Parameters:
		doc (Document, required): The document.

	Returns:
		bool
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	row = qb_entity_map.for_document(doc.doctype, doc.name)
	return bool(row and row.status in REMOVED and doc.get("quickbooks_sync_status") in ("Deleted", VOIDED))


def removed_in_quickbooks(doctype, name):
	"""
	True when the document's own QuickBooks record was deleted or voided in
	QuickBooks: an amendment of it gets a new record (a voided one is not
	reused).

	Parameters:
		doctype (str, required): The ERPNext doctype.
		name (str, required): The document (for an amendment: amended_from).

	Returns:
		bool
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	if not name:
		return False
	status = frappe.db.get_value(qb_entity_map.DOCTYPE, {"reference_doctype": doctype, "reference_name": name,
		"link_role": ["in", ["Main", "", None]]}, "status", order_by="modified desc")
	return status in REMOVED


def rescan(since, dry_run=1):
	"""
	Find records deleted in QuickBooks since a date (CDC, at most 30 days
	back) that belong to documents made in ERPNext, and handle them as the
	pull does now. For deletes made before this code was installed.
	Touches only documents made in ERPNext.

	Usage:
		bench --site <site> execute quickbooks_connector.pull.deleted.rescan --kwargs "{'since': '2026-12-17'}"
		... --kwargs "{'since': '2026-12-17', 'dry_run': 0}" after the dry run is approved.

	Parameters:
		since (str, required): Date or datetime to look back to.
		dry_run (int, optional): 1 (default) lists what would change, changes nothing.

	Returns:
		dict: plan (list of changes) and, after a real run, the pull summary.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings
	from quickbooks_connector.pull.context import PullContext
	from quickbooks_connector.pull.fetch import qbo_datetime, records_of
	from quickbooks_connector.pull.specs import CDC_MAX_DAYS, PULL_ORDER
	from quickbooks_connector.core.constants import MINOR_VERSION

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
	document's own record is gone or voided (marked by the pull), its other
	records (links, deduction journal) are removed too: they belonged to it.

	Parameters:
		doctype (str, required): The ERPNext doctype.
		name (str, required): The document.
		api (QuickBooksAPI, required): The QuickBooks client.

	Returns:
		frappe._dict: The deleted or voided Main row (the push creates the
		document again), or None.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	main = qb_entity_map.for_document(doctype, name)
	if not main:
		return None
	if main.status == "Linked" and not exists(api, main.qbo_entity, main.qbo_id):
		qb_entity_map.set_status(main.qbo_entity, main.qbo_id, GONE)
		main.status = GONE
	gone = main.status in REMOVED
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
	from quickbooks_connector.core.client import QuickBooksAPI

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
	the comment and close the "Deleted / Voided in QuickBooks" issue.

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
	verb = KINDS.get(old.status, KINDS[GONE]).verb
	message = _("QuickBooks {0} {1} was {2} in QuickBooks; sent again as {3} {4}.").format(
		old.qbo_entity, old.qbo_id, _(verb), entity, new_id)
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
	from quickbooks_connector.pull.fetch import fetch_one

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
	from quickbooks_connector.pull.fetch import fetch_one
	from quickbooks_connector.core.constants import MINOR_VERSION

	try:
		current = fetch_one(api, entity, qbo_id)
		if current:
			api.make_request(entity.lower(), method="POST", data={"Id": str(qbo_id), "SyncToken": current["SyncToken"]},
				params={"minorversion": MINOR_VERSION, "operation": "delete"})
	except Exception as e:
		frappe.log_error("QuickBooks resend", f"could not delete {entity} {qbo_id}: {e}")


def _docstatus(row):
	"""
	docstatus of the document an Entity Map row belongs to.

	Parameters:
		row (Document, required): The Entity Map row.

	Returns:
		int
	"""
	return frappe.db.get_value(row.reference_doctype, row.reference_name, "docstatus")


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
