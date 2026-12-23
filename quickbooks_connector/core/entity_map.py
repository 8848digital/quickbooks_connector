"""QuickBooks Entity Map: which ERPNext document is linked to which
QuickBooks record. One row per QuickBooks record (realm + entity + id).

record() is called after every successful push and pull. An amendment keeps
the same QuickBooks id, so its row simply moves to the new document name.
The quickbooks_id custom fields stay as they are (list views, filters).

A row recorded by a push survives a rollback of the push's transaction:
QuickBooks has no rollback, so the record exists whatever happens next, and
a retry must find it instead of creating it again (#28, #31). forget() drops
a row whose record the push deleted again.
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
	"JournalEntry": "Journal Entry",
	"Deposit": "Journal Entry",
	"Transfer": "Payment Entry",
	"CreditCardPayment": "Payment Entry",
	"SalesReceipt": "Sales Invoice",
	"RefundReceipt": "Sales Invoice",
}


def realm_id(settings=None):
	if settings is None:
		from quickbooks_connector.core.settings import get_settings

		settings = get_settings()
	return str(getattr(settings, "realm_id_company_id", "") or "")


def get(entity, qbo_id, realm=None):
	name = frappe.db.get_value(DOCTYPE, {"realm_id": realm if realm is not None else realm_id(),
		"qbo_entity": entity, "qbo_id": str(qbo_id)})
	return frappe.get_doc(DOCTYPE, name) if name else None


def linked_document(entity, qbo_id, doctypes):
	"""
	(doctype, name, docstatus) of the document the Entity Map links to this
	QuickBooks record, when it is one of doctypes and not a draft. The pull
	checks it after the id field, so a document whose id field is empty is
	not created a second time.

	Parameters:
		entity (str, required): The QuickBooks entity.
		qbo_id (str, required): The QuickBooks id.
		doctypes (tuple, required): Accepted ERPNext doctypes.

	Returns:
		tuple | None
	"""
	row = get(entity, qbo_id)
	if not row or row.status != "Linked" or row.reference_doctype not in doctypes:
		return None
	docstatus = frappe.db.get_value(row.reference_doctype, row.reference_name, "docstatus")
	if docstatus not in (1, 2):
		return None
	return row.reference_doctype, row.reference_name, docstatus


def for_document(doctype, name, role="Main"):
	"""The document's own QuickBooks record (role Main), or the record the
	connector made for it in another role."""
	filters = {"reference_doctype": doctype, "reference_name": name}
	if role == "Main":
		filters["link_role"] = ["in", ["Main", "", None]]
	elif role:
		filters["link_role"] = role
	return frappe.db.get_value(DOCTYPE, filters,
		["name", "qbo_entity", "qbo_id", "sync_token", "status", "origin", "link_role", "last_direction"], as_dict=True,
		order_by="modified desc")


ROW_FIELDS = ["name", "qbo_entity", "qbo_id", "sync_token", "status", "origin", "link_role", "last_direction"]


def rows_for_document(doctype, name, status="Linked", latest=False):
	"""
	Every QuickBooks record linked to the document (all roles).

	Parameters:
		doctype (str, required): The ERPNext doctype.
		name (str, required): The document name.
		status (str, optional): Only rows with this status ("Linked"); None for all.
		latest (bool, optional): Locking read: also rows committed after this
			transaction started (a push that finished during a cancel).

	Returns:
		list: Entity Map rows.
	"""
	if latest:
		return __rows_locked(doctype, name, status)
	filters = {"reference_doctype": doctype, "reference_name": name}
	if status:
		filters["status"] = status
	return frappe.get_all(DOCTYPE, filters=filters, fields=ROW_FIELDS, order_by="creation asc")


def __rows_locked(doctype, name, status):
	"""
	rows_for_document as a locking read (FOR UPDATE), which sees rows other
	transactions committed after this one started.

	Parameters:
		doctype (str, required): The ERPNext doctype.
		name (str, required): The document name.
		status (str, required): Only rows with this status, or None for all.

	Returns:
		list: Entity Map rows (frappe._dict).
	"""
	table = frappe.qb.DocType(DOCTYPE)
	query = (frappe.qb.from_(table).select(*[table[f] for f in ROW_FIELDS])
		.where((table.reference_doctype == doctype) & (table.reference_name == name)).orderby(table.creation).for_update())
	if status:
		query = query.where(table.status == status)
	return query.run(as_dict=True)


def is_own_push(entity, record, realm=None):
	"""True when the QuickBooks record is exactly what we last wrote to it
	(same SyncToken, last written by a push): the pull must skip it."""
	token = record.get("SyncToken") if isinstance(record, dict) else None
	if token is None:
		return False
	row = frappe.db.get_value(DOCTYPE, {"realm_id": realm if realm is not None else realm_id(),
		"qbo_entity": entity, "qbo_id": str(record.get("Id"))}, ["sync_token", "last_direction"], as_dict=True)
	return bool(row and row.last_direction == "Push" and str(row.sync_token) == str(token))


def record(doctype, name, entity, qbo, direction, origin=None, status="Linked", realm=None, role=None):
	"""Create or update the row for a QuickBooks record.

	qbo is the QuickBooks object (dict with Id, SyncToken, DocNumber,
	MetaData) or just its id. Never raises: the map must not break a sync.
	"""
	try:
		realm = realm if realm is not None else realm_id()
		_record(doctype, name, entity, qbo, direction, origin, status, realm, role)
		if direction == "Push" and status == "Linked":
			_keep_on_rollback((doctype, name, entity, qbo, direction, origin, status, realm, role))
			from quickbooks_connector.tax import totals as qb_totals

			qb_totals.note_pushed(doctype, name, entity, role, qbo)  # compared when the push ends (track_push)
	except Exception as e:
		try:
			frappe.log_error("QuickBooks Entity Map", f"{doctype} {name} / {entity} {qbo if not isinstance(qbo, dict) else qbo.get('Id')}: {e}")
		except Exception:
			pass


def _record(doctype, name, entity, qbo, direction, origin, status, realm, role=None):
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
	if role:
		values["link_role"] = role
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


_PENDING = "quickbooks_entity_map_pending"


def _keep_on_rollback(args):
	"""
	If the caller's transaction is rolled back, write the row again and
	commit it on its own (queued behind Frappe's other after_rollback
	callbacks). Skipped in tests unless frappe.flags.qb_keep_map_rows is
	set: tests clean up by rolling back.

	Parameters:
		args (tuple, required): The arguments of _record.

	Returns:
		None
	"""
	if frappe.flags.in_test and not frappe.flags.qb_keep_map_rows:
		return
	pending = getattr(frappe.local, _PENDING, None)
	if pending is None:
		pending = []
		setattr(frappe.local, _PENDING, pending)
		frappe.db.after_commit.add(lambda: setattr(frappe.local, _PENDING, None))
		frappe.db.after_rollback.add(lambda: frappe.db.after_rollback.add(_restore))
	pending.append(args)


def _restore():
	"""
	after_rollback: write the push rows of the rolled-back transaction again.

	Returns:
		None
	"""
	entries = getattr(frappe.local, _PENDING, None) or []
	setattr(frappe.local, _PENDING, None)
	try:
		for args in entries:
			_record(*args)
		if entries:
			frappe.db.commit()
	except Exception as e:
		frappe.log_error("QuickBooks Entity Map", f"restore after rollback: {e}")


def forget(entity, qbo_id, realm=None):
	"""
	The push deleted the record it had just created (nothing applies it):
	remove its row, now and after a rollback.

	Parameters:
		entity (str, required): QuickBooks entity.
		qbo_id (str, required): QuickBooks id.
		realm (str, optional): QuickBooks company; default the connected one.

	Returns:
		None
	"""
	realm = realm if realm is not None else realm_id()
	pending = getattr(frappe.local, _PENDING, None)
	if pending:
		pending[:] = [a for a in pending if not (a[2] == entity and str(_id_of(a[3])) == str(qbo_id) and a[7] == realm)]
	for name in frappe.get_all(DOCTYPE, filters={"realm_id": realm, "qbo_entity": entity, "qbo_id": str(qbo_id)}, pluck="name"):
		frappe.delete_doc(DOCTYPE, name, force=True, ignore_permissions=True)


def _id_of(qbo):
	"""The QuickBooks id of a record dict, or the id itself."""
	return qbo.get("Id") if isinstance(qbo, dict) else qbo


def move_rows(doctype, old_name, new_name):
	"""
	Point the live rows of a document at its amendment (the pull re-made a
	payment after its invoice was amended): same QuickBooks records, roles
	and origin.

	Parameters:
		doctype (str, required): The ERPNext doctype.
		old_name (str, required): The cancelled document.
		new_name (str, required): Its amendment.

	Returns:
		int: Number of rows moved.
	"""
	names = frappe.get_all(DOCTYPE, filters={"reference_doctype": doctype, "reference_name": old_name, "status": "Linked"},
		pluck="name")
	for name in names:
		frappe.db.set_value(DOCTYPE, name, {"reference_name": new_name, "last_synced_at": now_datetime()})
	return len(names)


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
