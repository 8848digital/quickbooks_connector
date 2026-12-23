# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""1099 contractors, both ways (#97).

| ERPNext Supplier                          | QuickBooks Vendor |
|-------------------------------------------|-------------------|
| Is IRS 1099 reporting required (irs_1099) | Vendor1099        |
| Tax ID (tax_id)                           | TaxIdentifier     |

The fields ride on the supplier sync (qb_master_sync / qb_master_pull):
same snapshots, only changed fields, same conflict rule.

The tax ID is special:
- QuickBooks returns it masked on read ("XXXXXX6789"). A masked value is
  never written to ERPNext. When it changes in QuickBooks, the supplier
  gets a comment with the last digits QuickBooks shows.
- The ERPNext snapshot keeps a hash of the tax ID, not the number, and the
  full number is sent only when that hash changed (or a vendor is created).
- irs_1099 exists only after ERPNext's US regional setup; without it the
  flag is skipped.

1099 forms are filed in QuickBooks; the API has no 1099 form or 1099
account mapping.
"""

import hashlib
import re

import frappe
from frappe import _
from frappe.utils import cint

FLAG_FIELD = "irs_1099"
MASK = re.compile(r"[Xx*•]")


def erp_values(doc):
	"""
	The contractor values of a Supplier, as the snapshot keeps them.

	Parameters:
		doc (Document, required): The Supplier.

	Returns:
		dict: {"vendor1099": bool, "tax_id": hash of the tax ID or ""}.
	"""
	return {"vendor1099": bool(cint(doc.get(FLAG_FIELD))), "tax_id": fingerprint(doc.get("tax_id"))}


def qbo_values(record):
	"""
	The contractor values of a QuickBooks Vendor (the tax ID as QuickBooks
	shows it, masked).

	Parameters:
		record (dict, required): The QuickBooks Vendor.

	Returns:
		dict: {"vendor1099": bool, "tax_id": str}.
	"""
	return {"vendor1099": bool(record.get("Vendor1099")), "tax_id": str(record.get("TaxIdentifier") or "").strip()}


def add_to_payload(payload, doc, want, before=None):
	"""
	Add Vendor1099 and, only when it changed in ERPNext, the full tax ID to
	a Vendor create or update.

	Parameters:
		payload (dict, required): The QuickBooks Vendor payload; changed in place.
		doc (Document, required): The Supplier.
		want (callable, required): want(key) is True for a key to send.
		before (dict, optional): The ERPNext snapshot of the last sync; None
			for a new vendor.

	Returns:
		dict: The payload.
	"""
	values = erp_values(doc)
	if want("vendor1099") and (values["vendor1099"] or before is not None):
		payload["Vendor1099"] = values["vendor1099"]
	tax_id = (doc.get("tax_id") or "").strip()
	if want("tax_id") and tax_id and (before is None or before.get("tax_id") != values["tax_id"]):
		payload["TaxIdentifier"] = tax_id[:20]
	return payload


def apply_pulled(doc, record, want):
	"""
	Apply a QuickBooks Vendor's contractor values to its Supplier (before
	it is saved). A masked tax ID is not written: a changed one leaves a
	comment instead.

	Parameters:
		doc (Document, required): The Supplier; changed in place.
		record (dict, required): The QuickBooks Vendor.
		want (callable, required): want(key) is True for a key to apply.

	Returns:
		None
	"""
	values = qbo_values(record)
	if want("vendor1099") and doc.meta.has_field(FLAG_FIELD):
		doc.set(FLAG_FIELD, 1 if values["vendor1099"] else 0)
	if not want("tax_id") or not values["tax_id"]:
		return
	if not is_masked(values["tax_id"]):
		doc.tax_id = values["tax_id"]
	elif not same_tail(doc.get("tax_id"), values["tax_id"]):
		doc.add_comment("Comment", _("The tax ID of this supplier changed in QuickBooks (it shows {0}). QuickBooks "
			"hides the full number, so ERPNext kept its value: enter the new tax ID here.").format(values["tax_id"]))


def new_supplier_fields(record):
	"""
	Contractor fields for a Supplier made or linked from a QuickBooks
	Vendor. Nothing is cleared: the flag only when ticked, the tax ID only
	when QuickBooks returned it unmasked.

	Parameters:
		record (dict, required): The QuickBooks Vendor.

	Returns:
		dict: Supplier field values.
	"""
	values = qbo_values(record)
	fields = {}
	if values["vendor1099"] and frappe.get_meta("Supplier").has_field(FLAG_FIELD):
		fields[FLAG_FIELD] = 1
	if values["tax_id"] and not is_masked(values["tax_id"]):
		fields["tax_id"] = values["tax_id"]
	return fields


def is_masked(value):
	"""
	True for a tax ID as QuickBooks returns it on read ("XXXXXX6789").

	Parameters:
		value (str, required): The tax ID.

	Returns:
		bool
	"""
	return bool(MASK.search(value or ""))


def same_tail(full, masked):
	"""
	True when a full tax ID ends with the digits a masked one shows.

	Parameters:
		full (str, optional): The ERPNext tax ID.
		masked (str, required): The QuickBooks tax ID ("XXXXXX6789").

	Returns:
		bool
	"""
	tail = __digits(MASK.split(masked)[-1])
	return bool(full) and bool(tail) and __digits(full).endswith(tail)


def fingerprint(tax_id):
	"""
	A short hash of a tax ID for the snapshot: changes are seen, the number
	is not stored.

	Parameters:
		tax_id (str, optional): The tax ID.

	Returns:
		str: The hash, or "" for no tax ID.
	"""
	tax_id = (tax_id or "").strip()
	return hashlib.sha256(tax_id.encode()).hexdigest()[:16] if tax_id else ""


def __digits(value):
	"""The digits and letters of a value, without separators ("12-345" → "12345")."""
	return re.sub(r"[^0-9A-Za-z]", "", value or "")
