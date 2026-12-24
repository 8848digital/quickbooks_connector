# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Customer, Vendor and Item edits QuickBooks -> ERPNext, for records that are
already linked (new records still go through api.create_or_update_*).

What is applied
- Customer / Vendor: DisplayName -> customer_name / supplier_name (the
  document is renamed too only when "Rename ERPNext documents from
  QuickBooks" is on), BillAddr -> billing Address, ShipAddr -> shipping
  Address, GivenName / FamilyName / email / phone -> primary Contact, Term ->
  Payment Terms Template, Active -> Disabled; a vendor's 1099 flag and tax
  ID (never a masked one: masters.contractor, #97).
- Item: Name -> item_name (the Item Code is renamed only with the same
  setting), Description, UnitPrice -> standard selling Item Price, Active,
  and for an item made in QuickBooks IncomeAccountRef -> the Item Default
  income account (qb_item_accounts, #91).
- ERPNext-only fields stay as they are (group, territory, credit limit, item
  group, UOM, stock flag, valuation).

Only what changed in QuickBooks is applied, using the Entity Map snapshots
(see qb_master_sync): equal QuickBooks values = nothing changed (or our own
push): skipped. Before the first snapshot, only values QuickBooks has are
filled in; nothing is cleared. Changed in both systems = conflict: the
creator's whole version wins.

Example: "Bay Gardens" is renamed "Bay Gardens Ltd" in QuickBooks. With the
setting off, the pull sets customer_name only; with it on, the Customer is
renamed to "Bay Gardens Ltd" as well.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, strip_html

from quickbooks_connector.masters import sync_push as ms
from quickbooks_connector.masters import contractor
from quickbooks_connector.core.constants import MINOR_VERSION

DOCTYPES = {"Customer": "Customer", "Vendor": "Supplier", "Item": "Item"}


def linked(entity, qbo_id):
	"""
	The ERPNext record linked to a QuickBooks Customer / Vendor / Item.

	Parameters:
		entity (str, required): Customer, Vendor or Item.
		qbo_id (str, required): The QuickBooks id.

	Returns:
		str | None: The record name.
	"""
	return frappe.db.get_value(DOCTYPES[entity], {"quickbooks_id": str(qbo_id)}, "name")


def pull_one(entity, qbo_id):
	"""
	Background job: read one QuickBooks record and apply it (a conflict won
	by QuickBooks).

	Parameters:
		entity (str, required): Customer, Vendor or Item.
		qbo_id (str, required): The QuickBooks id.

	Returns:
		str: The outcome.
	"""
	from quickbooks_connector.core.client import QuickBooksAPI

	record = QuickBooksAPI().make_request(f"{entity.lower()}/{qbo_id}", params={"minorversion": MINOR_VERSION})[entity]
	name = linked(entity, qbo_id)
	outcome = update_existing(entity, record, name, force=True) if name else "skipped"
	frappe.db.commit()
	return outcome


def update_existing(entity, record, name, force=False):
	"""
	Apply what changed in a QuickBooks record to its linked ERPNext record.

	Parameters:
		entity (str, required): Customer, Vendor or Item.
		record (dict, required): The QuickBooks record.
		name (str, required): The linked ERPNext record.
		force (bool, optional): Apply the whole record, without the skip /
			conflict checks (a conflict won by QuickBooks).

	Returns:
		str: "updated", "skipped" or "conflict".
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	doctype = DOCTYPES[entity]
	row = qb_entity_map.get(entity, record["Id"])
	doc = frappe.get_doc(doctype, name)
	now = ms.normalize(ms.qbo_values(entity, record))
	before = ms.snapshot(row, "qbo", now)
	if not force and before == now:
		return "skipped"  # unchanged in QuickBooks since the last sync (or our own push)
	keys = None if force else (ms.changed_keys(before, now) if before is not None else first_sync_keys(now))
	erp_now = ms.normalize(ms.erp_values(doc))
	erp_before = ms.snapshot(row, "erp", erp_now)
	if not force and before is not None and erp_before is not None and erp_before != erp_now:
		if ms.record_conflict("Pull", doc, entity, ms.erp_values(doc), record, row.origin) == "ERPNext":
			ms.push(doc, force=True)
			return "conflict"
		keys = None  # QuickBooks wins: its whole version
	previous = frappe.flags.in_quickbooks_pull
	frappe.flags.in_quickbooks_pull = True  # loop guard for the Address / Contact / Item Price hooks
	try:
		doc = __apply(entity, doc, record, keys, origin=row.origin if row else None)
	finally:
		frappe.flags.in_quickbooks_pull = previous
	qb_entity_map.record(doctype, doc.name, entity, record, "Pull")
	ms.set_snapshots(entity, record["Id"], ms.erp_values(doc), record)
	return "updated"


def first_sync_keys(values):
	"""
	Keys a first sync (no snapshot yet) applies: those QuickBooks has a value
	for, and Active. Nothing is cleared in ERPNext.

	Parameters:
		values (dict, required): qbo_values() of the record.

	Returns:
		list
	"""
	return [key for key, value in values.items() if key == "active" or value not in (None, "", {}, 0, 0.0)]


def __apply(entity, doc, record, keys=None, origin=None):
	"""
	Write the QuickBooks values to the ERPNext record and its linked records.

	Parameters:
		entity (str, required): Customer, Vendor or Item.
		doc (Document, required): The ERPNext record.
		record (dict, required): The QuickBooks record.
		keys (list, optional): The qbo_values() keys to apply (all when None).
		origin (str, optional): Entity Map origin. An item's income account is
			applied only for an item made in QuickBooks (#91).

	Returns:
		Document: The record, reloaded (its name may have changed).
	"""
	want = lambda key: keys is None or key in keys
	if entity == "Item":
		if want("name"):
			doc = __rename(doc, record.get("Name"), "item_name", ms.erp_values(doc)["name"])
		__item_fields(doc, record, want)
		__save(doc)
		if want("price"):
			__selling_price(doc.name, record.get("UnitPrice"))
		if want("income") and origin == "QuickBooks":
			__income_account(doc, record)
		return frappe.get_doc("Item", doc.name)
	spec = ms.SPECS[doc.doctype]
	if want("name"):
		doc = __rename(doc, record.get("DisplayName"), spec.name_field, doc.get(spec.name_field))
	if want("active"):
		doc.disabled = 0 if record.get("Active", True) else 1
	if entity == "Vendor":
		contractor.apply_pulled(doc, record, want)
	if want("terms"):
		__terms(doc, spec, entity, record)
	__save(doc)
	if want("bill"):
		__address(doc, spec, record.get("BillAddr"), shipping=False)
	if spec.ship and want("ship"):
		__address(doc, spec, record.get("ShipAddr"), shipping=True)
	if any(want(key) for key in ("given", "family", "email", "phone")):
		__contact(doc, spec, record, want)
	return frappe.get_doc(doc.doctype, doc.name)


# ------------------------------------------------------------------ name


def __rename(doc, qbo_name, name_field, current):
	"""
	A name changed in QuickBooks: set the name field, and rename the
	document when the setting says so and the new name is free.

	Parameters:
		doc (Document, required): The ERPNext record.
		qbo_name (str, required): The QuickBooks DisplayName / Name.
		name_field (str, required): customer_name, supplier_name or item_name.
		current (str, required): The name the sync compares with (QuickBooks form).

	Returns:
		Document: The record (reloaded when renamed).
	"""
	from quickbooks_connector.core.settings import get_settings
	from quickbooks_connector.masters.ensure import qb_name

	if not qbo_name or qbo_name == current:
		return doc
	doc.set(name_field, qbo_name)
	if not cint(get_settings().get("rename_documents_from_quickbooks")) or qb_name(doc.name) == qbo_name:
		return doc
	if frappe.db.exists(doc.doctype, qbo_name):
		__partial(doc, _("{0} {1} was renamed \"{2}\" in QuickBooks, but {0} \"{2}\" already exists in ERPNext. Only the "
			"name field was changed.").format(_(doc.doctype), doc.name, qbo_name), "Validation")
		return doc
	__save(doc)
	new = frappe.rename_doc(doc.doctype, doc.name, qbo_name, show_alert=False)
	renamed = frappe.get_doc(doc.doctype, new)
	if doc.doctype == "Item":
		renamed.item_name = qbo_name
	renamed.flags.from_quickbooks = True
	return renamed


# ------------------------------------------------------------------ party


def __terms(doc, spec, entity, record):
	"""
	QuickBooks Term -> Payment Terms Template (created by name if needed).

	Parameters:
		doc (Document, required): The customer or supplier.
		spec (dict, required): Its SPECS entry.
		entity (str, required): Customer or Vendor.
		record (dict, required): The QuickBooks record.

	Returns:
		None
	"""
	from quickbooks_connector.masters import terms as qb_terms
	from quickbooks_connector.core.client import QuickBooksAPI

	ref = record.get(spec.term_ref)
	if not ref or not ref.get("value"):
		doc.payment_terms = None
		return
	try:
		doc.payment_terms = qb_terms.template_for(QuickBooksAPI(), ref)
	except qb_terms.NotSupported as e:
		__partial(doc, str(e), "Validation")


def __address(doc, spec, qbo_address, shipping):
	"""
	BillAddr / ShipAddr -> the party's billing / shipping Address (updated or
	created). An address without street or city is not imported (Sync Issue).

	Parameters:
		doc (Document, required): The customer or supplier.
		spec (dict, required): Its SPECS entry.
		qbo_address (dict, optional): The QuickBooks address.
		shipping (bool, required): True for the shipping address.

	Returns:
		None
	"""
	from frappe.contacts.doctype.address.address import get_default_address

	from quickbooks_connector.core.settings import get_settings
	from quickbooks_connector.core.address import normalize_country

	if not qbo_address or not any(qbo_address.get(k) for k in ms.ADDRESS_KEYS):
		return
	if not qbo_address.get("Line1") or not qbo_address.get("City"):
		__partial(doc, _("The {0} address of {1} {2} in QuickBooks has no street or city, so it was not imported.").format(
			_("shipping") if shipping else _("billing"), _(doc.doctype), doc.name), "Missing Mapping")
		return
	values = {"address_line1": qbo_address.get("Line1"), "address_line2": qbo_address.get("Line2") or "",
		"city": qbo_address.get("City"), "state": qbo_address.get("CountrySubDivisionCode") or "",
		"pincode": qbo_address.get("PostalCode") or "",
		"country": normalize_country(qbo_address.get("Country"), get_settings()),
		"address_type": "Shipping" if shipping else "Billing"}
	values["is_shipping_address" if shipping else "is_primary_address"] = 1
	name = ms.shipping_address(doc.doctype, doc.name) if shipping else (
		doc.get(spec.address_field) or get_default_address(doc.doctype, doc.name))
	if name:
		address = frappe.get_doc("Address", name)
		if all(str(address.get(k) or "") == str(v or "") for k, v in values.items()):
			return
		address.update(values)
	else:
		address = frappe.get_doc({"doctype": "Address", "address_title": doc.get(spec.name_field) or doc.name, **values,
			"links": [{"link_doctype": doc.doctype, "link_name": doc.name}]})
	address.flags.from_quickbooks = True
	address.flags.ignore_permissions = True
	address.save()
	if not shipping and not doc.get(spec.address_field):
		frappe.db.set_value(doc.doctype, doc.name, spec.address_field, address.name, update_modified=False)


def __contact(doc, spec, record, want):
	"""
	GivenName / FamilyName / email / phone -> the party's primary Contact
	(updated, or created and made primary). Only the wanted fields change.

	Parameters:
		doc (Document, required): The customer or supplier.
		spec (dict, required): Its SPECS entry.
		record (dict, required): The QuickBooks record.
		want (callable, required): want(key) -> True when key is applied.

	Returns:
		None
	"""
	from frappe.contacts.doctype.contact.contact import get_default_contact

	q = ms.qbo_values(DOCTYPE_ENTITY[doc.doctype], record)
	q = {key: q[key] if want(key) else "" for key in ("given", "family", "email", "phone")}
	if not any(q.values()):
		return
	name = doc.get(spec.contact_field) or get_default_contact(doc.doctype, doc.name)
	contact = frappe.get_doc("Contact", name) if name else frappe.get_doc({"doctype": "Contact",
		"links": [{"link_doctype": doc.doctype, "link_name": doc.name}], "is_primary_contact": 1})
	first = q["given"] or contact.first_name or doc.get(spec.name_field) or doc.name
	last = q["family"] if want("family") else (contact.last_name or "")
	if name and (contact.first_name, contact.last_name or "", contact.email_id or "", contact.mobile_no or "") == (
			first, last, q["email"] or contact.email_id or "", q["phone"] or contact.mobile_no or ""):
		return
	contact.first_name, contact.last_name = first, last
	if q["email"]:
		__primary_row(contact, "email_ids", "email_id", q["email"], "is_primary")
	if q["phone"]:
		__primary_row(contact, "phone_nos", "phone", q["phone"], "is_primary_mobile_no")
	contact.flags.from_quickbooks = True
	contact.flags.ignore_permissions = True
	contact.save()
	if not doc.get(spec.contact_field):
		frappe.db.set_value(doc.doctype, doc.name, spec.contact_field, contact.name, update_modified=False)


def __primary_row(contact, table, field, value, primary_flag):
	"""
	Set the primary email / phone row of a Contact.

	Parameters:
		contact (Document, required): The Contact.
		table (str, required): email_ids or phone_nos.
		field (str, required): email_id or phone.
		value (str, required): The new value.
		primary_flag (str, required): is_primary or is_primary_mobile_no.

	Returns:
		None
	"""
	rows = contact.get(table) or []
	row = next((r for r in rows if r.get(primary_flag)), None) or next((r for r in rows if r.get(field) == value), None)
	if row:
		row.set(field, value)
		row.set(primary_flag, 1)
	else:
		contact.append(table, {field: value, primary_flag: 1})


# ------------------------------------------------------------------ item


def __item_fields(doc, record, want):
	"""
	QuickBooks Description and Active -> the Item (the wanted ones).

	Parameters:
		doc (Document, required): The Item.
		record (dict, required): The QuickBooks Item.
		want (callable, required): want(key) -> True when key is applied.

	Returns:
		None
	"""
	description = record.get("Description") or ""
	if want("description") and description and description != strip_html(doc.description or "").strip():
		doc.description = description
	if want("active"):
		doc.disabled = 0 if record.get("Active", True) else 1


def __income_account(doc, record):
	"""
	QuickBooks IncomeAccountRef -> the Item Default income account of the
	company, for an item made in QuickBooks (#91). A charge item is left
	alone.

	Parameters:
		doc (Document, required): The Item.
		record (dict, required): The QuickBooks Item.

	Returns:
		None
	"""
	from types import SimpleNamespace

	from quickbooks_connector.masters import item_accounts as qb_item_accounts
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings

	ref = (record.get("IncomeAccountRef") or {}).get("value")
	if not ref or qb_item_accounts.is_charge_item(doc.name):
		return
	company = get_settings().company
	account = qb_item_accounts.erpnext_account_for(SimpleNamespace(company=company, api=QuickBooksAPI()), ref)
	if account:
		qb_item_accounts.set_item_income_account(doc.name, company, account)


def __selling_price(item_code, unit_price):
	"""
	QuickBooks UnitPrice -> the standard selling Item Price.

	Parameters:
		item_code (str, required): The Item.
		unit_price (float, optional): The QuickBooks UnitPrice.

	Returns:
		None
	"""
	if unit_price is None:
		return
	selling = ms.price_lists()[0]
	if ms.item_price(item_code, selling) == flt(unit_price):
		return
	name = frappe.db.get_value("Item Price", {"item_code": item_code, "price_list": selling,
		"customer": ["is", "not set"], "supplier": ["is", "not set"]}, "name", order_by="modified desc")
	price = frappe.get_doc("Item Price", name) if name else frappe.get_doc({"doctype": "Item Price",
		"item_code": item_code, "price_list": selling})
	price.price_list_rate = flt(unit_price)
	price.flags.from_quickbooks = True
	price.flags.ignore_permissions = True
	price.save()


# ------------------------------------------------------------------ helpers


DOCTYPE_ENTITY = {doctype: entity for entity, doctype in DOCTYPES.items()}


def __save(doc):
	"""
	Save a record changed by the pull (no push back).

	Parameters:
		doc (Document, required): The record.

	Returns:
		None
	"""
	doc.flags.from_quickbooks = True
	doc.flags.ignore_permissions = True
	doc.save()


def __partial(doc, message, error_type):
	"""
	A Partial pull Sync Issue on the record (the rest of the record synced).

	Parameters:
		doc (Document, required): The ERPNext record.
		message (str, required): What was not applied and why.
		error_type (str, required): The Sync Issue error type.

	Returns:
		None
	"""
	from quickbooks_connector.core import issues as qb_issues

	qb_issues.record_failure("Pull", message, entity=DOCTYPE_ENTITY[doc.doctype], qbo_id=doc.get("quickbooks_id"),
		reference_doctype=doc.doctype, reference_name=doc.name, operation="Update", status="Partial",
		error_type=error_type)
