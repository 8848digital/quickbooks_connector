"""Journal Entry and Unreconcile Payment events -> QuickBooks.

- Journal Entry on_submit: queue the push (after commit) when "Auto Push
  Journal Entry on Submit" is on, for an amendment of a Journal Entry that is
  in QuickBooks, and for a credit / debit note allocation (Payment
  Reconciliation) whose note and invoice are both in QuickBooks already.
- Journal Entry on_cancel: remove its links, then its JournalEntry.
- Unreconcile Payment on_submit: ERPNext changes the references with SQL (no
  save, so no other hook runs). Re-push each Payment Entry or Journal Entry
  whose allocations changed.

Nothing runs while the QuickBooks pull writes (loop guard), and nothing blocks
the ERPNext action: failures become Sync Issues.
"""

import frappe
from frappe.utils import cint

from quickbooks_connector.core.settings import get_settings
from quickbooks_connector.core.doc_hooks import pull_in_progress

DOCTYPE = "Journal Entry"
JOB = "quickbooks_connector.journals.hooks.push_in_background"


def on_journal_entry_submit(doc, method=None):
	"""
	Queue the QuickBooks push of a submitted Journal Entry when it should go.

	Parameters:
		doc (Document, required): The Journal Entry.
		method (str, optional): Hook event name.

	Returns:
		None
	"""
	if pull_in_progress(doc) or doc.get("quickbooks_entity"):
		return
	settings = get_settings()
	if not settings.is_connected or doc.company != settings.company:
		return
	if __should_push(doc, settings):
		__queue(doc.name)


def on_journal_entry_cancel(doc, method=None):
	"""
	Remove the Journal Entry's QuickBooks records. Never blocks the cancel.

	Parameters:
		doc (Document, required): The Journal Entry.
		method (str, optional): Hook event name.

	Returns:
		None
	"""
	if pull_in_progress(doc):
		return
	try:
		if not get_settings().is_connected:
			return
		from quickbooks_connector.journals import push as qb_journal_push

		qb_journal_push.remove_from_quickbooks(doc)
	except Exception as e:
		frappe.clear_messages()
		frappe.log_error("QB Journal Entry Cancel Error", f"{doc.name}: {e}")


def on_unreconcile_submit(doc, method=None):
	"""
	Unreconcile Payment submitted: re-push the voucher whose allocations it
	removed (a Payment Entry, or a Journal Entry such as a credit note
	allocation), when that voucher is in QuickBooks.

	Parameters:
		doc (Document, required): The Unreconcile Payment.
		method (str, optional): Hook event name.

	Returns:
		None
	"""
	if pull_in_progress(doc):
		return
	settings = get_settings()
	if not settings.is_connected or doc.company != settings.company:
		return
	from quickbooks_connector.core import entity_map as qb_entity_map

	if not qb_entity_map.rows_for_document(doc.voucher_type, doc.voucher_no):
		return  # never sent: nothing in QuickBooks to change
	if doc.voucher_type == "Payment Entry":
		from quickbooks_connector.payments import hooks as qb_payment_hooks

		qb_payment_hooks.on_payment_entry_update_after_submit(frappe.get_doc("Payment Entry", doc.voucher_no))
	elif doc.voucher_type == DOCTYPE:
		__queue(doc.voucher_no)


def push_in_background(journal_entry):
	"""
	Job queued after commit: push the Journal Entry. A failure keeps the Error
	status (the rollback would drop it) and its Sync Issue.

	Parameters:
		journal_entry (str, required): Journal Entry name.

	Returns:
		None
	"""
	from quickbooks_connector.core import push_lock as qb_push_lock
	from quickbooks_connector.journals import push as qb_journal_push

	try:
		qb_journal_push.push(journal_entry)
	except qb_push_lock.PushBusy:
		frappe.db.rollback()
		qb_push_lock.enqueue_now(DOCTYPE, journal_entry, JOB, {"journal_entry": journal_entry})
		return
	except Exception as e:
		frappe.db.rollback()
		frappe.clear_messages()
		frappe.db.set_value(DOCTYPE, journal_entry, {"quickbooks_sync_status": "Error",
			"quickbooks_sync_error": str(e)[:1000]}, update_modified=False)
	frappe.db.commit()


@frappe.whitelist()
def push_journal_entry(journal_entry):
	"""
	Button "QuickBooks > Push to QuickBooks" on a submitted Journal Entry.

	Endpoint: /api/method/quickbooks_connector.journals.hooks.push_journal_entry (POST)

	Parameters:
		journal_entry (str, required): Journal Entry name.

	Returns:
		dict: success (bool), and status / entity / qb_id / message, or error.
	"""
	from quickbooks_connector.journals import push as qb_journal_push

	frappe.only_for(("System Manager", "Accounts Manager"))
	frappe.has_permission(DOCTYPE, "submit", journal_entry, throw=True)
	try:
		result = qb_journal_push.push(journal_entry)
	except Exception as e:
		frappe.clear_messages()
		return {"success": False, "error": str(e)}
	return {"success": result.get("status") != "skipped", **result}


def __should_push(doc, settings):
	"""
	Whether a submitted Journal Entry goes to QuickBooks without a click.

	Parameters:
		doc (Document, required): The Journal Entry.
		settings (Document, required): Quickbooks Setting.

	Returns:
		bool: True to queue the push.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.journals import push as qb_journal_push

	if qb_journal_push.is_reconciliation_entry(doc):
		return cint(settings.get("auto_push_journal_entry")) or __notes_in_quickbooks(doc)
	if doc.get("amended_from") and qb_entity_map.rows_for_document(DOCTYPE, doc.amended_from, status=None):
		return True
	return bool(cint(settings.get("auto_push_journal_entry")))


def __notes_in_quickbooks(doc):
	"""
	Whether every invoice / note a credit note allocation references is in
	QuickBooks already (then the allocation is mirrored there, like a
	Payment Entry re-allocation).

	Parameters:
		doc (Document, required): The Journal Entry.

	Returns:
		bool: True when all are in QuickBooks.
	"""
	refs = [(row.reference_type, row.reference_name) for row in doc.accounts
		if row.reference_type in ("Sales Invoice", "Purchase Invoice") and row.reference_name]
	return bool(refs) and all(frappe.db.get_value(doctype, name, "quickbooks_id") for doctype, name in refs)


def __queue(name):
	"""
	Mark the Journal Entry Pending and push it in the background after commit.

	Parameters:
		name (str, required): Journal Entry name.

	Returns:
		None
	"""
	from quickbooks_connector.core import push_lock as qb_push_lock

	frappe.db.set_value(DOCTYPE, name, "quickbooks_sync_status", "Pending", update_modified=False)
	qb_push_lock.queue(DOCTYPE, name, JOB, journal_entry=name)
