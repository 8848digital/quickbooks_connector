# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Customer, Supplier and Item edits ERPNext -> QuickBooks, and the
snapshots both directions use.

What is sent
- Customer / Supplier: display name (also after a document rename), primary
  contact (given / family name, email, phone), billing address, shipping
  address (customers only: a QuickBooks vendor has none), payment terms (Term,
  created or linked by name) and Disabled -> inactive. A supplier also sends
  its 1099 flag and tax ID (masters.contractor, #97).
- Item: Item Code (also after a rename) -> Name, description, standard
  selling price -> UnitPrice, standard buying price -> PurchaseCost, Disabled,
  and for an item made in ERPNext its income account -> IncomeAccountRef
  (qb_item_accounts, #91).

When it is sent
- On save of the record, after a rename, and (in the background) when a
  linked Address, Contact or standard Item Price changes.
- Only what changed: the Entity Map keeps a snapshot (JSON) of the ERPNext
  values and of the QuickBooks values of the last sync. Equal ERPNext
  values: nothing to send; otherwise only the fields that differ are sent.
  The pull uses the QuickBooks snapshot the same way (qb_master_pull).

Conflict: the record changed in QuickBooks since the last sync too. The
creator (Entity Map origin) wins and a Sync Issue "Conflict" keeps both
versions. Origin ERPNext: the push overwrites QuickBooks with the whole
ERPNext version. Origin QuickBooks: nothing is sent and the whole QuickBooks
version is pulled over the ERPNext one.

Example: customer "Bay Gardens" (made in ERPNext) is renamed "Bay Gardens
Ltd" and gets a shipping address. One sparse update sends only DisplayName
and ShipAddr; the Entity Map stores both new snapshots, so the next pull sees
its own change and skips it.
"""

import json

import frappe
from frappe import _
from frappe.utils import cint, flt, strip_html

from quickbooks_connector.masters import contractor
from quickbooks_connector.core.constants import MINOR_VERSION

PARAMS = {"minorversion": MINOR_VERSION}
SPECS = {
	"Customer": frappe._dict(entity="Customer", name_field="customer_name", term_ref="SalesTermRef",
		contact_field="customer_primary_contact", address_field="customer_primary_address", ship=True),
	"Supplier": frappe._dict(entity="Vendor", name_field="supplier_name", term_ref="TermRef",
		contact_field="supplier_primary_contact", address_field="supplier_primary_address", ship=False),
	"Item": frappe._dict(entity="Item"),
}
ADDRESS_KEYS = ("Line1", "Line2", "City", "CountrySubDivisionCode", "PostalCode", "Country")


# ------------------------------------------------------------------ hooks


def on_master_update(doc, method=None):
	"""
	Customer / Supplier / Item saved: send its synced values when they changed.

	Parameters:
		doc (Document, required): The saved record.
		method (str, optional): The hook event.

	Returns:
		None
	"""
	if __skip(doc) or doc.is_new():
		return
	push(doc)


def on_master_rename(doc, method=None, old=None, new=None, merge=False):
	"""
	Customer / Supplier / Item renamed: send the new name. A merge is not
	sent (QuickBooks merges are done in QuickBooks).

	Parameters:
		doc (Document, required): The renamed record.
		method (str, optional): The hook event.
		old (str, optional): The old name.
		new (str, optional): The new name.
		merge (bool, optional): True when merged into an existing record.

	Returns:
		None
	"""
	if __skip(doc):
		return
	if merge:
		from quickbooks_connector.core import issues as qb_issues

		qb_issues.record_failure("Push", _("Not supported yet: merging {0} {1} into {2} in QuickBooks. Merge the two "
			"records in QuickBooks by hand.").format(_(doc.doctype), old, new), entity=SPECS[doc.doctype].entity,
			qbo_id=doc.get("quickbooks_id"), reference_doctype=doc.doctype, reference_name=new, operation="Rename",
			status="Partial", error_type="Validation")
		return
	push(frappe.get_doc(doc.doctype, new or doc.name))  # Item.after_rename sets item_code in the database only


def on_linked_change(doc, method=None):
	"""
	Address or Contact saved or deleted: send each synced Customer / Supplier
	it is linked to, in the background after the commit.

	Parameters:
		doc (Document, required): The Address or Contact.
		method (str, optional): The hook event.

	Returns:
		None
	"""
	if __pull_in_progress(doc):
		return
	for link in doc.get("links") or []:
		if link.link_doctype in ("Customer", "Supplier") and frappe.db.get_value(link.link_doctype, link.link_name, "quickbooks_id"):
			__push_later(link.link_doctype, link.link_name)


def on_item_price_change(doc, method=None):
	"""
	Item Price saved or deleted: send the item when the price list is the
	standard selling or buying list and the item is in QuickBooks.

	Parameters:
		doc (Document, required): The Item Price.
		method (str, optional): The hook event.

	Returns:
		None
	"""
	if __pull_in_progress(doc) or doc.price_list not in price_lists():
		return
	if frappe.db.get_value("Item", doc.item_code, "quickbooks_id"):
		__push_later("Item", doc.item_code)


def push_by_name(record_doctype, record_name):
	"""
	Background job: send one record.

	Parameters:
		record_doctype (str, required): Customer, Supplier or Item.
		record_name (str, required): The record name.

	Returns:
		None
	"""
	if frappe.db.exists(record_doctype, record_name):
		push(frappe.get_doc(record_doctype, record_name))
		frappe.db.commit()


# ------------------------------------------------------------------ push


def push(doc, force=False):
	"""
	Send the synced values of a linked record. Never raises: a failure opens
	a Sync Issue.

	Parameters:
		doc (Document, required): Customer, Supplier or Item with quickbooks_id.
		force (bool, optional): Send even when unchanged, without the conflict
			check (the pull uses it when ERPNext wins a conflict).

	Returns:
		str: "sent", "unchanged", "conflict", "skipped" or "failed".
	"""
	from quickbooks_connector.core import issues as qb_issues
	from quickbooks_connector.core.settings import get_settings

	spec = SPECS[doc.doctype]
	if not doc.get("quickbooks_id") or not get_settings().is_connected:
		return "skipped"
	try:
		outcome = __push(doc, spec, force)
	except Exception as e:
		frappe.clear_messages()
		qb_issues.record_failure("Push", __failure_message(doc, spec, e), entity=spec.entity, qbo_id=doc.quickbooks_id,
			reference_doctype=doc.doctype, reference_name=doc.name, operation="Update",
			details={"error": str(e), "traceback": frappe.get_traceback()})
		return "failed"
	return outcome


def __push(doc, spec, force):
	"""
	The push itself (see push()).

	Parameters:
		doc (Document, required): The record.
		spec (dict, required): Its SPECS entry.
		force (bool, required): See push().

	Returns:
		str: The outcome.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.core import issues as qb_issues
	from quickbooks_connector.core import push_lock as qb_push_lock
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.masters.push import post_master, report_inactive_blocked

	qb_push_lock.hold(doc.doctype, doc.name, fresh=False)
	values = normalize(erp_values(doc))
	row = qb_entity_map.get(spec.entity, doc.quickbooks_id)
	before = snapshot(row, "erp", values)
	if not force and before == values:
		return "unchanged"
	api = QuickBooksAPI()
	current = api.make_request(f"{spec.entity.lower()}/{doc.quickbooks_id}", params=PARAMS)[spec.entity]
	keys = None if force or before is None else changed_keys(before, values)
	qbo_now = normalize(qbo_values(spec.entity, current))
	qbo_before = snapshot(row, "qbo", qbo_now)
	if not force and qbo_before is not None and qbo_before != qbo_now:
		if record_conflict("Push", doc, spec.entity, values, current, row.origin) == "QuickBooks":
			__pull_later(spec.entity, doc.quickbooks_id)
			return "conflict"
		keys = None  # ERPNext wins: its whole version
	payload = __payload(doc, spec, values, current, api, keys, origin=row.origin if row else None, before=before)
	saved, blocked = post_master(api, spec.entity, payload, doc)
	qb_entity_map.record(doc.doctype, doc.name, spec.entity, saved, "Push")
	set_snapshots(spec.entity, doc.quickbooks_id, values, saved)
	if blocked:
		report_inactive_blocked(doc, spec.entity, blocked)
	else:
		qb_issues.resolve("Push", reference_doctype=doc.doctype, reference_name=doc.name)
	return "sent"


def __payload(doc, spec, values, current, api, keys=None, origin=None, before=None):
	"""
	The QuickBooks update: sparse for a customer / vendor, full for an item
	(QuickBooks needs Name and Type on item updates). Only the fields in keys
	change (all when keys is None).

	Parameters:
		doc (Document, required): The record.
		spec (dict, required): Its SPECS entry.
		values (dict, required): erp_values(doc).
		current (dict, required): The QuickBooks record now.
		api (QuickBooksAPI, required): QuickBooks client.
		keys (list, optional): The erp_values() keys to send.
		origin (str, optional): Entity Map origin of the record. The income
			account of an item is sent only for an item made in ERPNext (#91).
		before (dict, optional): The ERPNext snapshot of the last sync; a
			vendor's tax ID is sent only when it changed since (#97).

	Returns:
		dict: The payload.
	"""
	from quickbooks_connector.masters import item_accounts as qb_item_accounts

	want = lambda key: keys is None or key in keys
	if spec.entity == "Item":
		payload = {k: v for k, v in current.items() if k != "MetaData"}
		if want("name"):
			payload["Name"] = values["name"]
		if want("disabled"):
			payload["Active"] = not values["disabled"]
		if want("description") and values["description"]:
			payload["Description"] = values["description"]
			if cint(doc.get("is_purchase_item")):
				payload["PurchaseDesc"] = values["description"][:1000]
		for field, key in (("UnitPrice", "price"), ("PurchaseCost", "cost")):
			if want(key) and values[key] is not None:
				payload[field] = values[key]
		if want("income") and origin == "ERPNext" and not qb_item_accounts.is_charge_item(doc.name) \
			and payload.get("IncomeAccountRef"):
			income = qb_item_accounts.qbo_income_id(api, api.settings, doc.name)
			if income:
				payload["IncomeAccountRef"] = {"value": income}
		return payload
	payload = {"Id": str(current["Id"]), "SyncToken": str(current["SyncToken"]), "sparse": True}
	if want("name"):
		payload["DisplayName"] = values["name"]
		if doc.get(f"{doc.doctype.lower()}_type") == "Company":
			payload["CompanyName"] = values["name"]
	if want("disabled"):
		payload["Active"] = not values["disabled"]
	for field, key in (("GivenName", "given"), ("FamilyName", "family")):
		if want(key) and values[key]:
			payload[field] = values[key][:100]
	if want("email") and values["email"]:
		payload["PrimaryEmailAddr"] = {"Address": values["email"]}
	if want("phone") and values["phone"]:
		payload["PrimaryPhone"] = {"FreeFormNumber": values["phone"]}
	if want("bill") and values["bill"]:
		payload["BillAddr"] = values["bill"]
	if spec.ship and want("ship") and values["ship"]:
		payload["ShipAddr"] = values["ship"]
	if want("terms"):
		__add_terms(doc, spec, values, payload, api)
	if spec.entity == "Vendor":
		contractor.add_to_payload(payload, doc, want, before)
	__check_currency(doc, spec, values, current)
	return payload


def __add_terms(doc, spec, values, payload, api):
	"""
	Add the Term reference of the payment terms; a term QuickBooks can't hold
	opens a Sync Issue and the other changes are still sent.

	Parameters:
		doc (Document, required): The customer or supplier.
		spec (dict, required): Its SPECS entry.
		values (dict, required): erp_values(doc).
		payload (dict, required): The payload, changed in place.
		api (QuickBooksAPI, required): QuickBooks client.

	Returns:
		None
	"""
	from quickbooks_connector.core import issues as qb_issues
	from quickbooks_connector.masters import terms as qb_terms

	if not values["terms"]:
		return
	try:
		payload[spec.term_ref] = qb_terms.term_ref(api, values["terms"])
	except qb_terms.NotSupported as e:
		qb_issues.record_failure("Push", str(e), entity=spec.entity, qbo_id=doc.quickbooks_id, reference_doctype=doc.doctype,
			reference_name=doc.name, operation="Update", status="Partial", error_type="Validation")


def __check_currency(doc, spec, values, current):
	"""
	QuickBooks fixes the currency of a customer / vendor at creation: a
	different ERPNext currency opens a Sync Issue.

	Parameters:
		doc (Document, required): The customer or supplier.
		spec (dict, required): Its SPECS entry.
		values (dict, required): erp_values(doc).
		current (dict, required): The QuickBooks record now.

	Returns:
		None
	"""
	from quickbooks_connector.core import issues as qb_issues

	qbo_currency = (current.get("CurrencyRef") or {}).get("value")
	if values["currency"] and qbo_currency and values["currency"] != qbo_currency:
		qb_issues.record_failure("Push", _("Not supported yet: changing the currency of {0} {1} from {2} to {3}. "
			"QuickBooks keeps the currency a customer or vendor was created with.").format(
			_(doc.doctype), doc.name, qbo_currency, values["currency"]), entity=spec.entity, qbo_id=doc.quickbooks_id,
			reference_doctype=doc.doctype, reference_name=doc.name, operation="Update", status="Partial",
			error_type="Validation")


def __failure_message(doc, spec, error):
	"""
	The Sync Issue text of a failed push; a duplicate name gets clear advice.

	Parameters:
		doc (Document, required): The record.
		spec (dict, required): Its SPECS entry.
		error (Exception, required): The error.

	Returns:
		str
	"""
	from quickbooks_connector.masters.ensure import DUPLICATE_NAME_CODE

	text = str(error)
	if DUPLICATE_NAME_CODE in text or "name is being used" in text.lower() or "duplicate name" in text.lower():
		return _("Could not rename QuickBooks {0} {1} to \"{2}\": the name is already used by another QuickBooks customer, "
			"vendor or employee. Change the name in ERPNext or in QuickBooks, then Retry.").format(
			spec.entity, doc.quickbooks_id, erp_values(doc)["name"])
	return _("Could not update QuickBooks {0} {1}: {2}").format(spec.entity, doc.quickbooks_id, error)


# ------------------------------------------------------------------ values


def erp_values(doc):
	"""
	The ERPNext values the sync keeps equal, in QuickBooks form.

	Parameters:
		doc (Document, required): Customer, Supplier or Item.

	Returns:
		dict: Plain values (the snapshot).
	"""
	from quickbooks_connector.masters.ensure import qb_name

	if doc.doctype == "Item":
		selling, buying = price_lists()
		return {
			"name": qb_name(doc.item_code or doc.name),
			"description": (strip_html(doc.get("description") or "").strip() or doc.get("item_name") or "")[:4000],
			"price": item_price(doc.name, selling),
			"cost": item_price(doc.name, buying),
			"disabled": bool(cint(doc.get("disabled"))),
			"income": __income_account(doc),
		}
	spec = SPECS[doc.doctype]
	contact = __contact(doc, spec)
	return {
		"name": qb_name(doc.get(spec.name_field) or doc.name),
		"given": contact.get("first_name") or "",
		"family": contact.get("last_name") or "",
		"email": contact.get("email_id") or doc.get("email_id") or "",
		"phone": contact.get("mobile_no") or contact.get("phone") or doc.get("mobile_no") or "",
		"bill": __address(doc, spec, shipping=False),
		"ship": __address(doc, spec, shipping=True) if spec.ship else {},
		"terms": doc.get("payment_terms") or "",
		"disabled": bool(cint(doc.get("disabled"))),
		"currency": doc.get("default_currency") or "",
		**(contractor.erp_values(doc) if doc.doctype == "Supplier" else {}),
	}


def __income_account(doc):
	"""
	The item's ERPNext income account for the connector's company (#91).

	Parameters:
		doc (Document, required): The Item.

	Returns:
		str: The account, or "".
	"""
	from quickbooks_connector.masters import item_accounts as qb_item_accounts
	from quickbooks_connector.core.settings import get_settings

	return qb_item_accounts.erpnext_income_account(doc.name, get_settings().company) or ""


def qbo_values(entity, record):
	"""
	The QuickBooks values the sync keeps equal.

	Parameters:
		entity (str, required): Customer, Vendor or Item.
		record (dict, required): The QuickBooks record.

	Returns:
		dict: Plain values (the snapshot).
	"""
	if entity == "Item":
		return {"name": record.get("Name"), "description": record.get("Description") or "",
			"price": flt(record.get("UnitPrice")), "cost": flt(record.get("PurchaseCost")), "active": record.get("Active", True),
			"income": str((record.get("IncomeAccountRef") or {}).get("value") or "")}
	address = lambda key: {k: (record.get(key) or {}).get(k) for k in ADDRESS_KEYS if (record.get(key) or {}).get(k)}
	return {
		"name": record.get("DisplayName"),
		"given": record.get("GivenName") or "",
		"family": record.get("FamilyName") or "",
		"email": (record.get("PrimaryEmailAddr") or {}).get("Address") or "",
		"phone": (record.get("PrimaryPhone") or {}).get("FreeFormNumber") or "",
		"bill": address("BillAddr"),
		"ship": address("ShipAddr"),
		"terms": ((record.get("SalesTermRef") or record.get("TermRef")) or {}).get("value") or "",
		"active": record.get("Active", True),
		**(contractor.qbo_values(record) if entity == "Vendor" else {}),
	}


def normalize(values):
	"""
	Values as they are stored in a snapshot (JSON types only).

	Parameters:
		values (dict, required): erp_values() or qbo_values().

	Returns:
		dict
	"""
	return json.loads(json.dumps(values, sort_keys=True, default=str))


def snapshot(row, side, current=None):
	"""
	The values one system held at the last sync, or None before the first.
	A key the snapshot does not have yet (a value synced since a later
	version, such as an item's income account) takes the current value, so
	it is not seen as a change.

	Parameters:
		row (Document, optional): The Entity Map row.
		side (str, required): "erp" or "qbo".
		current (dict, optional): The values now, for the missing keys.

	Returns:
		dict | None
	"""
	raw = row.get(f"{side}_snapshot") if row else None
	if not raw:
		return None
	values = json.loads(raw)
	for key, value in (current or {}).items():
		values.setdefault(key, value)
	return values


def changed_keys(before, now):
	"""
	The keys whose value differs between two snapshots.

	Parameters:
		before (dict, required): The older values.
		now (dict, required): The newer values.

	Returns:
		list
	"""
	return [key for key in now if before.get(key) != now[key]]


def set_snapshots(entity, qbo_id, values, record):
	"""
	Store the values both systems now hold (after a push or a pull).

	Parameters:
		entity (str, required): Customer, Vendor or Item.
		qbo_id (str, required): The QuickBooks id.
		values (dict, required): erp_values() of the ERPNext record.
		record (dict, required): The QuickBooks record.

	Returns:
		None
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	row = qb_entity_map.get(entity, qbo_id)
	if row:
		frappe.db.set_value(qb_entity_map.DOCTYPE, row.name, {
			"erp_snapshot": json.dumps(normalize(values), sort_keys=True),
			"qbo_snapshot": json.dumps(normalize(qbo_values(entity, record)), sort_keys=True)}, update_modified=False)


def record_conflict(direction, doc, entity, values, record, origin):
	"""
	Open a "Conflict" Sync Issue with both versions.

	Parameters:
		direction (str, required): "Push" or "Pull" (who found it).
		doc (Document, required): The ERPNext record.
		entity (str, required): Customer, Vendor or Item.
		values (dict, required): erp_values(doc).
		record (dict, required): The QuickBooks record.
		origin (str, required): Entity Map origin ("ERPNext" or "QuickBooks").

	Returns:
		str: The winner: "ERPNext" or "QuickBooks".
	"""
	from quickbooks_connector.core import issues as qb_issues

	winner = "QuickBooks" if origin == "QuickBooks" else "ERPNext"
	qb_issues.record_failure(direction, _("{0} {1} changed in ERPNext and in QuickBooks since the last sync. The record "
		"was created in {2}, so the {2} version was kept and the other side overwritten. Both versions are in Details.").format(
		_(doc.doctype), doc.name, winner), entity=entity, qbo_id=doc.get("quickbooks_id"), reference_doctype=doc.doctype,
		reference_name=doc.name, operation="Update", status="Partial", error_type="Conflict",
		details={"winner": winner, "erpnext": values, "quickbooks": qbo_values(entity, record)})
	return winner


def price_lists():
	"""
	(selling price list, buying price list) in the company currency, the
	currency of QuickBooks prices: the standard list of Selling / Buying
	Settings when it has that currency, else the connector's list
	("QuickBooks Selling USD").

	Returns:
		tuple
	"""
	from quickbooks_connector.pull import documents as pull_docs
	from quickbooks_connector.core.settings import get_settings

	home = frappe.get_cached_value("Company", get_settings().company, "default_currency")
	out = []
	for settings_doctype, field, selling in (("Selling Settings", "selling_price_list", True),
			("Buying Settings", "buying_price_list", False)):
		standard = frappe.db.get_single_value(settings_doctype, field)
		if standard and frappe.db.get_value("Price List", standard, "currency") == home:
			out.append(standard)
		else:
			out.append(pull_docs.price_list(home, selling))
	return tuple(out)


def item_price(item_code, price_list):
	"""
	Rate of the item in a price list (no customer / supplier), or None.

	Parameters:
		item_code (str, required): The item.
		price_list (str, required): The price list.

	Returns:
		float | None
	"""
	rate = frappe.db.get_value("Item Price", {"item_code": item_code, "price_list": price_list,
		"customer": ["is", "not set"], "supplier": ["is", "not set"]}, "price_list_rate", order_by="modified desc")
	return flt(rate) if rate is not None else None


# ------------------------------------------------------------------ helpers


def __contact(doc, spec):
	"""
	The primary contact of a customer / supplier as a dict ({} if none).

	Parameters:
		doc (Document, required): The customer or supplier.
		spec (dict, required): Its SPECS entry.

	Returns:
		dict
	"""
	from frappe.contacts.doctype.contact.contact import get_default_contact

	name = doc.get(spec.contact_field) or get_default_contact(doc.doctype, doc.name)
	if not name:
		return {}
	return frappe.db.get_value("Contact", name, ["first_name", "last_name", "email_id", "mobile_no", "phone"], as_dict=True) or {}


def __address(doc, spec, shipping):
	"""
	The QuickBooks form of the billing or shipping address ({} if none).

	Parameters:
		doc (Document, required): The customer or supplier.
		spec (dict, required): Its SPECS entry.
		shipping (bool, required): True for the shipping address.

	Returns:
		dict
	"""
	from frappe.contacts.doctype.address.address import get_default_address

	from quickbooks_connector.core.settings import get_settings
	from quickbooks_connector.core.address import bill_addr

	name = shipping_address(doc.doctype, doc.name) if shipping else (
		doc.get(spec.address_field) or get_default_address(doc.doctype, doc.name))
	if not name:
		return {}
	return bill_addr(frappe.db.get_value("Address", name, "*", as_dict=True), get_settings())


def shipping_address(doctype, name):
	"""
	The shipping address of a party: "Preferred Shipping Address" ticked,
	else address type Shipping.

	Parameters:
		doctype (str, required): Customer or Supplier.
		name (str, required): The party.

	Returns:
		str | None: The Address name.
	"""
	rows = frappe.db.sql("""select a.name from `tabAddress` a join `tabDynamic Link` l on l.parent = a.name
		and l.parenttype = 'Address' where l.link_doctype = %s and l.link_name = %s and a.disabled = 0
		and (a.is_shipping_address = 1 or a.address_type = 'Shipping')
		order by a.is_shipping_address desc, a.modified desc limit 1""", (doctype, name))
	return rows[0][0] if rows else None


def __skip(doc):
	"""
	True when a save must not be sent: made by the pull, or not linked.

	Parameters:
		doc (Document, required): The record.

	Returns:
		bool
	"""
	return __pull_in_progress(doc) or not doc.get("quickbooks_id")


def __pull_in_progress(doc):
	"""
	True while the pull writes (loop guard).

	Parameters:
		doc (Document, required): The document being saved.

	Returns:
		bool
	"""
	from quickbooks_connector.core.doc_hooks import pull_in_progress

	return pull_in_progress(doc)


def __push_later(doctype, name):
	"""
	Queue push_by_name after the commit (one job per record at a time).

	Parameters:
		doctype (str, required): Customer, Supplier or Item.
		name (str, required): The record name.

	Returns:
		None
	"""
	from quickbooks_connector.core import push_lock as qb_push_lock

	# skipped only while a job for the record still waits; never dropped once started (gap audit G3)
	qb_push_lock.queue(doctype, name, "quickbooks_connector.masters.sync_push.push_by_name", record_doctype=doctype,
		record_name=name)


def __pull_later(entity, qbo_id):
	"""
	Queue a pull of one QuickBooks record after the commit (conflict won by
	QuickBooks).

	Parameters:
		entity (str, required): Customer, Vendor or Item.
		qbo_id (str, required): The QuickBooks id.

	Returns:
		None
	"""
	frappe.enqueue("quickbooks_connector.masters.sync_pull.pull_one", queue="short", entity=entity, qbo_id=qbo_id,
		enqueue_after_commit=True)
