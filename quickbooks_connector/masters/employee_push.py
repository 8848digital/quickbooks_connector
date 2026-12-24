# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Employees, ERPNext → QuickBooks (#104).

- A linked employee is sent when it is saved: only the changed fields, a
  sparse update; a change on both sides is a Conflict Sync Issue (see
  masters.employee).
- An employee that is not linked yet is linked to the active QuickBooks
  employee with the same DisplayName, or created, when a transaction needs
  it (ensure()).
"""

import frappe
from frappe import _

from quickbooks_connector.masters.employee import (
	DOCTYPE,
	ENTITY,
	PARAMS,
	create_payload,
	display_name,
	erp_values,
	linked_id,
	linked_name,
	payload,
	qbo_values,
	record_conflict,
	set_snapshots,
)


# ------------------------------------------------------------------ hooks


def on_update(doc, method=None):
	"""
	Employee saved: send its synced values when it is linked and they changed.
	Never stops the save.

	Parameters:
		doc (Document, required): The Employee.
		method (str, optional): The hook event.

	Returns:
		None
	"""
	from quickbooks_connector.core.doc_hooks import pull_in_progress

	if pull_in_progress(doc) or doc.is_new():
		return
	try:
		push(doc)
	except Exception as e:
		frappe.clear_messages()
		frappe.log_error("QuickBooks Employee push", f"{doc.name}: {e}")


# ------------------------------------------------------------------ push


def push(doc, force=False):
	"""
	Send the synced values of a linked Employee. Never raises: a failure
	opens a Sync Issue.

	Parameters:
		doc (Document, required): The Employee.
		force (bool, optional): Send even when unchanged, without the conflict
			check (a conflict won by ERPNext, or a retry).

	Returns:
		str: "sent", "unchanged", "conflict", "skipped" or "failed".
	"""
	from quickbooks_connector.core import issues as qb_issues
	from quickbooks_connector.core.settings import get_settings

	if not get_settings().is_connected:
		return "skipped"
	qbo_id = linked_id(doc.name)
	if not qbo_id:
		return "skipped"
	try:
		return __push(doc, qbo_id, force)
	except Exception as e:
		frappe.clear_messages()
		qb_issues.record_failure("Push", _("Could not update QuickBooks employee {0}: {1}").format(doc.name, str(e)[:300]),
			entity=ENTITY, qbo_id=qbo_id, reference_doctype=DOCTYPE, reference_name=doc.name, operation="Update",
			details={"error": str(e), "traceback": frappe.get_traceback()})
		return "failed"


def __push(doc, qbo_id, force):
	"""
	The push itself (see push()).

	Parameters:
		doc (Document, required): The Employee.
		qbo_id (str, required): Its QuickBooks id.
		force (bool, required): See push().

	Returns:
		str: The outcome.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.core import issues as qb_issues
	from quickbooks_connector.core import push_lock as qb_push_lock
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.masters.sync_push import changed_keys, normalize, snapshot

	qb_push_lock.hold(DOCTYPE, doc.name, fresh=False)
	values = normalize(erp_values(doc))
	row = qb_entity_map.get(ENTITY, qbo_id)
	before = snapshot(row, "erp", values)
	if not force and before == values:
		return "unchanged"
	api = QuickBooksAPI()
	current = api.make_request(f"employee/{qbo_id}", params=PARAMS)[ENTITY]
	keys = None if force or before is None else changed_keys(before, values)
	qbo_now = normalize(qbo_values(current))
	qbo_before = snapshot(row, "qbo", qbo_now)
	if not force and qbo_before is not None and qbo_before != qbo_now:
		if record_conflict("Push", doc, current, row.origin if row else None, qbo_id) == "QuickBooks":
			frappe.enqueue("quickbooks_connector.masters.employee_pull.pull_one", queue="short", qbo_id=qbo_id,
				enqueue_after_commit=True)
			return "conflict"
		keys = None  # ERPNext wins: its whole version
	data = {"Id": str(qbo_id), "SyncToken": str(current.get("SyncToken")), "sparse": True, **payload(values, keys)}
	saved = api.make_request("employee", method="POST", data=data, params=PARAMS)[ENTITY]
	qb_entity_map.record(DOCTYPE, doc.name, ENTITY, saved, "Push")
	set_snapshots(qbo_id, doc, saved)
	qb_issues.resolve("Push", reference_doctype=DOCTYPE, reference_name=doc.name)
	return "sent"


def push_by_name(name):
	"""
	Retry from a Sync Issue: send the Employee's whole current state.

	Parameters:
		name (str, required): The Employee.

	Returns:
		str: The push outcome.
	"""
	return push(frappe.get_doc(DOCTYPE, name), force=True)


# ------------------------------------------------------------------ on demand


def ensure(name, api):
	"""
	The QuickBooks id of an Employee: its link, else an active QuickBooks
	employee with the same DisplayName (linked), else a new one.

	Parameters:
		name (str, required): The Employee.
		api (QuickBooksAPI, required): The QuickBooks client.

	Returns:
		str: The QuickBooks id.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	qbo_id = linked_id(name)
	if qbo_id:
		return qbo_id
	doc = frappe.get_doc(DOCTYPE, name)
	display = display_name(doc)
	record = __find(api, display)
	if record:
		other = linked_name(record["Id"])
		if other and other != name:
			frappe.throw(_("QuickBooks employee '{0}' (Id {1}) is already linked to Employee {2}. Rename one of them in "
				"ERPNext or QuickBooks.").format(display, record["Id"], other))
		origin = "QuickBooks"
	else:
		record, origin = __create(api, doc, display), "ERPNext"
	qb_entity_map.record(DOCTYPE, name, ENTITY, record, "Push", origin=origin)
	set_snapshots(record["Id"], doc, record)
	return str(record["Id"])


def __find(api, display):
	"""
	The active QuickBooks employee with this DisplayName, or None.

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		display (str, required): The DisplayName.

	Returns:
		dict | None
	"""
	from quickbooks_connector.masters.ensure import _query, _quote

	rows = _query(api, f"SELECT * FROM Employee WHERE DisplayName = '{_quote(display)}'").get(ENTITY) or []
	return rows[0] if rows else None


def __create(api, doc, display):
	"""
	Create the QuickBooks employee.

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		doc (Document, required): The Employee.
		display (str, required): Its DisplayName.

	Returns:
		dict: The saved QuickBooks Employee.
	"""
	from quickbooks_connector.masters.ensure import DUPLICATE_NAME_CODE

	try:
		return api.make_request("employee", method="POST", data=create_payload(doc), params=PARAMS)[ENTITY]
	except Exception as e:
		if DUPLICATE_NAME_CODE in str(e):
			frappe.throw(_("Cannot create employee '{0}' in QuickBooks: the name is already used by a QuickBooks "
				"customer, vendor or employee. Rename the Employee in ERPNext or the record in QuickBooks.").format(display))
		raise
