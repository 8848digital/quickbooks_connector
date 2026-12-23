"""Payment Entry document events → QuickBooks.

- on_submit: queue the push (after commit) when "Auto Push Payment Entry on
  Submit" is on, or always for an amendment of a Payment Entry that is in
  QuickBooks (the cancel already took the original out).
- on_update_after_submit: allocations changed (reconciliation, advances
  allocated on an invoice): queue the allocation update.
- on_cancel: remove its QuickBooks records (qb_payment_push.remove_from_quickbooks):
  a customer Payment is set to $0, BillPayments and journal entries are
  deleted. This is also the only way ERPNext voids a QuickBooks payment.

Nothing here runs while the QuickBooks pull writes (loop guard), and nothing
blocks the ERPNext action: failures become Sync Issues.
"""

import frappe
from frappe.utils import cint, getdate

from quickbooks_connector.core.settings import get_settings
from quickbooks_connector.core.doc_hooks import pull_in_progress

JOB = "quickbooks_connector.payments.push.push_in_background"


def on_payment_entry_submit(doc, method=None):
	if pull_in_progress(doc):
		return
	settings = get_settings()
	if not settings.is_connected or doc.company != settings.company:
		return
	from quickbooks_connector.payments import push as qb_payment_push

	amendment = bool(doc.get("amended_from") and qb_payment_push.main_row(doc.amended_from))
	if not amendment:
		if not cint(settings.get("auto_push_payment_entry")):
			return
		start = settings.get("sync_start_date")
		if start and getdate(doc.posting_date) < getdate(start):
			return
	_queue(doc)


def on_payment_entry_update_after_submit(doc, method=None):
	"""Reconciliation / advance allocation saved the submitted Payment Entry."""
	if pull_in_progress(doc) or doc.docstatus != 1:
		return
	settings = get_settings()
	if not settings.is_connected or doc.company != settings.company:
		return
	from quickbooks_connector.payments import push as qb_payment_push

	if qb_payment_push.main_row(doc.name) or cint(settings.get("auto_push_payment_entry")):
		_queue(doc)


def _queue(doc):
	"""
	Mark the Payment Entry Pending and push it in the background after commit
	(never dropped while an older push job runs: qb_push_lock.queue).

	Parameters:
		doc (Document, required): The Payment Entry.

	Returns:
		None
	"""
	from quickbooks_connector.core import push_lock as qb_push_lock

	frappe.db.set_value("Payment Entry", doc.name, "quickbooks_sync_status", "Pending", update_modified=False)
	qb_push_lock.queue("Payment Entry", doc.name, JOB, payment_entry=doc.name)


def on_payment_entry_cancel(doc, method=None):
	"""Remove the Payment Entry's QuickBooks records. Never blocks the cancel."""
	if pull_in_progress(doc):
		return
	try:
		settings = get_settings()
		if not settings.is_connected:
			return
		from quickbooks_connector.payments import push as qb_payment_push

		qb_payment_push.remove_from_quickbooks(doc)
	except Exception as e:
		frappe.clear_messages()
		frappe.log_error("QB Payment Void Error", f"{doc.name}: {str(e)}")
