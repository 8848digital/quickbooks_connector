"""QuickBooks Entity Map: which ERPNext document is linked to which
QuickBooks record. One row per QuickBooks record (realm + entity + id).

record() is called after every successful push and pull. An amendment keeps
the same QuickBooks id, so its row simply moves to the new document name.
The quickbooks_id custom fields stay as they are (list views, filters).
"""

import frappe
from frappe.utils import now_datetime

DOCTYPE = "QuickBooks Entity Map"

# QuickBooks entity → ERPNext doctype (masters and transactions)
ENTITY_DOCTYPE = {
	"Customer": "Customer",
	"Vendor": "Supplier",
	"Item": "Item",
	"Account": "Account",
	"Invoice": "Sales Invoice",
	"CreditMemo": "Sales Invoice",
	"Bill": "Purchase Invoice",
	"VendorCredit": "Purchase Invoice",
	"Payment": "Payment Entry",
	"BillPayment": "Payment Entry",
}


def realm_id(settings=None):
	if settings is None:
		from quickbooks_connector.api import get_settings

		settings = get_settings()
	return str(getattr(settings, "realm_id_company_id", "") or "")


def get(entity, qbo_id, realm=None):
	name = frappe.db.get_value(DOCTYPE, {"realm_id": realm if realm is not None else realm_id(),
		"qbo_entity": entity, "qbo_id": str(qbo_id)})
	return frappe.get_doc(DOCTYPE, name) if name else None


def for_document(doctype, name):
	return frappe.db.get_value(DOCTYPE, {"reference_doctype": doctype, "reference_name": name},
		["name", "qbo_entity", "qbo_id", "sync_token", "status"], as_dict=True)


def record(doctype, name, entity, qbo, direction, origin=None, status="Linked", realm=None):
	"""Create or update the row for a QuickBooks record.

	qbo is the QuickBooks object (dict with Id, SyncToken, DocNumber,
	MetaData) or just its id. Never raises: the map must not break a sync.
	"""
	try:
		_record(doctype, name, entity, qbo, direction, origin, status, realm)
	except Exception as e:
		try:
			frappe.log_error("QuickBooks Entity Map", f"{doctype} {name} / {entity} {qbo if not isinstance(qbo, dict) else qbo.get('Id')}: {e}")
		except Exception:
			pass


def _record(doctype, name, entity, qbo, direction, origin, status, realm):
	data = qbo if isinstance(qbo, dict) else {"Id": qbo}
	qbo_id = str(data.get("Id") or "")
	if not qbo_id or not name:
		return
	realm = realm if realm is not None else realm_id()
	values = {
		"reference_doctype": doctype,
		"reference_name": name,
		"last_direction": direction,
		"last_synced_at": now_datetime(),
		"status": status,
	}
	if data.get("SyncToken") is not None:
		values["sync_token"] = str(data["SyncToken"])
	if data.get("DocNumber"):
		values["qbo_doc_number"] = data["DocNumber"]
	if (data.get("MetaData") or {}).get("LastUpdatedTime"):
		values["qbo_last_updated"] = data["MetaData"]["LastUpdatedTime"]

	existing = frappe.db.get_value(DOCTYPE, {"realm_id": realm, "qbo_entity": entity, "qbo_id": qbo_id})
	if existing:
		frappe.db.set_value(DOCTYPE, existing, values, update_modified=True)
		return existing
	row = frappe.get_doc({
		"doctype": DOCTYPE,
		"realm_id": realm,
		"qbo_entity": entity,
		"qbo_id": qbo_id,
		"origin": origin or ("QuickBooks" if direction == "Pull" else "ERPNext"),
		**values,
	})
	row.flags.ignore_permissions = True
	row.flags.ignore_links = True  # recorded right after the document is saved
	row.insert()
	return row.name


def set_status(entity, qbo_id, status, realm=None):
	existing = frappe.db.get_value(DOCTYPE, {"realm_id": realm if realm is not None else realm_id(),
		"qbo_entity": entity, "qbo_id": str(qbo_id)})
	if existing:
		frappe.db.set_value(DOCTYPE, existing, {"status": status, "last_synced_at": now_datetime()})


# ------------------------------------------------------------------ backfill


@frappe.whitelist()
def backfill():
	"""Fill the map from the quickbooks_id fields already on documents.
	Safe to run again: existing rows are kept."""
	frappe.only_for("System Manager")
	return run_backfill()


def run_backfill():
	realm = realm_id()
	created = {}
	pulled = _pulled_ids()

	def add(doctype, name, entity, qbo_id, origin, status="Linked"):
		if not qbo_id or frappe.db.exists(DOCTYPE, {"realm_id": realm, "qbo_entity": entity, "qbo_id": str(qbo_id)}):
			return
		row = frappe.get_doc({"doctype": DOCTYPE, "realm_id": realm, "qbo_entity": entity, "qbo_id": str(qbo_id),
			"reference_doctype": doctype, "reference_name": name, "origin": origin, "status": status})
		row.flags.ignore_permissions = True
		row.flags.ignore_links = True
		row.insert()
		created[entity] = created.get(entity, 0) + 1

	pushed_masters = set(frappe.get_all("Quickbooks Sync Log",
		filters={"action": ["like", "% Created in QuickBooks"]}, pluck="entity_id"))
	for doctype, entity in (("Customer", "Customer"), ("Supplier", "Vendor"), ("Item", "Item")):
		for d in frappe.get_all(doctype, filters={"quickbooks_id": ["is", "set"]}, fields=["name", "quickbooks_id"]):
			add(doctype, d.name, entity, d.quickbooks_id, "ERPNext" if d.name in pushed_masters else "QuickBooks")

	for doctype, entities in (("Sales Invoice", ("Invoice", "CreditMemo")), ("Purchase Invoice", ("Bill", "VendorCredit"))):
		# newest first: the submitted amendment wins over the cancelled original
		for d in frappe.get_all(doctype, filters={"quickbooks_id": ["is", "set"], "docstatus": ["!=", 0]},
				fields=["name", "quickbooks_id", "quickbooks_entity", "is_return", "docstatus", "quickbooks_sync_status"],
				order_by="docstatus asc, creation desc"):
			entity = d.quickbooks_entity or entities[1 if d.is_return else 0]
			status = "Linked" if d.docstatus == 1 else ("Deleted in QuickBooks" if d.quickbooks_sync_status == "Deleted" else "Cancelled")
			add(doctype, d.name, entity, d.quickbooks_id, "QuickBooks" if (entity, str(d.quickbooks_id)) in pulled else "ERPNext", status)

	for field, entity in (("quickbooks_payment_id", "Payment"), ("quickbooks_bill_payment_id", "BillPayment")):
		for d in frappe.get_all("Payment Entry", filters={field: ["is", "set"], "docstatus": ["!=", 0]},
				fields=["name", field, "docstatus"], order_by="docstatus asc, creation desc"):
			add("Payment Entry", d.name, entity, d.get(field), "QuickBooks", "Linked" if d.docstatus == 1 else "Cancelled")
	frappe.db.commit()
	return created


def _pulled_ids():
	"""(entity, id) of transactions created in ERPNext by the pull."""
	out = set()
	for row in frappe.get_all("Quickbooks Sync Log",
			filters={"action": ["like", "QuickBooks % -> ERPNext % Created"]}, fields=["action", "entity_id"]):
		entity = row.action.split()[1]
		out.add((entity, str(row.entity_id)))
	return out
