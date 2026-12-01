"""Read-only check: cancelled documents whose QuickBooks record is still active.

    bench --site <site> execute quickbooks_connector.patches.check_cancelled_bills.run

Lists cancelled Purchase Invoices (Bill), debit notes (VendorCredit) and
credit notes (CreditMemo) whose QuickBooks record still exists. Before the
Phase 0 fixes, "void" on a Bill / VendorCredit failed silently inside an
HTTP 200, and credit / debit note cancels called the wrong endpoint, so
those records may still be active in QuickBooks.

Nothing is changed: only GET requests to QuickBooks, and no ERPNext
writes (raw requests, so even "not found" answers add no Error Log). The
one possible write is the normal access-token refresh, which must be
saved because QuickBooks rotates the refresh token.
"""

import frappe
import requests

from quickbooks_connector.api import QB_ENTITY_ENDPOINT, QuickBooksAPI, get_valid_access_token, qb_entity_of
from quickbooks_connector.qb_constants import MINOR_VERSION

FIELDS = ["name", "quickbooks_id", "quickbooks_entity", "is_return", "quickbooks_sync_status", "grand_total", "posting_date"]


def candidates():
	"""Cancelled documents with a QuickBooks id that no submitted document
	(e.g. an amendment that updated the same Bill) still uses."""
	out = []
	for doctype, extra in (("Purchase Invoice", {}), ("Sales Invoice", {"is_return": 1})):
		for d in frappe.get_all(
			doctype, filters={"docstatus": 2, "quickbooks_id": ["is", "set"], **extra}, fields=FIELDS, order_by="posting_date"
		):
			d.doctype = doctype
			entity = qb_entity_of(d)
			if entity not in QB_ENTITY_ENDPOINT or entity == "Invoice":
				continue
			reused = frappe.db.exists(
				doctype, {"docstatus": 1, "quickbooks_id": d.quickbooks_id, "is_return": d.is_return}
			)
			if reused:
				continue
			d.entity = entity
			out.append(d)
	return out


def run():
	docs = candidates()
	print(f"Checking {len(docs)} cancelled document(s) against QuickBooks (read-only)…")
	if not docs:
		return {"checked": 0, "still_active": 0}

	client = QuickBooksAPI()
	base = f"{client.get_api_endpoint()}/company/{client.settings.realm_id_company_id}"
	headers = {"Authorization": f"Bearer {get_valid_access_token()}", "Accept": "application/json"}

	active, gone, errors = [], [], []
	for d in docs:
		url = f"{base}/{QB_ENTITY_ENDPOINT[d.entity]}/{d.quickbooks_id}?minorversion={MINOR_VERSION}"
		try:
			r = requests.get(url, headers=headers, timeout=30)
			body = r.json()
		except Exception as e:
			errors.append((d, str(e)))
			continue
		record = body.get(d.entity)
		codes = [str(e.get("code")) for e in (body.get("Fault") or {}).get("Error", [])]
		if record:
			active.append((d, record))
		elif "610" in codes:
			gone.append(d)
		else:
			errors.append((d, f"HTTP {r.status_code} {codes}"))

	if active:
		print("\nSTILL ACTIVE in QuickBooks (cancelled in ERPNext):")
		print(f"{'Document':<28} {'Type':<13} {'QB Id':>7} {'QB DocNumber':<26} {'QB Total':>10} {'QB Balance':>10}  ERPNext status")
		for d, rec in active:
			print(
				f"{d.name:<28} {d.entity:<13} {d.quickbooks_id:>7} {str(rec.get('DocNumber') or '-'):<26} "
				f"{rec.get('TotalAmt', 0):>10} {rec.get('Balance', '-'):>10}  {d.quickbooks_sync_status or '-'}"
			)
	print(f"\nStill active: {len(active)} · already removed: {len(gone)} · could not check: {len(errors)}")
	for d, err in errors:
		print(f"  could not check {d.name} ({d.entity} {d.quickbooks_id}): {err}")
	return {"checked": len(docs), "still_active": len(active), "removed": len(gone), "errors": len(errors)}
