# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Employees, both ways (#104): the shared part.

| ERPNext Employee                          | QuickBooks Employee                   |
|-------------------------------------------|---------------------------------------|
| first_name / middle_name / last_name      | GivenName / MiddleName / FamilyName   |
| employee_name                             | DisplayName                           |
| preferred email (company, else personal)  | PrimaryEmailAddr                      |
| cell_number                               | PrimaryPhone                          |
| current_address (free text)               | PrimaryAddr Line1..Line5              |
| status Active / other (relieving_date)    | Active (ReleasedDate)                 |
| employee_number, else the employee ID     | EmployeeNumber                        |

Same rules as customers and suppliers (masters.sync_push): both sides keep a
snapshot in the Entity Map row, only changed fields are sent, and a change
on both sides opens a Conflict Sync Issue where the side that created the
record wins. The link is the Entity Map row (entity Employee); there is no
quickbooks_id field on Employee.

This file holds the values, payloads and links both directions use;
employee_push sends, employee_pull applies. Payroll is not in the QuickBooks
API.
"""

import json

import frappe
from frappe import _
from frappe.utils import getdate

from quickbooks_connector.core.constants import MINOR_VERSION

DOCTYPE = "Employee"
ENTITY = "Employee"
PARAMS = {"minorversion": MINOR_VERSION}
ADDRESS_LINES = ("Line1", "Line2", "Line3", "Line4", "Line5")
ADDRESS_TAIL = ("City", "CountrySubDivisionCode", "PostalCode", "Country")


# ------------------------------------------------------------------ values


def erp_values(doc):
	"""
	The synced values of an ERPNext Employee.

	Parameters:
		doc (Document, required): The Employee.

	Returns:
		dict
	"""
	left = doc.get("status") == "Left" and doc.get("relieving_date")
	return {
		"given": doc.get("first_name") or "",
		"middle": doc.get("middle_name") or "",
		"family": doc.get("last_name") or "",
		"name": display_name(doc),
		"email": doc.get("prefered_email") or doc.get("company_email") or doc.get("personal_email") or "",
		"phone": doc.get("cell_number") or "",
		"address": clean_text(doc.get("current_address")),
		"active": (doc.get("status") or "Active") == "Active",
		"released": str(getdate(doc.relieving_date)) if left else "",
		"number": doc.get("employee_number") or doc.get("name") or "",
	}


def qbo_values(record):
	"""
	The synced values of a QuickBooks Employee, keyed like erp_values().

	Parameters:
		record (dict, required): The QuickBooks Employee.

	Returns:
		dict
	"""
	phone = (record.get("PrimaryPhone") or {}).get("FreeFormNumber") or (record.get("Mobile") or {}).get("FreeFormNumber")
	return {
		"given": record.get("GivenName") or "",
		"middle": record.get("MiddleName") or "",
		"family": record.get("FamilyName") or "",
		"name": record.get("DisplayName") or "",
		"email": (record.get("PrimaryEmailAddr") or {}).get("Address") or "",
		"phone": phone or "",
		"address": address_text(record.get("PrimaryAddr")),
		"active": bool(record.get("Active", True)),
		"released": record.get("ReleasedDate") or "",
		"number": record.get("EmployeeNumber") or "",
	}


def display_name(doc):
	"""
	The QuickBooks DisplayName of an Employee (unique across QuickBooks
	customers, vendors and employees).

	Parameters:
		doc (Document, required): The Employee.

	Returns:
		str
	"""
	from quickbooks_connector.masters.ensure import qb_name

	parts = [doc.get("first_name"), doc.get("middle_name"), doc.get("last_name")]
	return qb_name(doc.get("employee_name") or " ".join(p for p in parts if p) or doc.get("name"))


def clean_text(value):
	"""
	Free text with blank lines and outer spaces removed, lines joined by "\\n".

	Parameters:
		value (str, optional): The text.

	Returns:
		str
	"""
	return "\n".join(line.strip() for line in str(value or "").splitlines() if line.strip())


def address_text(addr):
	"""
	A QuickBooks address as free text: its lines, then "City, State
	Postal", then the country.

	Parameters:
		addr (dict, optional): QuickBooks PrimaryAddr.

	Returns:
		str
	"""
	addr = addr or {}
	lines = [addr.get(key) for key in ADDRESS_LINES]
	city = ", ".join(x for x in (addr.get("City"), " ".join(
		x for x in (addr.get("CountrySubDivisionCode"), addr.get("PostalCode")) if x)) if x)
	return clean_text("\n".join(x for x in (*lines, city, addr.get("Country")) if x))


def address_payload(text):
	"""
	Free text as a QuickBooks address: one line per line, at most five (the
	rest joined on the fifth).

	Parameters:
		text (str, optional): ERPNext current_address.

	Returns:
		dict: PrimaryAddr; Line1 "" clears the address.
	"""
	lines = clean_text(text).splitlines()
	if len(lines) > len(ADDRESS_LINES):
		lines = lines[:4] + [", ".join(lines[4:])]
	if not lines:
		return {"Line1": "", **{key: "" for key in ADDRESS_TAIL}}
	return {key: value[:500] for key, value in zip(ADDRESS_LINES, lines)}


def payload(values, keys=None):
	"""
	The QuickBooks fields for the values; only keys when given.

	Parameters:
		values (dict, required): erp_values().
		keys (list, optional): The keys to send (all when None).

	Returns:
		dict
	"""
	want = lambda key: keys is None or key in keys
	out = {}
	for key, field in (("given", "GivenName"), ("middle", "MiddleName"), ("family", "FamilyName"),
			("name", "DisplayName"), ("number", "EmployeeNumber")):
		if want(key):
			out[field] = values[key][:100] if field != "DisplayName" else values[key]
	if want("email"):
		out["PrimaryEmailAddr"] = {"Address": values["email"]}
	if want("phone"):
		out["PrimaryPhone"] = {"FreeFormNumber": values["phone"]}
	if want("address"):
		out["PrimaryAddr"] = address_payload(values["address"])
	if want("active"):
		out["Active"] = values["active"]
	if want("released") and values["released"]:
		out["ReleasedDate"] = values["released"]
	return out


def create_payload(doc):
	"""
	The QuickBooks Employee for a new employee, with its hire and birth
	dates and gender when ERPNext has them.

	Parameters:
		doc (Document, required): The Employee.

	Returns:
		dict
	"""
	out = {key: value for key, value in payload(erp_values(doc)).items() if value not in ("", {"Address": ""},
		{"FreeFormNumber": ""})}
	if not (out.get("PrimaryAddr") or {}).get("Line1"):
		out.pop("PrimaryAddr", None)
	for field, qbo_field in (("date_of_joining", "HiredDate"), ("date_of_birth", "BirthDate")):
		if doc.get(field):
			out[qbo_field] = str(getdate(doc.get(field)))
	if doc.get("gender") in ("Male", "Female"):
		out["Gender"] = doc.gender
	return out


# ------------------------------------------------------------------ links


def linked_id(name):
	"""
	The QuickBooks id of a linked Employee, or None.

	Parameters:
		name (str, required): The Employee.

	Returns:
		str | None
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	row = frappe.db.get_value(qb_entity_map.DOCTYPE, {"realm_id": qb_entity_map.realm_id(), "qbo_entity": ENTITY,
		"reference_doctype": DOCTYPE, "reference_name": name, "status": "Linked"}, "qbo_id")
	return str(row) if row else None


def linked_name(qbo_id):
	"""
	The ERPNext Employee linked to a QuickBooks Employee, or None.

	Parameters:
		qbo_id (str, required): The QuickBooks id.

	Returns:
		str | None
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	row = qb_entity_map.get(ENTITY, qbo_id)
	if row and row.status == "Linked" and row.reference_doctype == DOCTYPE and frappe.db.exists(DOCTYPE, row.reference_name):
		return row.reference_name
	return None


def set_snapshots(qbo_id, doc, record):
	"""
	Store the values both systems now hold (after a push or a pull).

	Parameters:
		qbo_id (str, required): The QuickBooks id.
		doc (Document, required): The Employee.
		record (dict, required): The QuickBooks Employee.

	Returns:
		None
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.masters.sync_push import normalize

	row = qb_entity_map.get(ENTITY, qbo_id)
	if row:
		frappe.db.set_value(qb_entity_map.DOCTYPE, row.name, {
			"erp_snapshot": json.dumps(normalize(erp_values(doc)), sort_keys=True),
			"qbo_snapshot": json.dumps(normalize(qbo_values(record)), sort_keys=True)}, update_modified=False)


def record_conflict(direction, doc, record, origin, qbo_id):
	"""
	Open a "Conflict" Sync Issue with both versions.

	Parameters:
		direction (str, required): "Push" or "Pull" (who found it).
		doc (Document, required): The Employee.
		record (dict, required): The QuickBooks Employee.
		origin (str, optional): Entity Map origin ("ERPNext" or "QuickBooks").
		qbo_id (str, required): The QuickBooks id.

	Returns:
		str: The winner: "ERPNext" or "QuickBooks".
	"""
	from quickbooks_connector.core import issues as qb_issues

	winner = "QuickBooks" if origin == "QuickBooks" else "ERPNext"
	qb_issues.record_failure(direction, _("Employee {0} changed in ERPNext and in QuickBooks since the last sync. The "
		"record was created in {1}, so the {1} version was kept and the other side overwritten. Both versions are in "
		"Details.").format(doc.name, winner), entity=ENTITY, qbo_id=qbo_id, reference_doctype=DOCTYPE,
		reference_name=doc.name, operation="Update", status="Partial", error_type="Conflict",
		details={"winner": winner, "erpnext": erp_values(doc), "quickbooks": qbo_values(record)})
	return winner
