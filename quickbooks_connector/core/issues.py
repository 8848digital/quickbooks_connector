"""QuickBooks Sync Issues: every record that fails to sync, in one place.

- One open issue per record: pull issues are keyed by QuickBooks entity +
  id, push issues by the ERPNext document. A repeat failure updates the
  same issue (attempts, last seen, message) instead of adding a row.
- A later successful sync of the record resolves it automatically.
- The issue is also the retry queue: next_retry_at follows BACKOFF_MINUTES;
  after the last step it waits for a manual Retry.
- Issues survive a rollback of the failing request (like the Sync Log).
"""

import functools
import json

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, get_datetime, now_datetime

DOCTYPE = "QuickBooks Sync Issue"
BACKOFF_MINUTES = (1, 5, 30, 120, 360)
RETRY_BATCH = 20
# Failures no retry can fix: the document breaks a QuickBooks rule
# (qb_payment_checks). They wait, without a next retry, until the document
# is cancelled (and amended), which closes them.
NO_RETRY_PREFIX = "QuickBooks rule:"

_ENTITY_BY_DOCTYPE = {
	("Sales Invoice", 0): "Invoice",
	("Sales Invoice", 1): "CreditMemo",
	("Purchase Invoice", 0): "Bill",
	("Purchase Invoice", 1): "VendorCredit",
	("Purchase Order", 0): "PurchaseOrder",
}


# ------------------------------------------------------------- classify


def classify(message):
	"""(status, error_type) for a failure message."""
	text = (message or "").lower()
	if any(k in text for k in ("closed accounting period", "accounting period", "books have been closed",
		"period closing", "frozen", "posting date is before")):
		return "Validation Error", "Closed Period"
	if any(k in text for k in ("network error", "timed out", "timeout", "quickbooks error 5", "quickbooks error 3",
		"unexpected quickbooks api error", "connection")):
		if "quickbooks error 5010" in text:
			return "Error", "Stale Object"
		return "Error", "API Error"
	if "quickbooks error" in text:
		return "Error", "API Error"
	if any(k in text for k in ("not found", "could not create", "was not created", "set '", "missing", "no expense account",
		"not an expense account", "category")):
		return "Validation Error", "Missing Mapping"
	if any(k in text for k in ("total check", "tax check", "mismatch")):
		return "Partial", "Total Mismatch"
	if "has payments" in text or "needs manual amend" in text:
		return "Partial", "Has Payments"
	return "Validation Error", "Validation"


# ------------------------------------------------------------- record / resolve


def _key_filters(direction, entity=None, qbo_id=None, reference_doctype=None, reference_name=None, error_type=None):
	# A Conflict issue is kept apart: a later sync of the record never
	# overwrites or resolves it; a person closes it after reading both versions.
	filters = {"resolution": "Open", "direction": direction,
		"error_type": "Conflict" if error_type == "Conflict" else ["!=", "Conflict"]}
	if direction == "Pull" and entity and qbo_id:
		filters.update({"qbo_entity": entity, "qbo_id": str(qbo_id)})
	elif reference_doctype and reference_name:
		filters.update({"reference_doctype": reference_doctype, "reference_name": reference_name})
	elif entity and qbo_id:
		filters.update({"qbo_entity": entity, "qbo_id": str(qbo_id)})
	else:
		return None
	return filters


def ignored_issue(direction, entity=None, qbo_id=None, reference_doctype=None, reference_name=None):
	"""Name of the Ignored issue of this record, or None. A person ignored
	it, so a new failure of the same record is not reported again."""
	filters = _key_filters(direction, entity, qbo_id, reference_doctype, reference_name)
	if not filters:
		return None
	filters["resolution"] = "Ignored"
	return frappe.db.get_value(DOCTYPE, filters, "name")


def record_failure(direction, message, *, entity=None, qbo_id=None, doc_number=None, reference_doctype=None,
		reference_name=None, operation=None, details=None, status=None, error_type=None):
	"""Open (or update) the issue for this record. Never raises."""
	payload = dict(direction=direction, message=str(message or "")[:2000], entity=entity, qbo_id=qbo_id,
		doc_number=doc_number, reference_doctype=reference_doctype, reference_name=reference_name,
		operation=operation, details=details, status=status, error_type=error_type)
	try:
		name = _upsert(payload)
		_keep_on_rollback(payload)
		return name
	except Exception as e:
		try:
			frappe.log_error("QuickBooks Sync Issue", f"{payload}: {e}")
		except Exception:
			pass


def _upsert(p):
	auto_status, auto_type = classify(p["message"])
	status, error_type = p.get("status") or auto_status, p.get("error_type") or auto_type
	now = now_datetime()
	filters = _key_filters(p["direction"], p.get("entity"), p.get("qbo_id"), p.get("reference_doctype"), p.get("reference_name"),
		p.get("error_type"))
	if not filters:
		return None
	details = p.get("details")
	if details is not None and not isinstance(details, str):
		details = json.dumps(details, indent=2, default=str)
	existing = frappe.db.get_value(DOCTYPE, filters, ["name", "attempts"], as_dict=True)
	attempts = cint(existing.attempts) + 1 if existing else 1
	values = {
		"status": status,
		"error_type": error_type,
		"message": p["message"],
		"last_seen": now,
		"attempts": attempts,
		"next_retry_at": add_to_date(now, minutes=BACKOFF_MINUTES[attempts - 1])
			if attempts <= len(BACKOFF_MINUTES) and retries_automatically(p["message"])
			and not (p["direction"] == "Push" and error_type == "Total Mismatch") else None,
	}
	for field, key in (("details", None), ("operation", "operation"), ("qbo_doc_number", "doc_number"),
			("qbo_entity", "entity"), ("qbo_id", "qbo_id"), ("reference_doctype", "reference_doctype"),
			("reference_name", "reference_name")):
		value = details if field == "details" else p.get(key)
		if value:
			values[field] = str(value) if field == "qbo_id" else value
	if existing:
		frappe.db.set_value(DOCTYPE, existing.name, values)
		return existing.name
	doc = frappe.get_doc({"doctype": DOCTYPE, "direction": p["direction"], "resolution": "Open", "first_seen": now, **values})
	doc.flags.ignore_permissions = True
	doc.flags.ignore_links = True
	doc.insert()
	return doc.name


def retries_automatically(message):
	"""
	Whether an issue with this message gets a next retry time. A broken
	QuickBooks rule (NO_RETRY_PREFIX) does not: only a change of the
	document can fix it.

	Parameters:
		message (str, required): The failure message.

	Returns:
		bool
	"""
	return not str(message or "").startswith(NO_RETRY_PREFIX)


def close_rule_issues(doctype, name, note):
	"""
	Close the open push issues of a document that broke a QuickBooks rule,
	for example when the document is cancelled. Never raises.

	Parameters:
		doctype (str, required): The ERPNext doctype.
		name (str, required): The document.
		note (str, required): Why the issue is closed.

	Returns:
		list: The closed issue names.
	"""
	try:
		names = frappe.get_all(DOCTYPE, pluck="name", filters={"resolution": "Open", "direction": "Push",
			"reference_doctype": doctype, "reference_name": name, "message": ["like", f"{NO_RETRY_PREFIX}%"]})
		for issue in names:
			_close(issue, "Resolved", note)
		return names
	except Exception as e:
		try:
			frappe.log_error("QuickBooks Sync Issue", f"close rule issues {doctype} {name}: {e}")
		except Exception:
			pass
		return []


def resolve(direction, *, entity=None, qbo_id=None, reference_doctype=None, reference_name=None, note=None,
		keep_partial=False):
	"""Resolve the open issue of a record that just synced. Never raises.
	keep_partial: leave Partial issues (waiting for a person) open."""
	try:
		filters = _key_filters(direction, entity, qbo_id, reference_doctype, reference_name)
		if not filters:
			return
		if keep_partial:
			filters["status"] = ["!=", "Partial"]
		for name in frappe.get_all(DOCTYPE, filters=filters, pluck="name"):
			_close(name, "Resolved", note or _("Synced successfully on a later attempt."))
	except Exception as e:
		try:
			frappe.log_error("QuickBooks Sync Issue", f"resolve {direction} {entity} {qbo_id} {reference_name}: {e}")
		except Exception:
			pass


def _close(name, resolution, note=None):
	frappe.db.set_value(DOCTYPE, name, {
		"resolution": resolution,
		"resolved_by": frappe.session.user if frappe.session and frappe.session.user != "Guest" else "Administrator",
		"resolved_on": now_datetime(),
		"next_retry_at": None,
		**({"status": "Success"} if resolution == "Resolved" else {}),
	})
	if note:
		frappe.get_doc(DOCTYPE, name).add_comment("Comment", note)


_PENDING = "quickbooks_sync_issues_pending"


def _keep_on_rollback(payload):
	"""If the caller's transaction is rolled back, write the issue again and
	commit it on its own (queued behind Frappe's after_rollback callbacks)."""
	pending = getattr(frappe.local, _PENDING, None)
	if pending is None:
		pending = []
		setattr(frappe.local, _PENDING, pending)
		frappe.db.after_commit.add(lambda: setattr(frappe.local, _PENDING, None))
		frappe.db.after_rollback.add(lambda: frappe.db.after_rollback.add(_restore))
	pending.append(payload)


def _restore():
	entries = getattr(frappe.local, _PENDING, None) or []
	setattr(frappe.local, _PENDING, None)
	try:
		for payload in entries:
			_upsert(payload)
		if entries:
			frappe.db.commit()
	except Exception as e:
		frappe.log_error("QuickBooks Sync Issue", f"restore after rollback: {e}")


# ------------------------------------------------------------- push tracking


def track_push(doctype, entity_of=None):
	"""Decorator for push entry points whose first argument is the ERPNext
	document or its name. A failure (exception, or a result with
	success False / status failed) opens or updates an issue; a success
	resolves it. Only the outermost tracked call records, so a push button
	that calls the builder isn't counted twice."""

	def decorator(fn):
		@functools.wraps(fn)
		def wrapper(*args, **kwargs):
			depth = getattr(frappe.local, "qb_track_depth", 0)
			frappe.local.qb_track_depth = depth + 1
			first = args[0] if args else next(iter(kwargs.values()), None)
			name = first if isinstance(first, str) else getattr(first, "name", None)
			try:
				result = fn(*args, **kwargs)
			except Exception as e:
				if depth == 0:
					_totals().forget_pushed()
					_push_failed(doctype, name, str(e), fn.__name__)
				raise
			finally:
				frappe.local.qb_track_depth = depth
			if depth == 0:
				failed = isinstance(result, dict) and (result.get("success") is False or result.get("status") == "failed")
				if failed:
					_totals().forget_pushed()
					_push_failed(doctype, name, result.get("error") or result.get("reason") or "Push failed", fn.__name__)
				elif not (isinstance(result, dict) and result.get("status") == "skipped"):
					resolve("Push", reference_doctype=doctype, reference_name=name)
					_totals().check_pushed()  # after resolve: a total difference opens its own issue
				else:
					_totals().forget_pushed()
			return result

		return wrapper

	return decorator


def _totals():
	"""
	The qb_totals module (imported late: it imports this module's callers).

	Returns:
		module: quickbooks_connector.tax.totals.
	"""
	from quickbooks_connector.tax import totals as qb_totals

	return qb_totals


def _push_failed(doctype, name, message, operation):
	if not name:
		return
	if doctype == "Payment Entry":
		values = frappe.db.get_value(doctype, name, ["quickbooks_entity", "quickbooks_payment_id",
			"quickbooks_bill_payment_id", "quickbooks_journal_id"], as_dict=True) or {}
		record_failure("Push", message, entity=values.get("quickbooks_entity"), qbo_id=values.get("quickbooks_payment_id")
			or values.get("quickbooks_bill_payment_id") or values.get("quickbooks_journal_id"), reference_doctype=doctype,
			reference_name=name, operation=operation, details={"error": message, "traceback": frappe.get_traceback()})
		return
	if doctype == "Journal Entry":
		qbo_id = frappe.db.get_value(doctype, name, "quickbooks_id")
		record_failure("Push", message, entity="JournalEntry", qbo_id=qbo_id, reference_doctype=doctype,
			reference_name=name, operation=operation, details={"error": message, "traceback": frappe.get_traceback()})
		return
	try:
		values = frappe.db.get_value(doctype, name, ["is_return", "quickbooks_id", "quickbooks_entity"], as_dict=True) or {}
		if not isinstance(values, dict):
			values = {}
	except Exception:
		values = {}
	entity = values.get("quickbooks_entity") or _ENTITY_BY_DOCTYPE.get((doctype, cint(values.get("is_return"))))
	record_failure("Push", message, entity=entity, qbo_id=values.get("quickbooks_id"), reference_doctype=doctype,
		reference_name=name, operation=operation, details={"error": message, "traceback": frappe.get_traceback()})


# ------------------------------------------------------------- actions


@frappe.whitelist()
def retry_issue(name):
	frappe.only_for(("System Manager", "Accounts Manager"))
	return _retry(name)


@frappe.whitelist()
def mark_resolved(name):
	frappe.only_for(("System Manager", "Accounts Manager"))
	_close(name, "Resolved", _("Marked resolved by {0}.").format(frappe.session.user))
	return {"message": _("Marked resolved"), "resolved": True}


@frappe.whitelist()
def ignore_issue(name):
	frappe.only_for(("System Manager", "Accounts Manager"))
	_close(name, "Ignored", _("Ignored by {0}.").format(frappe.session.user))
	return {"message": _("Ignored"), "resolved": True}


@frappe.whitelist()
def retry_all_failed():
	"""Dashboard button: retry every open issue now (up to RETRY_BATCH)."""
	frappe.only_for(("System Manager", "Accounts Manager"))
	names = frappe.get_all(DOCTYPE, filters={"resolution": "Open"}, pluck="name", order_by="last_seen asc", limit=RETRY_BATCH)
	results = [_retry(n) for n in names]
	return {"retried": len(names), "resolved": sum(1 for r in results if r.get("resolved"))}


def retry_due():
	"""Scheduler (every 5 minutes): retry open issues whose next retry time
	has come, when "Retry Failed Syncs Automatically" is on."""
	from quickbooks_connector.core.settings import get_settings

	settings = get_settings()
	if not settings.is_connected or not cint(settings.get("auto_retry_failed") if settings.get("auto_retry_failed") is not None else 1):
		return
	now = now_datetime()
	# "is set": Frappe compares an empty Datetime as 0001-01-01, so an issue with
	# no next retry (after the last step, or paused) was due every 5 minutes
	names = frappe.get_all(DOCTYPE, filters=[["resolution", "=", "Open"], ["next_retry_at", "is", "set"],
		["next_retry_at", "<=", now]], pluck="name", order_by="next_retry_at asc", limit=RETRY_BATCH)
	for name in names:
		try:
			_retry(name)
		except Exception as e:
			frappe.db.rollback()
			_count_failed_retry(name, e)
		else:
			_count_if_still_due(name, now)
		frappe.db.commit()


def _count_if_still_due(name, started):
	"""
	A retry that ended without an error but left the issue open and due
	(nothing recorded a new failure, nothing resolved it) counts as an
	attempt too, or it would run again every 5 minutes.

	Parameters:
		name (str, required): The Sync Issue.
		started (datetime, required): When this run of retry_due started.

	Returns:
		None
	"""
	row = frappe.db.get_value(DOCTYPE, name, ["resolution", "next_retry_at"], as_dict=True)
	if row and row.resolution == "Open" and row.next_retry_at and get_datetime(row.next_retry_at) <= started:
		_count_failed_retry(name, None)


def _count_failed_retry(name, error):
	"""
	A retry that raised: count the attempt and move next_retry_at by the
	backoff (after the last step: no automatic retry). Without this the
	rollback leaves next_retry_at in the past and the issue is retried every
	5 minutes, for ever.

	Parameters:
		name (str, required): The Sync Issue.
		error (Exception, optional): What the retry raised; None keeps the message.

	Returns:
		None
	"""
	try:
		attempts = cint(frappe.db.get_value(DOCTYPE, name, "attempts")) + 1
		frappe.db.set_value(DOCTYPE, name, {
			"attempts": attempts,
			"last_seen": now_datetime(),
			"message": (str(error)[:2000] if error else "") or frappe.db.get_value(DOCTYPE, name, "message"),
			"next_retry_at": add_to_date(now_datetime(), minutes=BACKOFF_MINUTES[attempts - 1])
				if attempts <= len(BACKOFF_MINUTES) else None,
		}, update_modified=True)
	except Exception as e:
		frappe.log_error("QuickBooks Sync Issue", f"count failed retry {name}: {e}")


def _retry(name):
	issue = frappe.get_doc(DOCTYPE, name)
	if issue.resolution != "Open":
		return {"message": _("Issue is already {0}").format(issue.resolution), "resolved": True}
	if issue.direction == "Pull":
		_retry_pull(issue)
	else:
		_retry_push(issue)
	frappe.db.commit()
	resolution = frappe.db.get_value(DOCTYPE, name, "resolution")
	resolved = resolution != "Open"
	return {"resolved": resolved,
		"message": _("Synced: issue resolved") if resolved else _("Still failing: {0}").format(
			frappe.db.get_value(DOCTYPE, name, "message"))}


def _retry_pull(issue):
	from quickbooks_connector.pull import context as pull_context
	from quickbooks_connector.pull import documents as pull_docs
	from quickbooks_connector.pull import run as pull_run
	from quickbooks_connector.pull import specs as pull_specs
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings
	from quickbooks_connector.core.constants import MINOR_VERSION

	if issue.qbo_entity == "Employee":
		from quickbooks_connector.masters import employee_pull

		return employee_pull.retry(issue)
	ctx = pull_context.PullContext(QuickBooksAPI(), get_settings())
	master = dict(pull_specs.MASTER_PULL).get(issue.qbo_entity)
	if master:
		record = ctx.api.make_request(f"{issue.qbo_entity.lower()}/{issue.qbo_id}",
			params={"minorversion": MINOR_VERSION}).get(issue.qbo_entity)
		frappe.flags.in_quickbooks_pull = True
		try:
			pull_run.pull_master(issue.qbo_entity, record, master)
		finally:
			frappe.flags.in_quickbooks_pull = False
		return
	if issue.qbo_entity in pull_specs.BANK_ENTITIES:
		return _retry_bank_pull(ctx, issue)
	spec = pull_specs.SPECS.get(issue.qbo_entity)
	if not spec:
		frappe.throw(_("Retry is not available for QuickBooks {0}").format(issue.qbo_entity))
	frappe.flags.in_quickbooks_pull = True
	try:
		if issue.operation == "Delete" and spec.entity == "JournalEntry":
			from quickbooks_connector.journals import pull as qb_journal_pull

			record = {"Id": issue.qbo_id, "DocNumber": issue.qbo_doc_number}
			ctx.run_in_savepoint(spec.entity, record, lambda: qb_journal_pull.cancel_deleted(ctx, record), operation="Delete")
			return
		if issue.operation in ("Delete", "Void") and spec.entity in pull_specs.PAYMENT_ENTITIES:
			record = {"Id": issue.qbo_id, "DocNumber": issue.qbo_doc_number}
			pull_run._cancel_deleted_payment(ctx, spec.entity, record)  # Payment Entry and credit entries
			if not frappe.db.get_value(DOCTYPE, {"name": issue.name, "resolution": "Open"}) or ctx.failed:
				return
			resolve("Pull", entity=spec.entity, qbo_id=issue.qbo_id, note=_("Nothing left to cancel."))
			return
		if issue.operation in ("Delete", "Void"):
			linked = pull_docs.linked_doc(spec, issue.qbo_id)
			record = {"Id": issue.qbo_id, "DocNumber": issue.qbo_doc_number}
			if linked and linked.docstatus == 1:
				ctx.run_in_savepoint(spec.entity, record, lambda: ctx.cancel_linked(spec, linked.name, record,
					"Deleted" if issue.operation == "Delete" else "Voided"), operation=issue.operation)
			else:
				resolve("Pull", entity=spec.entity, qbo_id=issue.qbo_id, note=_("Nothing left to cancel."))
			return
		record = ctx.api.make_request(f"{spec.entity.lower()}/{issue.qbo_id}",
			params={"minorversion": MINOR_VERSION}).get(spec.entity)
		ctx.process(spec.entity, record)
	finally:
		frappe.flags.in_quickbooks_pull = False


def _retry_bank_pull(ctx, issue):
	"""
	Retry the pull of a Deposit, Transfer or CreditCardPayment: pull it again,
	or cancel its document when QuickBooks deleted it.

	Parameters:
		ctx (PullContext, required): A pull context.
		issue (Document, required): The Sync Issue.

	Returns:
		None
	"""
	from quickbooks_connector.journals import bank_journals as qb_bank_journals
	from quickbooks_connector.pull import fetch as pull_fetch

	entity = issue.qbo_entity
	record = None if issue.operation in ("Delete", "Void") else pull_fetch.fetch_one(ctx.api, entity, issue.qbo_id)
	frappe.flags.in_quickbooks_pull = True
	try:
		if record:
			ctx.process(entity, record)
			return
		gone = {"Id": issue.qbo_id, "DocNumber": issue.qbo_doc_number}
		cancelled = []
		ctx.run_in_savepoint(entity, gone, lambda: cancelled.append(qb_bank_journals.cancel_deleted(ctx, entity, gone)),
			operation="Delete")
		if not any(cancelled) and not ctx.failed:
			resolve("Pull", entity=entity, qbo_id=issue.qbo_id, note=_("Nothing left to cancel."))
	finally:
		frappe.flags.in_quickbooks_pull = False


def _retry_push(issue):
	from quickbooks_connector.sales import invoice_hooks as qb_invoice_hooks
	from quickbooks_connector.purchases import invoice_hooks as qb_purchase_hooks
	from quickbooks_connector.purchases import bill_push as bill_push
	from quickbooks_connector.purchases import manual as purchase_manual
	from quickbooks_connector.sales import invoice_push as invoice_push
	from quickbooks_connector.sales import manual as sales_manual

	if not (issue.reference_doctype and issue.reference_name):
		frappe.throw(_("The issue has no ERPNext document to push"))
	doc = frappe.get_doc(issue.reference_doctype, issue.reference_name)
	doctype = doc.doctype
	if doctype == "Payment Entry":
		from quickbooks_connector.payments import push as qb_payment_push

		if doc.docstatus == 2:
			qb_payment_push.remove_from_quickbooks(doc)
		else:
			qb_payment_push.push(doc.name)
		return
	if doctype == "Journal Entry":
		from quickbooks_connector.journals import push as qb_journal_push

		if doc.docstatus == 2:
			qb_journal_push.remove_from_quickbooks(doc)
		else:
			qb_journal_push.push(doc.name)
		return
	if doctype == "Purchase Order":
		from quickbooks_connector.purchases import order_push as qb_purchase_order_push

		if doc.docstatus == 2:
			qb_purchase_order_push.remove_from_quickbooks(doc)
		elif issue.operation == "status":
			qb_purchase_order_push.sync_status(doc.name)
			resolve("Push", reference_doctype=doctype, reference_name=doc.name)
		else:
			qb_purchase_order_push.push(doc.name)
		return
	if doctype == "Employee":
		from quickbooks_connector.masters import employee_push

		employee_push.push_by_name(doc.name)
		return
	if doctype in ("Supplier", "Item", "Customer") and doc.get("quickbooks_id"):
		from quickbooks_connector.masters import push as qb_master_push

		qb_master_push.repush(doc)
	elif doc.docstatus == 2:
		tracked_cancel(doc)
	elif doc.docstatus != 1:
		frappe.throw(_("{0} {1} is not submitted").format(doctype, doc.name))
	elif doc.get("amended_from") and (not doc.get("quickbooks_id") or copied_link(doc)):
		(qb_invoice_hooks.sync_amended_sales_invoice if doctype == "Sales Invoice"
			else qb_purchase_hooks.sync_amended_purchase_invoice)(doc)
	elif doctype == "Sales Invoice":
		(sales_manual.manual_create_credit_memo if doc.is_return else invoice_push.push_sales_invoice_to_quickbooks)(doc.name)
	elif doctype == "Purchase Invoice":
		(purchase_manual.manual_create_vendor_credit if doc.is_return else bill_push.push_purchase_invoice_to_quickbooks)(doc.name)
	else:
		frappe.throw(_("Retry is not available for {0}").format(doctype))


def copied_link(doc):
	"""True when an amended Purchase Invoice or credit note still carries the
	QuickBooks id of its cancelled original, whose record was deleted on
	cancel (amendments made before the amend fix of 1 Dec 2026 copied it).
	Sales Invoice amendments legitimately keep the voided invoice's id."""
	if not doc.get("amended_from") or not doc.get("quickbooks_id"):
		return False
	if doc.doctype == "Sales Invoice" and not doc.get("is_return"):
		return False
	original = frappe.db.get_value(doc.doctype, doc.amended_from, ["quickbooks_id", "quickbooks_sync_status"], as_dict=True)
	return bool(original and str(original.quickbooks_id) == str(doc.quickbooks_id)
		and original.quickbooks_sync_status == "Deleted")


def tracked_cancel(doc):
	"""Remove the cancelled document's QuickBooks record again."""
	from quickbooks_connector.core.cancel import on_cancel_remove_from_qb

	on_cancel_remove_from_qb(doc)


# ------------------------------------------------------------- links


@frappe.whitelist()
def quickbooks_url(name):
	from quickbooks_connector.core.settings import get_settings

	issue = frappe.get_doc(DOCTYPE, name)
	base = "https://app.sandbox.qbo.intuit.com/app" if get_settings().environment == "Sandbox" else "https://app.qbo.intuit.com/app"
	pages = {"Invoice": "invoice?txnId=", "CreditMemo": "creditmemo?txnId=", "Bill": "bill?txnId=",
		"VendorCredit": "vendorcredit?txnId=", "Payment": "recvpayment?txnId=", "BillPayment": "billpayment?txnId=", "JournalEntry": "journal?txnId=",
		"Customer": "customerdetail?nameId=", "Vendor": "vendordetail?nameId="}
	page = pages.get(issue.qbo_entity)
	return f"{base}/{page}{issue.qbo_id}" if page and issue.qbo_id else f"{base}/homepage"


# ------------------------------------------------------------- dashboard


@frappe.whitelist()
def get_dashboard_data():
	"""Everything the QuickBooks Sync Dashboard page shows."""
	frappe.only_for(("System Manager", "Accounts Manager"))
	from quickbooks_connector.core.settings import get_settings

	settings = get_settings()
	open_filter = {"resolution": "Open"}

	def grouped(field):
		rows = frappe.get_all(DOCTYPE, filters=open_filter, fields=[field, "count(name) as count"], group_by=field)
		return {(r.get(field) or "-"): r["count"] for r in rows}

	issues = frappe.get_all(DOCTYPE, filters=open_filter, order_by="last_seen desc", limit=50, fields=[
		"name", "status", "error_type", "direction", "operation", "qbo_entity", "qbo_id", "qbo_doc_number",
		"reference_doctype", "reference_name", "message", "attempts", "next_retry_at", "last_seen"])
	since = add_to_date(now_datetime(), hours=-24)
	links = frappe.get_all("QuickBooks Entity Map", fields=["qbo_entity", "origin", "count(name) as count"],
		filters={"status": "Linked"}, group_by="qbo_entity, origin")
	return {
		"open_total": frappe.db.count(DOCTYPE, open_filter),
		"by_status": grouped("status"),
		"by_type": grouped("error_type"),
		"by_entity": grouped("qbo_entity"),
		"by_direction": grouped("direction"),
		"resolved_24h": frappe.db.count(DOCTYPE, {"resolution": "Resolved", "resolved_on": [">=", since]}),
		"issues": issues,
		"links": links,
		"settings": {
			"connected": bool(settings.is_connected),
			"company": settings.company,
			"environment": settings.environment,
			"last_pull_at": settings.get("last_pull_at"),
			"enable_auto_pull": cint(settings.get("enable_auto_pull")),
			"auto_retry_failed": cint(settings.get("auto_retry_failed") if settings.get("auto_retry_failed") is not None else 1),
			"token_expiry": settings.get("token_expiry"),
			"settings_name": settings.name,
		},
		"next_retry_at": frappe.db.get_value(DOCTYPE, {"resolution": "Open", "next_retry_at": ["is", "set"]},
			"min(next_retry_at)"),
	}
