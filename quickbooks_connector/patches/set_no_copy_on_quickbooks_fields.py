"""Make sure every QuickBooks custom field has no_copy = 1.

The fixtures already set it; this covers sites where the fields were
created or edited by hand. no_copy keeps "Duplicate" from copying the
QuickBooks link. "Amend" ignores no_copy in Frappe, so amendments are
cleared by qb_doc_hooks.clear_quickbooks_fields_on_amend instead.
"""

import frappe

DOCTYPES = ("Customer", "Supplier", "Item", "Account", "Sales Invoice", "Purchase Invoice", "Payment Entry", "Journal Entry")


def execute():
	names = frappe.get_all(
		"Custom Field",
		filters={"dt": ["in", DOCTYPES], "fieldname": ["like", "quickbooks_%"], "no_copy": 0},
		pluck="name",
	)
	for name in names:
		frappe.db.set_value("Custom Field", name, "no_copy", 1)
	for doctype in DOCTYPES:
		frappe.clear_cache(doctype=doctype)
