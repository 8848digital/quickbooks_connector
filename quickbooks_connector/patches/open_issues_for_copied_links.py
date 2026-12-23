"""Amended Purchase Invoices and credit notes made before the amend fix of
1 Dec 2026 copied their original's QuickBooks id. The original's record
was deleted on cancel (QuickBooks can't void bills or credits), so the
amendment is marked Synced but exists nowhere in QuickBooks. Open a Push
issue for each; Retry pushes it as a new record (qb_issues.copied_link)."""

import frappe


def execute():
	from quickbooks_connector.core import issues as qb_issues

	opened = []
	for doctype, filters in (("Purchase Invoice", {}), ("Sales Invoice", {"is_return": 1})):
		for name in frappe.get_all(doctype, filters={"docstatus": 1, "amended_from": ["is", "set"],
				"quickbooks_id": ["is", "set"], **filters}, pluck="name"):
			doc = frappe.get_doc(doctype, name)
			if not qb_issues.copied_link(doc):
				continue
			if frappe.db.exists(qb_issues.DOCTYPE, {"resolution": "Open", "reference_doctype": doctype, "reference_name": name}):
				continue
			entity = qb_issues._ENTITY_BY_DOCTYPE[(doctype, doc.is_return or 0)]
			qb_issues.record_failure("Push", f"Never pushed: its QuickBooks link ({entity} {doc.quickbooks_id}) was copied "
				f"from {doc.amended_from}, whose {entity} was deleted when it was cancelled. Retry pushes it as a new {entity}.",
				entity=entity, reference_doctype=doctype, reference_name=name, operation="Create / Update",
				error_type="Validation", details={"source": "patch open_issues_for_copied_links", "copied_id": doc.quickbooks_id})
			opened.append(f"{doctype} {name}")
	frappe.db.commit()
	print(f"Sync Issues opened for {len(opened)} amendment(s) with a copied QuickBooks link" +
		(": " + ", ".join(opened) if opened else ""))
	return opened
