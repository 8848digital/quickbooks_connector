"""Push registry: which QuickBooks record a push is writing right now.

The pull must not create an ERPNext document for a record that a push just
wrote. The Entity Map tells it, but its row is saved in the push's database
transaction, and a pull in another process only sees it after the commit.

This registry closes that window. It lives in Redis, which every process
sees at once:

- before the POST: a "pending" key by entity + DocNumber, so a record read
  while the POST is still on its way back is known too;
- right after the POST returns: a key by entity + QuickBooks id.

Both keys name the ERPNext document. They expire after 24 hours (the
Entity Map row is committed long before) and are removed when the push's
transaction rolls back. The pull checks the Entity Map first, then this
registry, and only then the "ERPNext <name>" PrivateNote, which a user can
change in QuickBooks.

The registry is only a short-term helper: when Redis is restarted or
unreachable, a lookup finds nothing and a write is skipped (logged), and
the sync goes on with the Entity Map and the PrivateNote.
"""

import frappe

TTL_SECONDS = 24 * 3600
PREFIX = "qb_push_registry"


def post(api, entity, payload, doctype, name, params=None):
	"""
	POST a record to QuickBooks and register it as pushed from an ERPNext
	document, before the push's transaction commits.

	Parameters:
		api (QuickBooksAPI, required): The API client.
		entity (str, required): QuickBooks entity, e.g. "Payment".
		payload (dict, required): The request body.
		doctype (str, required): ERPNext doctype of the pushed document.
		name (str, required): ERPNext name of the pushed document.
		params (dict, optional): Query parameters.

	Returns:
		dict: The saved record ({} when QuickBooks returned none).
	"""
	pending = remember_pending(entity, payload.get("DocNumber"), doctype, name)
	try:
		saved = api.make_request(entity.lower(), method="POST", data=payload, params=params).get(entity) or {}
	except Exception:
		forget(pending)
		raise
	if remember(entity, saved.get("Id"), doctype, name):
		forget(pending)  # the id key replaces it
	return saved


def remember_pending(entity, doc_number, doctype, name):
	"""
	Register a record that is about to be posted, by its DocNumber.

	Parameters:
		entity (str, required): QuickBooks entity.
		doc_number (str, optional): The DocNumber sent. Nothing is saved without one.
		doctype (str, required): ERPNext doctype.
		name (str, required): ERPNext name.

	Returns:
		str | None: The Redis key, for forget().
	"""
	if not doc_number:
		return None
	return _set(_key(entity, "doc", doc_number), doctype, name)


def remember(entity, qbo_id, doctype, name):
	"""
	Register a record that a push has just written, by its QuickBooks id.

	Parameters:
		entity (str, required): QuickBooks entity.
		qbo_id (str, optional): The id QuickBooks returned.
		doctype (str, required): ERPNext doctype.
		name (str, required): ERPNext name.

	Returns:
		str | None: The Redis key.
	"""
	if not qbo_id:
		return None
	return _set(_key(entity, "id", qbo_id), doctype, name)


def remember_deleted(entity, qbo_id, doctype, name):
	"""
	Register a record a push is about to delete while its ERPNext document
	stays submitted (a supplier payment that became an advance). The pull
	of the delete must not cancel that document.

	Parameters:
		entity (str, required): QuickBooks entity.
		qbo_id (str, required): The QuickBooks id.
		doctype (str, required): ERPNext doctype.
		name (str, required): ERPNext name.

	Returns:
		str: The Redis key.
	"""
	return _set(_key(entity, "deleted", qbo_id), doctype, name)


def deleted_by_push(entity, qbo_id):
	"""
	The ERPNext document whose push deleted this QuickBooks record.

	Parameters:
		entity (str, required): QuickBooks entity.
		qbo_id (str, required): The QuickBooks id.

	Returns:
		tuple | None: (doctype, name).
	"""
	value = _get(_key(entity, "deleted", qbo_id))
	return tuple(value) if value else None


def lookup(entity, record):
	"""
	The ERPNext document a push registered for this QuickBooks record.

	Parameters:
		entity (str, required): QuickBooks entity.
		record (dict, required): The QuickBooks record (Id, DocNumber).

	Returns:
		tuple | None: (doctype, name).
	"""
	keys = [_key(entity, "id", record.get("Id"))]
	if record.get("DocNumber"):
		keys.append(_key(entity, "doc", record["DocNumber"]))
	for key in keys:
		value = _get(key)
		if value:
			return tuple(value)
	return None


def pushed_from_erpnext(entity, record, doctypes=("Payment Entry", "Journal Entry")):
	"""
	The ERPNext document a QuickBooks record was pushed from, for a pull that
	found no Entity Map row: the push registry first, the PrivateNote second.

	Parameters:
		entity (str, required): QuickBooks entity.
		record (dict, required): The QuickBooks record.
		doctypes (tuple, optional): Doctypes the PrivateNote name may belong to.

	Returns:
		tuple | None: (doctype, name).
	"""
	from quickbooks_connector.core import refs as qb_refs

	return lookup(entity, record) or qb_refs.pushed_from_erpnext(record, doctypes)


def forget(*keys):
	"""
	Remove registry keys.

	Parameters:
		keys (str): Keys from remember() or remember_pending(); None is ignored.

	Returns:
		None
	"""
	keys = [key for key in keys if key]
	if keys:
		try:
			frappe.cache.delete_value(keys)
		except Exception as e:
			_redis_down("delete", e)


def _set(key, doctype, name):
	"""Save one key and remove it again if the push's transaction rolls back."""
	try:
		frappe.cache.set_value(key, [doctype, name], expires_in_sec=TTL_SECONDS)
	except Exception as e:
		_redis_down("write", e)
		return None
	frappe.db.after_rollback.add(lambda: forget(key))
	return key


def _get(key):
	"""Read one key; None when Redis is not reachable."""
	try:
		return frappe.cache.get_value(key)
	except Exception as e:
		_redis_down("read", e)
		return None


def _redis_down(what, error):
	"""Log a Redis failure once per request; the sync goes on without the registry."""
	if frappe.flags.get("qb_push_registry_logged"):
		return
	frappe.flags.qb_push_registry_logged = True
	try:
		frappe.log_error("QuickBooks push registry", f"Redis {what} failed, Entity Map and PrivateNote used instead: {error}")
	except Exception:
		pass


def _key(entity, kind, value):
	"""Registry key of one record, per QuickBooks company (realm)."""
	from quickbooks_connector.core import entity_map as qb_entity_map

	return f"{PREFIX}:{qb_entity_map.realm_id()}:{entity}:{kind}:{value}"
