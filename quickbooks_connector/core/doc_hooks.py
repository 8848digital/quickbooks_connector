"""Hooks shared by the documents that carry QuickBooks link fields."""

import frappe


def pull_in_progress(doc=None):
	"""True while the QuickBooks pull writes to ERPNext. Push hooks must do
	nothing then, or pulled documents would be sent straight back."""
	if frappe.flags.get("in_quickbooks_pull"):
		return True
	flags = getattr(doc, "flags", None) or {}
	return bool(flags.get("from_quickbooks"))


def quickbooks_fields(doc):
	return [df.fieldname for df in doc.meta.fields if (df.fieldname or "").startswith("quickbooks_")]


def clear_quickbooks_fields_on_amend(doc, method=None):
	"""before_insert: an amendment starts without the original's QuickBooks
	link. Frappe's Amend copies no_copy fields (create_new.js copy_doc skips
	no_copy only when not amending), so no_copy alone doesn't cover it.

	Amendments made by the QuickBooks pull (flags.from_quickbooks) keep the
	fields they set on purpose.
	"""
	if not doc.get("amended_from") or doc.flags.get("from_quickbooks"):
		return
	for fieldname in quickbooks_fields(doc):
		doc.set(fieldname, None)
