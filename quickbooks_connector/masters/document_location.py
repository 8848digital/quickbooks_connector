# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""The one QuickBooks location of a document (#108).

A QuickBooks Invoice, Credit Memo, Sales Receipt, Bill, Vendor Credit,
expense or Purchase Order has one location for the whole document (header
DepartmentRef). In ERPNext the accounting dimension "QuickBooks Location"
is on the header and on each item and tax row.

| ERPNext                                         | Location sent             |
|-------------------------------------------------|---------------------------|
| Header QuickBooks Location set                  | the header's              |
| Header empty, the rows with a location agree    | the rows' location        |
| Header empty, rows with different locations     | none; a comment says why  |

The push (masters.classes.apply_header) and the pull's edit check
(masters.classes.erp_department_ids) use the same rule. Journal Entries
keep a location per row and are not covered here.
"""

import frappe
from frappe import _

LOCATION_FIELD = "quickbooks_location"
ROW_TABLES = ("items", "taxes")


def row_locations(doc):
	"""
	The distinct locations of the document's item and tax rows, in row order.

	Parameters:
		doc (Document, required): The ERPNext document.

	Returns:
		list
	"""
	found = []
	for table in ROW_TABLES:
		for row in doc.get(table) or []:
			location = row.get(LOCATION_FIELD)
			if location and location not in found:
				found.append(location)
	return found


def location_of(doc):
	"""
	The document's QuickBooks location: the header's, else the one location
	its rows share, else None.

	Parameters:
		doc (Document, required): The ERPNext document.

	Returns:
		str | None
	"""
	if doc.get(LOCATION_FIELD):
		return doc.get(LOCATION_FIELD)
	rows = row_locations(doc)
	return rows[0] if len(rows) == 1 else None


def location_to_push(doc, entity):
	"""
	location_of() for a push; when the rows disagree and the header is
	empty, a comment on the document says that no location was sent.

	Parameters:
		doc (Document, required): The ERPNext document.
		entity (str, required): The QuickBooks entity pushed (e.g. "Bill").

	Returns:
		str | None
	"""
	location = location_of(doc)
	rows = row_locations(doc)
	if not location and len(rows) > 1:
		__note_mixed(doc, entity, rows)
	return location


def __note_mixed(doc, entity, rows):
	"""
	Comment on the document (once): its rows have different locations, and
	QuickBooks keeps one per document.

	Parameters:
		doc (Document, required): The ERPNext document.
		entity (str, required): The QuickBooks entity.
		rows (list, required): The rows' locations.

	Returns:
		None
	"""
	if not __saved(doc):
		return
	text = _("QuickBooks keeps one location per {0}, and the rows of {1} have {2}: no location was sent. Set "
		"QuickBooks Location on the document (header) to send one.").format(entity, doc.name, ", ".join(rows))
	if frappe.db.exists("Comment", {"reference_doctype": doc.doctype, "reference_name": doc.name, "content": text}):
		return
	comment = frappe.get_doc({"doctype": "Comment", "comment_type": "Comment", "reference_doctype": doc.doctype,
		"reference_name": doc.name, "content": text})
	comment.flags.ignore_links = True  # __saved() checked the document
	comment.insert(ignore_permissions=True)


def __saved(doc):
	"""
	Whether the document is in the database (a comment needs one).

	Parameters:
		doc (Document, required): The ERPNext document.

	Returns:
		bool
	"""
	return bool(doc.get("doctype") and doc.get("name") and frappe.db.exists(doc.doctype, doc.name))
