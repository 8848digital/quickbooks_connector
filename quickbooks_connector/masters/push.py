"""Helpers for master pushes: post_master() saves a Customer / Vendor / Item
update and handles QuickBooks refusing to make a record with an open balance
inactive; repush() sends a record again from a Sync Issue. The pushes
themselves are in qb_master_sync."""

import frappe

from quickbooks_connector.core.constants import MINOR_VERSION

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
	from quickbooks_connector.core import issues as qb_issues

	qb_issues.record_failure("Push", reason, entity=entity, qbo_id=doc.get("quickbooks_id"),
		reference_doctype=doc.doctype, reference_name=doc.name, operation="Update", status="Partial",
		error_type="Validation")
	frappe.msgprint(reason, title=frappe._("QuickBooks"), indicator="orange")


def repush(doc):
	"""
	Retry from a Sync Issue: send the record's current state again.

	Parameters:
		doc (Document, required): Customer, Supplier or Item.

	Returns:
		None
	"""
	from quickbooks_connector.masters import sync_push as qb_master_sync

	qb_master_sync.push(doc, force=True)
