# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""ERPNext Purchase Order -> QuickBooks PurchaseOrder (push, one way).

| ERPNext Purchase Order                 | QuickBooks PurchaseOrder                          |
|----------------------------------------|---------------------------------------------------|
| supplier                               | VendorRef (created in QuickBooks when missing)    |
| items: item, description, qty, rate    | item lines; account lines for items QuickBooks     |
|                                        | can't buy (as on a Bill)                           |
| taxes, charges, rounding (US)          | as on a Bill (qb_tax, qb_totals)                   |
| transaction_date / schedule_date       | TxnDate / DueDate (expected date)                  |
| shipping address                       | ShipAddr                                           |
| terms (plain text)                     | Memo (printed on the PO)                           |
| name, bills made from it               | DocNumber; PrivateNote names the bills             |
| currency, conversion_rate              | CurrencyRef, ExchangeRate                          |
| cost centers / location                | line ClassRef / DepartmentRef (setting)            |
| Closed, or fully billed (per_billed)   | POStatus Closed; else Open                         |

The QuickBooks API does not accept a link from a Bill to a PurchaseOrder
(sandbox, 22 Dec 2026, issue #74): a Bill line with LinkedTxn to a PO is
dropped or refused. So the connector closes the QuickBooks PO when ERPNext
shows it fully billed, and writes the invoices and their QuickBooks bills
into its PrivateNote.

Cancel: the PO is closed in QuickBooks while bills made from it are still
there, else deleted. Amend: the same QuickBooks PO is updated while it still
exists, else a new one is created. Edits made in QuickBooks are not pulled:
the next push from ERPNext overwrites them. POs made in QuickBooks are not
imported.
"""

import re

import frappe
from frappe import _
from frappe.utils import flt, getdate, now_datetime, strip_html

from quickbooks_connector.core import entity_map as qb_entity_map
from quickbooks_connector.core import issues as qb_issues
from quickbooks_connector.core import push_registry as qb_push_registry
from quickbooks_connector.core import refs as qb_refs
from quickbooks_connector.core.constants import MINOR_VERSION

DOCTYPE = "Purchase Order"
ENTITY = "PurchaseOrder"
PARAMS = {"minorversion": MINOR_VERSION}
NOTE_LIMIT = 4000
MEMO_LIMIT = 1000
# QuickBooks refusals that mean the company can't use purchase orders
PLAN_HINTS = ("feature", "subscription", "not enabled", "not available", "upgrade", "not supported")


class PurchaseOrdersNotAvailable(frappe.ValidationError):
	"""QuickBooks refused the purchase order: the plan or setting lacks them."""


@qb_issues.track_push(DOCTYPE)
def push(purchase_order, api=None):
	"""
	Send a submitted Purchase Order to QuickBooks, or bring its PO up to date.

	Parameters:
		purchase_order (str | Document, required): The Purchase Order or its name.
		api (QuickBooksAPI, optional): QuickBooks client.

	Returns:
		dict: status ("synced" / "skipped"), entity, qb_id and message.
	"""
	from quickbooks_connector.core import push_lock as qb_push_lock
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings

	name = purchase_order if isinstance(purchase_order, str) else purchase_order.name
	qb_push_lock.hold(DOCTYPE, name)  # one push per document: a second one waits, then updates
	po = frappe.get_doc(DOCTYPE, name) if isinstance(purchase_order, str) else purchase_order
	settings = get_settings()
	if not settings.is_connected:
		frappe.throw(_("Not connected to QuickBooks"))
	if po.docstatus != 1:
		frappe.throw(_("Purchase Order {0} is not submitted").format(po.name))
	skip = skip_reason(po, settings)
	if skip:
		mark(po, "Skipped", skip)
		return {"status": "skipped", "message": skip}

	api = api or QuickBooksAPI()
	try:
		existing = existing_record(po, api)
		payload = build_payload(po, api, settings)
		if existing:
			payload.update({"Id": str(existing["Id"]), "SyncToken": str(existing["SyncToken"])})
		saved = post(api, payload, po.name)
		remember(po, saved)
	except Exception as e:
		mark(po, "Error", str(e)[:1000])
		raise
	mark(po, "Synced", "")
	what = _("updated") if existing else _("created")
	message = _("QuickBooks PurchaseOrder {0} {1} ({2})").format(saved["Id"], what, saved.get("POStatus") or "Open")
	po.add_comment("Comment", message)
	log(f"ERPNext Purchase Order -> QuickBooks PurchaseOrder {what}", po, saved)
	return {"status": "synced", "entity": ENTITY, "qb_id": str(saved["Id"]), "message": message}


def build_payload(po, api, settings):
	"""
	The QuickBooks PurchaseOrder for a Purchase Order: the lines, tax,
	charges and currency of a Bill, plus the dates, ship-to, memo, status and
	the note that names the bills made from it.

	Parameters:
		po (Document, required): The Purchase Order.
		api (QuickBooksAPI, required): QuickBooks client.
		settings (Document, required): Quickbooks Setting.

	Returns:
		dict: The payload (without Id / SyncToken).
	"""
	from quickbooks_connector.core import currency as qb_currency
	from quickbooks_connector.masters import classes as qb_classes
	from quickbooks_connector.masters import ensure as qb_masters
	from quickbooks_connector.tax import payloads as qb_tax
	from quickbooks_connector.tax import totals as qb_totals
	from quickbooks_connector.purchases.bill_lines import _purchase_row_line, get_qb_expense_account_id

	qb_masters.ensure_purchase_masters(po, api)
	vendor_id = frappe.db.get_value("Supplier", po.supplier, "quickbooks_id")
	if not vendor_id:
		frappe.throw(_("Supplier {0} is not in QuickBooks. Sync suppliers first, or turn on Create missing masters "
			"in QuickBooks (missing mapping)").format(po.supplier))
	account_id = get_qb_expense_account_id(settings)
	if not account_id:
		frappe.throw(_("No expense account is linked to QuickBooks. Run Quickbooks Setting > Sync Accounts first "
			"(missing mapping)"))
	classes = qb_classes.state(settings, api)
	tax_code = qb_tax.expense_line_tax_code(po, settings)
	lines = []
	for row in po.items:
		line = _purchase_row_line(row, account_id, tax_code, qb_totals.purchase_amount(row, po, settings),
			f"{row.item_code}: {row.description or row.item_name or ''}", api, settings)
		lines.append(qb_classes.add_line_class(line, row, api, classes))
	if not lines:
		frappe.throw(_("Purchase Order {0} has no items").format(po.name))

	payload = {
		"VendorRef": {"value": str(vendor_id)},
		"TxnDate": str(getdate(po.transaction_date)),
		"DocNumber": qb_refs.doc_number(po.name, ENTITY, DOCTYPE),
		"PrivateNote": private_note(po),
		"POStatus": wanted_status(po),
		"Line": lines,
	}
	if po.get("schedule_date"):
		payload["DueDate"] = str(getdate(po.schedule_date))
	ship_to = ship_addr(po, settings)
	if ship_to:
		payload["ShipAddr"] = ship_to
	memo = memo_text(po)
	if memo:
		payload["Memo"] = memo
	qb_tax.apply_purchase_tax(payload, po, settings, account_id, api=api, classes=classes)
	qb_totals.apply_purchase_charges(payload, po, settings, api, classes)
	qb_totals.apply_purchase_rounding(payload, po, settings, api, classes)
	qb_currency.apply_to_payload(payload, po)
	qb_classes.apply_header(payload, po, ENTITY, api, classes)
	return payload


def wanted_status(po):
	"""
	The POStatus QuickBooks should show: Closed when the Purchase Order is
	closed in ERPNext or fully billed, else Open.

	Example: per_billed 40 -> "Open"; per_billed 100 -> "Closed".

	Parameters:
		po (Document | dict, required): The Purchase Order.

	Returns:
		str: "Open" or "Closed".
	"""
	if po.get("status") == "Closed" or flt(po.get("per_billed")) >= 100:
		return "Closed"
	return "Open"


def bills_of(po_name):
	"""
	The submitted Purchase Invoices made from a Purchase Order, with their
	QuickBooks record.

	Parameters:
		po_name (str, required): The Purchase Order.

	Returns:
		list: frappe._dict rows: name, quickbooks_entity, quickbooks_id.
	"""
	names = frappe.get_all("Purchase Invoice Item", filters={"purchase_order": po_name, "docstatus": 1},
		pluck="parent", distinct=True, order_by="parent asc")
	if not names:
		return []
	return frappe.get_all("Purchase Invoice", filters={"name": ["in", names], "docstatus": 1},
		fields=["name", "quickbooks_entity", "quickbooks_id"], order_by="name asc")


def private_note(po):
	"""
	PrivateNote of the QuickBooks PO: the ERPNext name and the bills made
	from it.

	Example: "ERPNext PUR-ORD-2026-00012. Billed in ERPNext by ACC-PINV-2026-00301
	(QuickBooks Bill 1240), ACC-PINV-2026-00302 (not in QuickBooks yet)."

	Parameters:
		po (Document, required): The Purchase Order.

	Returns:
		str: The note, at most NOTE_LIMIT characters.
	"""
	text = qb_refs.private_note(po.name)
	bills = bills_of(po.name)
	if bills:
		parts = [f"{b.name} ({_('QuickBooks {0} {1}').format(b.quickbooks_entity or 'Bill', b.quickbooks_id)})"
			if b.quickbooks_id else f"{b.name} ({_('not in QuickBooks yet')})" for b in bills]
		text = f"{text}. {_('Billed in ERPNext by')} {', '.join(parts)}."
	if po.get("status") == "Closed":
		text = f"{text} {_('Closed in ERPNext.')}"
	return text[:NOTE_LIMIT]


def memo_text(po):
	"""
	The Memo printed on the QuickBooks PO: the Purchase Order's terms as plain
	text.

	Parameters:
		po (Document, required): The Purchase Order.

	Returns:
		str: The memo, or "" when there are no terms.
	"""
	terms = re.sub(r"\s+", " ", strip_html(po.get("terms") or "")).strip()
	return terms[:MEMO_LIMIT]


def ship_addr(po, settings):
	"""
	QuickBooks ShipAddr from the Purchase Order's shipping address.

	Parameters:
		po (Document, required): The Purchase Order.
		settings (Document, required): Quickbooks Setting.

	Returns:
		dict: The address, {} when there is none.
	"""
	from quickbooks_connector.core import address as qb_address

	name = po.get("shipping_address")
	if not name or not frappe.db.exists("Address", name):
		return {}
	return qb_address.bill_addr(frappe.get_doc("Address", name), settings)


def post(api, payload, name):
	"""
	POST the PurchaseOrder, registered as pushed (the pull never imports it).
	A refusal that means the company has no purchase orders becomes a clear
	error.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		payload (dict, required): The PurchaseOrder.
		name (str, required): The Purchase Order.

	Returns:
		dict: The PurchaseOrder QuickBooks saved.
	"""
	try:
		saved = qb_push_registry.post(api, ENTITY, payload, DOCTYPE, name, PARAMS)
	except Exception as e:
		hint = plan_hint(str(e))
		if hint:
			raise PurchaseOrdersNotAvailable(hint) from e
		raise
	if not saved.get("Id"):
		frappe.throw(_("QuickBooks returned no PurchaseOrder"))
	return saved


def plan_hint(error):
	"""
	The message to show when QuickBooks refused a purchase order because the
	company can't use them (plan or setting), else None.

	Parameters:
		error (str, required): The QuickBooks error.

	Returns:
		str: The message, or None for any other error.
	"""
	text = (error or "").lower()
	about_po = "purchase order" in text or "purchaseorder" in text
	if not any(hint in text for hint in PLAN_HINTS) or not (about_po or "feature" in text or "subscription" in text):
		return None
	return _("QuickBooks refused the purchase order: purchase orders need QuickBooks Online Plus or Advanced, with "
		"Purchase orders turned on (Settings > Account and settings > Expenses). QuickBooks said: {0}").format(error)


def existing_record(po, api):
	"""
	The QuickBooks PurchaseOrder this push updates: its own, or the one of the
	Purchase Order it amends while that still exists in QuickBooks.

	Parameters:
		po (Document, required): The Purchase Order.
		api (QuickBooksAPI, required): QuickBooks client.

	Returns:
		dict: The QuickBooks PurchaseOrder, or None to create one.
	"""
	for name in filter(None, (po.name, po.get("amended_from"))):
		row = qb_entity_map.for_document(DOCTYPE, name)
		if row and row.qbo_entity == ENTITY and row.status in ("Linked", "Cancelled"):
			found = api.make_request(f"purchaseorder/{row.qbo_id}", params=PARAMS, missing_ok=True).get(ENTITY)
			if found:
				return found
	return None


def remember(po, saved):
	"""
	Store the QuickBooks PurchaseOrder on the Purchase Order and in the Entity
	Map.

	Parameters:
		po (Document, required): The Purchase Order.
		saved (dict, required): The PurchaseOrder QuickBooks returned.

	Returns:
		None
	"""
	values = {"quickbooks_id": str(saved["Id"]), "quickbooks_entity": ENTITY,
		"quickbooks_sync_token": str(saved.get("SyncToken") or ""), "quickbooks_doc_number": saved.get("DocNumber"),
		"quickbooks_po_status": saved.get("POStatus") or "Open", "quickbooks_last_sync": now_datetime()}
	frappe.db.set_value(DOCTYPE, po.name, values, update_modified=False)
	for key, value in values.items():
		po.set(key, value)
	qb_entity_map.record(DOCTYPE, po.name, ENTITY, saved, "Push", origin="ERPNext", role="Main")


def skip_reason(po, settings):
	"""
	Why this Purchase Order is not sent, or None to send it.

	Parameters:
		po (Document, required): The Purchase Order.
		settings (Document, required): Quickbooks Setting.

	Returns:
		str: The reason, or None.
	"""
	if po.company != settings.company:
		return _("{0} belongs to company {1}; QuickBooks is linked to {2}").format(po.name, po.company, settings.company)
	return None


# ------------------------------------------------------------- status, note


def sync_status(purchase_order, api=None):
	"""
	Bring the QuickBooks PO's status and note in line with ERPNext: closed or
	re-opened in ERPNext, billed in full or in part, a bill pushed or
	cancelled. A sparse update; the lines are not sent again.

	Parameters:
		purchase_order (str, required): The Purchase Order.
		api (QuickBooksAPI, optional): QuickBooks client.

	Returns:
		dict: status ("synced" / "unchanged" / "skipped") and POStatus.
	"""
	from quickbooks_connector.core import push_lock as qb_push_lock
	from quickbooks_connector.core.client import QuickBooksAPI

	qb_push_lock.hold(DOCTYPE, purchase_order)
	po = frappe.get_doc(DOCTYPE, purchase_order)
	row = qb_entity_map.for_document(DOCTYPE, po.name)
	if po.docstatus != 1 or not row or row.qbo_entity != ENTITY or row.status != "Linked":
		return {"status": "skipped"}
	api = api or QuickBooksAPI()
	current = api.make_request(f"purchaseorder/{row.qbo_id}", params=PARAMS, missing_ok=True).get(ENTITY)
	if not current:
		mark(po, "Error", _("QuickBooks PurchaseOrder {0} no longer exists. Push the Purchase Order again to create "
			"a new one.").format(row.qbo_id))
		return {"status": "skipped"}
	changes = {"POStatus": wanted_status(po), "PrivateNote": private_note(po)}
	if all(current.get(key) == value for key, value in changes.items()):
		return {"status": "unchanged", "POStatus": current.get("POStatus")}
	saved = update(api, current, changes, po.name)
	remember(po, saved)
	mark(po, "Synced", "")
	log("ERPNext Purchase Order status -> QuickBooks PurchaseOrder", po, saved)
	return {"status": "synced", "POStatus": saved.get("POStatus")}


def update(api, current, changes, name):
	"""
	Sparse update of a QuickBooks PurchaseOrder.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		current (dict, required): The PurchaseOrder as QuickBooks has it (Id, SyncToken).
		changes (dict, required): The fields to set.
		name (str, required): The Purchase Order.

	Returns:
		dict: The PurchaseOrder QuickBooks saved.
	"""
	payload = {"Id": str(current["Id"]), "SyncToken": str(current["SyncToken"]), "sparse": True, **changes}
	return post(api, payload, name)


def pos_of_invoice(pi):
	"""
	The Purchase Orders a Purchase Invoice was made from.

	Parameters:
		pi (Document, required): The Purchase Invoice.

	Returns:
		list: Purchase Order names, in order, without repeats.
	"""
	rows = (pi.get("items") if isinstance(pi, dict) else getattr(pi, "items", None)) or []
	return list(dict.fromkeys(name for name in (getattr(row, "purchase_order", None) for row in rows) if name))


# ------------------------------------------------------------- cancel


def remove_from_quickbooks(po, api=None):
	"""
	Purchase Order cancelled: close its QuickBooks PO while bills made from it
	are still in QuickBooks, else delete it. Never raises: a failure becomes a
	Sync Issue.

	Parameters:
		po (Document, required): The cancelled Purchase Order.
		api (QuickBooksAPI, optional): QuickBooks client.

	Returns:
		str: "closed", "deleted" or None when nothing was done.
	"""
	from quickbooks_connector.core import push_lock as qb_push_lock
	from quickbooks_connector.core.cancel import _record_qb_deletion
	from quickbooks_connector.core.client import QuickBooksAPI

	qb_push_lock.hold(DOCTYPE, po.name, fresh=False)  # no commit inside on_cancel
	row = qb_entity_map.for_document(DOCTYPE, po.name)
	if not row or row.qbo_entity != ENTITY or row.status != "Linked":
		return None
	api = api or QuickBooksAPI()
	try:
		current = api.make_request(f"purchaseorder/{row.qbo_id}", params=PARAMS, missing_ok=True).get(ENTITY)
		if not current:
			qb_entity_map.set_status(ENTITY, row.qbo_id, "Deleted in QuickBooks")
			mark(po, "Deleted", "")
			return "deleted"
		if any(b.quickbooks_id for b in bills_of(po.name)):
			note = f"{private_note(po)} {_('Cancelled in ERPNext.')}"[:NOTE_LIMIT]
			update(api, current, {"POStatus": "Closed", "PrivateNote": note}, po.name)
			qb_entity_map.set_status(ENTITY, row.qbo_id, "Cancelled")
			mark(po, "Closed", "")
			done = "closed"
		else:
			_record_qb_deletion(po, ENTITY, "delete", current)
			qb_push_registry.remember_deleted(ENTITY, row.qbo_id, DOCTYPE, po.name)
			api.make_request("purchaseorder", method="POST", data={"Id": str(row.qbo_id),
				"SyncToken": str(current["SyncToken"])}, params={**PARAMS, "operation": "delete"})
			qb_entity_map.set_status(ENTITY, row.qbo_id, "Deleted in QuickBooks")
			mark(po, "Deleted", "")
			done = "deleted"
	except Exception as e:
		frappe.clear_messages()
		qb_issues.record_failure("Push", _("Could not remove QuickBooks PurchaseOrder {0}: {1}").format(row.qbo_id, e),
			entity=ENTITY, qbo_id=row.qbo_id, reference_doctype=DOCTYPE, reference_name=po.name, operation="Cancel",
			details={"error": str(e), "traceback": frappe.get_traceback()})
		return None
	qb_issues.resolve("Push", reference_doctype=DOCTYPE, reference_name=po.name)
	from quickbooks_connector.core.sync_log import log_action

	log_action(f"ERPNext Purchase Order Cancelled -> QuickBooks PurchaseOrder {done}", {"purchase_order": po.name,
		"qb_id": row.qbo_id}, status="Success", entity_type=ENTITY, entity_id=row.qbo_id)
	return done


# ------------------------------------------------------------- helpers


def mark(po, status, error):
	"""
	Write the sync status shown on the Purchase Order.

	Parameters:
		po (Document, required): The Purchase Order.
		status (str, required): Pending / Synced / Error / Skipped / Closed / Deleted.
		error (str, required): The error, or "".

	Returns:
		None
	"""
	values = {"quickbooks_sync_status": status, "quickbooks_sync_error": error}
	frappe.db.set_value(DOCTYPE, po.name, values, update_modified=False)
	for key, value in values.items():
		po.set(key, value)


def log(action, po, saved):
	"""
	Sync Log entry for a pushed PurchaseOrder.

	Parameters:
		action (str, required): What happened.
		po (Document, required): The Purchase Order.
		saved (dict, required): The QuickBooks PurchaseOrder.

	Returns:
		None
	"""
	from quickbooks_connector.core.sync_log import log_action

	log_action(action, {"purchase_order": po.name, "qb_id": saved.get("Id"), "doc_number": saved.get("DocNumber"),
		"po_status": saved.get("POStatus"), "total": saved.get("TotalAmt"), "lines": len(saved.get("Line") or [])},
		status="Success", entity_type=ENTITY, entity_id=saved.get("Id"))
