# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Purchase Order events -> QuickBooks PurchaseOrder.

- on_submit: queue the push (after commit) when "Auto Push Purchase Order on
  Submit" is on, and always for an amendment of a Purchase Order that is in
  QuickBooks.
- on_cancel: close or delete the QuickBooks PO (qb_purchase_order_push).
- on_change: ERPNext changes a PO's status without a save (Close, Re-open,
  billed by a Purchase Invoice). When the QuickBooks status should change,
  queue a status update.
- A Purchase Invoice made from a PO was pushed or cancelled: queue the PO's
  status / note update, so QuickBooks names the right bills.

Nothing runs while the QuickBooks pull writes (loop guard), and nothing blocks
the ERPNext action: failures become Sync Issues.
"""

import json

import frappe
from frappe import _
from frappe.utils import cint

from quickbooks_connector.core.settings import get_settings
from quickbooks_connector.core.doc_hooks import pull_in_progress

DOCTYPE = "Purchase Order"
PUSH_JOB = "quickbooks_connector.purchases.order_hooks.push_in_background"
STATUS_JOB = "quickbooks_connector.purchases.order_hooks.sync_status_in_background"
PUSH_ROLES = ("System Manager", "Accounts Manager", "Purchase Manager")
BULK_LIMIT = 1000


def on_purchase_order_submit(doc, method=None):
	"""
	Queue the QuickBooks push of a submitted Purchase Order when it should go.

	Parameters:
		doc (Document, required): The Purchase Order.
		method (str, optional): Hook event name.

	Returns:
		None
	"""
	if pull_in_progress(doc):
		return
	settings = get_settings()
	if not settings.is_connected or doc.company != settings.company:
		return
	if should_push(doc, settings):
		queue_push(doc.name)


def on_purchase_order_cancel(doc, method=None):
	"""
	Close or delete the Purchase Order's QuickBooks PO. Never blocks the cancel.

	Parameters:
		doc (Document, required): The Purchase Order.
		method (str, optional): Hook event name.

	Returns:
		None
	"""
	if pull_in_progress(doc) or not doc.get("quickbooks_id"):
		return
	try:
		if not get_settings().is_connected:
			return
		from quickbooks_connector.purchases import order_push as qb_purchase_order_push

		qb_purchase_order_push.remove_from_quickbooks(doc)
	except Exception as e:
		frappe.clear_messages()
		frappe.log_error("QB Purchase Order Cancel Error", f"{doc.name}: {e}")


def on_purchase_order_change(doc, method=None):
	"""
	A submitted Purchase Order's status changed without a save (Close,
	Re-open, billed or unbilled by a Purchase Invoice): queue the QuickBooks
	status update when the QuickBooks status should change.

	Parameters:
		doc (Document, required): The Purchase Order.
		method (str, optional): Hook event name.

	Returns:
		None
	"""
	if pull_in_progress(doc) or doc.docstatus != 1 or not doc.get("quickbooks_id"):
		return
	from quickbooks_connector.purchases import order_push as qb_purchase_order_push

	# compared with the status last sent, not with the document before: ERPNext
	# writes per_billed with SQL before it loads the PO and sets its status
	if qb_purchase_order_push.wanted_status(doc) == doc.get("quickbooks_po_status"):
		return
	if get_settings().is_connected:
		queue_status(doc.name)


def after_invoice_change(pi):
	"""
	A Purchase Invoice was pushed or cancelled: queue the status / note update
	of each Purchase Order it was made from that is in QuickBooks, so the
	note names the right bills. Never raises.

	Parameters:
		pi (Document, required): The Purchase Invoice.

	Returns:
		None
	"""
	try:
		from quickbooks_connector.purchases import order_push as qb_purchase_order_push

		for name in qb_purchase_order_push.pos_of_invoice(pi):
			if frappe.db.get_value(DOCTYPE, name, "quickbooks_id"):
				queue_status(name)
	except Exception as e:
		frappe.log_error("QB Purchase Order Note Error", f"{pi.name}: {e}")


def push_in_background(purchase_order):
	"""
	Job queued after commit: push the Purchase Order. A failure keeps the
	Error status (the rollback would drop it) and its Sync Issue.

	Parameters:
		purchase_order (str, required): Purchase Order name.

	Returns:
		None
	"""
	from quickbooks_connector.core import push_lock as qb_push_lock
	from quickbooks_connector.purchases import order_push as qb_purchase_order_push

	try:
		qb_purchase_order_push.push(purchase_order)
	except qb_push_lock.PushBusy:
		frappe.db.rollback()
		qb_push_lock.enqueue_now(DOCTYPE, purchase_order, PUSH_JOB, {"purchase_order": purchase_order})
		return
	except Exception as e:
		frappe.db.rollback()
		frappe.clear_messages()
		frappe.db.set_value(DOCTYPE, purchase_order, {"quickbooks_sync_status": "Error",
			"quickbooks_sync_error": str(e)[:1000]}, update_modified=False)
	frappe.db.commit()


def sync_status_in_background(purchase_order):
	"""
	Job queued after commit: update the QuickBooks PO's status and note. A
	failure opens a Sync Issue.

	Parameters:
		purchase_order (str, required): Purchase Order name.

	Returns:
		None
	"""
	from quickbooks_connector.core import issues as qb_issues
	from quickbooks_connector.core import push_lock as qb_push_lock
	from quickbooks_connector.purchases import order_push as qb_purchase_order_push
	from quickbooks_connector.tax import totals as qb_totals

	try:
		qb_purchase_order_push.sync_status(purchase_order)
		qb_totals.forget_pushed()  # the lines were not sent again: nothing to compare
	except qb_push_lock.PushBusy:
		frappe.db.rollback()
		qb_push_lock.enqueue_now(f"{DOCTYPE} status", purchase_order, STATUS_JOB, {"purchase_order": purchase_order})
		return
	except Exception as e:
		frappe.db.rollback()
		frappe.clear_messages()
		qb_totals.forget_pushed()
		qb_issues.record_failure("Push", _("Could not update the status of QuickBooks PurchaseOrder: {0}").format(e),
			entity="PurchaseOrder", qbo_id=frappe.db.get_value(DOCTYPE, purchase_order, "quickbooks_id"),
			reference_doctype=DOCTYPE, reference_name=purchase_order, operation="status",
			details={"error": str(e), "traceback": frappe.get_traceback()})
	frappe.db.commit()


@frappe.whitelist()
def push_purchase_order(purchase_order):
	"""
	Button "QuickBooks > Push to QuickBooks" on a submitted Purchase Order.

	Endpoint: /api/method/quickbooks_connector.purchases.order_hooks.push_purchase_order (POST)

	Parameters:
		purchase_order (str, required): Purchase Order name.

	Returns:
		dict: success (bool), and status / entity / qb_id / message, or error.
	"""
	from quickbooks_connector.purchases import order_push as qb_purchase_order_push

	frappe.only_for(PUSH_ROLES)
	frappe.has_permission(DOCTYPE, "submit", purchase_order, throw=True)
	try:
		result = qb_purchase_order_push.push(purchase_order)
	except Exception as e:
		frappe.clear_messages()
		return {"success": False, "error": str(e)}
	return {"success": result.get("status") != "skipped", **result}


@frappe.whitelist()
def bulk_push_purchase_orders(purchase_orders=None):
	"""
	List action "Push to QuickBooks": push the given submitted Purchase
	Orders, or every one not in QuickBooks yet. Each is committed on its own.

	Endpoint: /api/method/quickbooks_connector.purchases.order_hooks.bulk_push_purchase_orders (POST)

	Parameters:
		purchase_orders (list | str, optional): Names (a list or JSON list).

	Returns:
		dict: success, synced, skipped, failed, and errors (name: message).
	"""
	from quickbooks_connector.purchases import order_push as qb_purchase_order_push

	frappe.only_for(PUSH_ROLES)
	settings = get_settings()
	if not settings.is_connected:
		return {"success": False, "error": _("Not connected to QuickBooks")}
	names = parse_names(purchase_orders) or unsynced(settings)
	counts = {"success": True, "synced": 0, "skipped": 0, "failed": 0, "errors": {}}
	for name in names:
		try:
			frappe.has_permission(DOCTYPE, "submit", name, throw=True)
			result = qb_purchase_order_push.push(name)
			counts["skipped" if result.get("status") == "skipped" else "synced"] += 1
			frappe.db.commit()
		except Exception as e:
			frappe.db.rollback()
			frappe.clear_messages()
			counts["failed"] += 1
			counts["errors"][name] = str(e)[:300]
			frappe.db.set_value(DOCTYPE, name, {"quickbooks_sync_status": "Error",
				"quickbooks_sync_error": str(e)[:1000]}, update_modified=False)
			frappe.db.commit()
	return counts


def parse_names(value):
	"""
	Purchase Order names from the list action: a list, a JSON list or one name.

	Parameters:
		value (list | str, optional): The names.

	Returns:
		list: The names, without repeats.
	"""
	if not value:
		return []
	if isinstance(value, str):
		try:
			value = json.loads(value)
		except ValueError:
			value = [value]
	return list(dict.fromkeys(str(v) for v in value if v))


def unsynced(settings):
	"""
	Submitted Purchase Orders of the linked company that are not in
	QuickBooks yet.

	Parameters:
		settings (Document, required): Quickbooks Setting.

	Returns:
		list: Purchase Order names, oldest first.
	"""
	return frappe.get_all(DOCTYPE, filters={"docstatus": 1, "company": settings.company,
		"quickbooks_id": ["is", "not set"]}, pluck="name", order_by="creation asc", limit=BULK_LIMIT)


def should_push(doc, settings):
	"""
	Whether a submitted Purchase Order goes to QuickBooks without a click.

	Parameters:
		doc (Document, required): The Purchase Order.
		settings (Document, required): Quickbooks Setting.

	Returns:
		bool: True to queue the push.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	if doc.get("amended_from") and qb_entity_map.rows_for_document(DOCTYPE, doc.amended_from, status=None):
		return True  # the amendment updates the original's QuickBooks PO
	return bool(cint(settings.get("auto_push_purchase_order")))


def queue_push(name):
	"""
	Mark the Purchase Order Pending and push it in the background after commit.

	Parameters:
		name (str, required): Purchase Order name.

	Returns:
		None
	"""
	from quickbooks_connector.core import push_lock as qb_push_lock

	frappe.db.set_value(DOCTYPE, name, "quickbooks_sync_status", "Pending", update_modified=False)
	qb_push_lock.queue(DOCTYPE, name, PUSH_JOB, purchase_order=name)


def queue_status(name):
	"""
	Update the QuickBooks PO's status and note in the background after commit.

	Parameters:
		name (str, required): Purchase Order name.

	Returns:
		None
	"""
	from quickbooks_connector.core import push_lock as qb_push_lock

	qb_push_lock.queue(f"{DOCTYPE} status", name, STATUS_JOB, purchase_order=name)
