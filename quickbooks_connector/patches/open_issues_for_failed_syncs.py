"""Open a Sync Issue for every document whose QuickBooks sync failed before
Sync Issues existed (quickbooks_sync_status Error / Failed) and that has no
open issue, so it shows on the Sync Dashboard and can be retried."""

import frappe

DOCTYPES = ("Sales Invoice", "Purchase Invoice", "Payment Entry")
FAILED = ("Error", "Failed")


def execute():
	opened = []
	for doctype in DOCTYPES:
		if not frappe.db.has_column(doctype, "quickbooks_sync_status"):
			continue
		fields = ["name", "docstatus"] + [f for f in ("quickbooks_sync_error", "is_return") if frappe.db.has_column(doctype, f)]
		for doc in frappe.get_all(doctype, filters={"quickbooks_sync_status": ["in", FAILED], "docstatus": ["in", (1, 2)]},
				fields=fields):
			if open_issue(doctype, doc):
				opened.append(f"{doctype} {doc.name}")
	frappe.db.commit()
	print(f"Sync Issues opened for {len(opened)} failed document(s)" + (": " + ", ".join(opened) if opened else ""))
	return opened


def open_issue(doctype, doc):
	from quickbooks_connector.core import issues as qb_issues

	if frappe.db.exists(qb_issues.DOCTYPE, {"resolution": "Open", "reference_doctype": doctype, "reference_name": doc.name}):
		return None
	entity = qb_issues._ENTITY_BY_DOCTYPE.get((doctype, doc.get("is_return") or 0)) or "Payment"
	message = doc.get("quickbooks_sync_error") or "QuickBooks sync failed (no details were kept)"
	return qb_issues.record_failure("Push", message, entity=entity, reference_doctype=doctype, reference_name=doc.name,
		operation="Delete" if doc.docstatus == 2 else "Create / Update",
		details={"source": "patch open_issues_for_failed_syncs", "quickbooks_sync_error": doc.get("quickbooks_sync_error")})
