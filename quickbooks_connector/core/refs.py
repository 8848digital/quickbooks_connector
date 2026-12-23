"""QuickBooks reference numbers (DocNumber, PaymentRefNum) from ERPNext names.

QuickBooks refuses more than 21 characters in these fields ("You cannot enter
more than 21 characters in the doc_num field", sandbox 14 Dec 2026). ERPNext
names of amended documents get longer than that (ACC-SINV-2026-00021-12 is 22).

doc_number(name) keeps the name when it fits. Otherwise it tries the name
without the "ACC-" prefix, and finally the last characters of the name plus
a short hash of the whole name. The result is stable (the same name always
gives the same number) and unique: a shortened number already used by another
ERPNext document for the same QuickBooks entity is not reused. The full
ERPNext name always goes into the record's PrivateNote.
"""

import hashlib

import frappe

MAX_LENGTH = 21
HASH_LENGTH = 6


def doc_number(name, entity=None, reference_doctype=None):
	"""A reference number of at most 21 characters for an ERPNext name."""
	name = str(name or "").strip()
	if len(name) <= MAX_LENGTH:
		return name
	for candidate in _candidates(name):
		if not entity or not _used_by_other(candidate, entity, reference_doctype, name):
			return candidate
	return _hashed(name)


def _candidates(name):
	out = []
	if name.upper().startswith("ACC-") and len(name) - 4 <= MAX_LENGTH:
		out.append(name[4:])
	out.append(_hashed(name))
	return out


def _hashed(name):
	digest = hashlib.sha1(name.encode()).hexdigest()[:HASH_LENGTH]
	keep = MAX_LENGTH - HASH_LENGTH - 1
	return f"{name[-keep:].lstrip('-')}~{digest}"[-MAX_LENGTH:]


def _used_by_other(number, entity, reference_doctype, name):
	filters = {"qbo_entity": entity, "qbo_doc_number": number, "reference_name": ["!=", name]}
	if reference_doctype:
		filters["reference_doctype"] = reference_doctype
	return bool(frappe.db.exists("QuickBooks Entity Map", filters))


def pushed_from_erpnext(record, doctypes=("Payment Entry", "Journal Entry")):
	"""
	The ERPNext document a QuickBooks record was pushed from, read from its
	PrivateNote ("ERPNext <name>: ..."). The pull checks it before it creates
	a document, so a record whose push is still running (its Entity Map row
	not committed yet) is not pulled back as a second document.

	Parameters:
		record (dict, required): QuickBooks Payment, BillPayment or JournalEntry.
		doctypes (tuple, optional): Doctypes the name may belong to.

	Returns:
		tuple | None: (doctype, name) when that document exists in ERPNext.
	"""
	note = record.get("PrivateNote") or ""
	if not note.startswith("ERPNext "):
		return None
	name = note[len("ERPNext "):].split(":", 1)[0].strip()
	for doctype in doctypes if name else ():
		if frappe.db.exists(doctype, name):
			return doctype, name
	return None


def private_note(name, remarks=None, limit=4000):
	"""PrivateNote that always carries the full ERPNext name."""
	text = f"ERPNext {name}"
	if remarks:
		text = f"{text}: {remarks}"
	return text[:limit]
