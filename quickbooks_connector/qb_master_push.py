"""Push ERPNext edits of linked Suppliers and Items to QuickBooks (Customers:
qb_customer_hooks). Only when a field QuickBooks keeps changed; disabled ↔
QuickBooks Active. A failure opens a Sync Issue and never blocks the save."""

import frappe
from frappe.utils import strip_html

from quickbooks_connector.qb_constants import MINOR_VERSION

SUPPLIER_FIELDS = ("supplier_name", "email_id", "mobile_no", "disabled", "supplier_primary_address")
ITEM_FIELDS = ("item_name", "description", "disabled")


def _should_push(doc, fields):
	from quickbooks_connector.qb_doc_hooks import pull_in_progress

	if pull_in_progress(doc) or not doc.get("quickbooks_id"):
		return False
	if doc.is_new() or not doc.get_doc_before_save():
		return False
	return any(doc.has_value_changed(f) for f in fields)


def on_supplier_update(doc, method=None):
	if _should_push(doc, SUPPLIER_FIELDS):
		_push(doc, "Vendor", _vendor_changes)


def on_item_update(doc, method=None):
	if _should_push(doc, ITEM_FIELDS):
		_push(doc, "Item", _item_changes)


def _push(doc, entity, changes):
	from quickbooks_connector import qb_entity_map, qb_issues
	from quickbooks_connector.api import QuickBooksAPI, get_settings

	try:
		if not get_settings().is_connected:
			return
		api = QuickBooksAPI()
		current = api.make_request(f"{entity.lower()}/{doc.quickbooks_id}", params={"minorversion": MINOR_VERSION})[entity]
		# full update: QuickBooks needs Name / Type etc. on Item updates
		payload = {**current, **changes(doc, api)}
		payload.pop("MetaData", None)
		saved, blocked = post_master(api, entity, payload, doc)
		qb_entity_map.record(doc.doctype, doc.name, entity, saved, "Push")
		if blocked:
			report_inactive_blocked(doc, entity, blocked)
		else:
			qb_issues.resolve("Push", reference_doctype=doc.doctype, reference_name=doc.name)
	except Exception as e:
		qb_issues.record_failure("Push", f"Could not update QuickBooks {entity} {doc.quickbooks_id}: {e}", entity=entity,
			qbo_id=doc.quickbooks_id, reference_doctype=doc.doctype, reference_name=doc.name, operation="Update",
			details={"error": str(e), "traceback": frappe.get_traceback()})


def _vendor_changes(doc, api):
	from quickbooks_connector.qb_masters import _primary_bill_addr, qb_name

	out = {"DisplayName": qb_name(doc.supplier_name), "Active": not doc.disabled}
	if doc.get("supplier_type") == "Company":
		out["CompanyName"] = qb_name(doc.supplier_name)
	if doc.get("email_id"):
		out["PrimaryEmailAddr"] = {"Address": doc.email_id}
	if doc.get("mobile_no"):
		out["PrimaryPhone"] = {"FreeFormNumber": doc.mobile_no}
	addr = _primary_bill_addr("Supplier", doc, api.settings)
	if addr:
		out["BillAddr"] = addr
	return out


def _item_changes(doc, api):
	description = doc.get("item_name") or strip_html(doc.get("description") or "").strip()
	out = {"Active": not doc.disabled}
	if description:
		out["Description"] = description[:4000]
		if doc.get("is_purchase_item"):
			out["PurchaseDesc"] = description[:1000]
	return out


OPEN_DOCUMENTS = {"Vendor": "bills", "Customer": "invoices"}


def post_master(api, entity, payload, doc):
	"""POST a Customer / Vendor / Item update. QuickBooks refuses to make a
	customer or vendor inactive while it has an open balance (error 6220):
	then the other changes are saved with the record kept active, and the
	reason is returned for the user. Returns (saved record, reason or None)."""
	params = {"minorversion": MINOR_VERSION}
	try:
		return api.make_request(entity.lower(), method="POST", data=payload, params=params)[entity], None
	except frappe.ValidationError as e:
		if "6220" not in str(e) or payload.get("Active") is not False:
			raise
	frappe.clear_messages()
	saved = api.make_request(entity.lower(), method="POST", data={**payload, "Active": True}, params=params)[entity]
	name = payload.get("DisplayName") or payload.get("Name") or doc.name
	reason = frappe._("QuickBooks can't make {0} \"{1}\" inactive while it has an open balance. Its other changes were "
		"saved, and it stays active in QuickBooks. Settle its open {2} first (to cancel them in ERPNext, untick "
		"Disabled, cancel, then tick Disabled again), or press Retry on this Sync Issue once they are settled.").format(entity.lower(), name, OPEN_DOCUMENTS.get(entity, "documents"))
	return saved, reason


def report_inactive_blocked(doc, entity, reason):
	from quickbooks_connector import qb_issues

	qb_issues.record_failure("Push", reason, entity=entity, qbo_id=doc.get("quickbooks_id"),
		reference_doctype=doc.doctype, reference_name=doc.name, operation="Update", status="Partial",
		error_type="Validation")
	frappe.msgprint(reason, title=frappe._("QuickBooks"), indicator="orange")


def repush(doc):
	"""Retry from a Sync Issue: send the record's current state again."""
	if doc.doctype == "Supplier":
		_push(doc, "Vendor", _vendor_changes)
	elif doc.doctype == "Item":
		_push(doc, "Item", _item_changes)
	elif doc.doctype == "Customer":
		from quickbooks_connector.qb_customer_hooks import on_customer_update

		on_customer_update(doc)
