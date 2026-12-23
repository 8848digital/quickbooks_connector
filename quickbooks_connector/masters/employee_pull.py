# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Employees, QuickBooks → ERPNext (#104).

- Every pull reads the QuickBooks employees changed since the last pull,
  inactive ones included (a QuickBooks query leaves them out unless asked).
  A failed read is logged and never stops the rest of the pull.
- A linked employee gets the changed fields only; a change on both sides
  is a Conflict Sync Issue (masters.employee).
- An unlinked QuickBooks employee is linked to the one ERPNext employee of
  the company with the same name and no link, else created. An inactive one
  is created only when a transaction needs it (ensure()).
- A new employee gets HiredDate (else today), BirthDate and Gender when
  QuickBooks has them. ERPNext's other required fields that QuickBooks does
  not have stay empty, and a comment on the employee says so.
- QuickBooks inactive → ERPNext Left with the ReleasedDate when QuickBooks
  has one, else Inactive. Active → Active.
"""

import frappe
from frappe import _
from frappe.utils import getdate, today

from quickbooks_connector.masters.employee import (
	DOCTYPE,
	ENTITY,
	PARAMS,
	erp_values,
	linked_id,
	linked_name,
	qbo_values,
	record_conflict,
	set_snapshots,
)

PULL_FN = "quickbooks_connector.masters.employee_pull.create_or_update"
PAGE_SIZE = 500


# ------------------------------------------------------------------ pull


def pull_changed(api, since, counts=None):
	"""
	Pull the QuickBooks employees changed since a time; each one in its own
	savepoint (pull.run.pull_master), a failure opens a Sync Issue.

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		since (datetime, required): Last pull time.
		counts (dict, optional): Outcome counts, updated in place.

	Returns:
		dict: The counts.
	"""
	from quickbooks_connector.pull import run as qb_pull
	from quickbooks_connector.core.sync_log import log_action

	counts = {} if counts is None else counts
	try:
		records = list(changed(api, since))
	except Exception as e:
		frappe.clear_messages()
		log_action("QuickBooks employee pull failed", {"error": str(e)[:500]}, status="Failed", entity_type=ENTITY)
		return counts
	for record in records:
		outcome = qb_pull.pull_master(ENTITY, record, PULL_FN)
		counts[outcome] = counts.get(outcome, 0) + 1
	return counts


def changed(api, since):
	"""
	The QuickBooks employees changed since a time, active or not.

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		since (datetime, required): Last pull time.

	Yields:
		dict: QuickBooks Employee.
	"""
	from quickbooks_connector.pull.fetch import qbo_datetime

	start = 1
	while True:
		sql = (f"SELECT * FROM Employee WHERE MetaData.LastUpdatedTime > '{qbo_datetime(since)}' AND Active IN (true, false) "
			f"ORDERBY MetaData.LastUpdatedTime STARTPOSITION {start} MAXRESULTS {PAGE_SIZE}")
		rows = (api.make_request("query", params={**PARAMS, "query": sql}).get("QueryResponse") or {}).get(ENTITY) or []
		yield from rows
		if len(rows) < PAGE_SIZE:
			return
		start += PAGE_SIZE


def create_or_update(record, create_inactive=False):
	"""
	Apply one QuickBooks employee: update its link, link a same-named
	employee, or create one.

	Parameters:
		record (dict, required): The QuickBooks Employee.
		create_inactive (bool, optional): Create it even when inactive in
			QuickBooks (a transaction needs it).

	Returns:
		str: "created", "updated", "conflict" or "skipped".
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	name = linked_name(record["Id"])
	if name:
		return update_existing(record, name)
	name = __match(record)
	if name:
		qb_entity_map.record(DOCTYPE, name, ENTITY, record, "Pull", origin="QuickBooks")
		return update_existing(record, name)
	if not record.get("Active", True) and not create_inactive:
		return "skipped"
	__create(record)
	return "created"


def update_existing(record, name, force=False):
	"""
	Apply what changed in a QuickBooks employee to its linked Employee.

	Parameters:
		record (dict, required): The QuickBooks Employee.
		name (str, required): The linked Employee.
		force (bool, optional): Apply the whole record, without the skip /
			conflict checks (a conflict won by QuickBooks).

	Returns:
		str: "updated", "skipped" or "conflict".
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.masters import employee_push
	from quickbooks_connector.masters.sync_pull import first_sync_keys
	from quickbooks_connector.masters.sync_push import changed_keys, normalize, snapshot

	row = qb_entity_map.get(ENTITY, record["Id"])
	doc = frappe.get_doc(DOCTYPE, name)
	now = normalize(qbo_values(record))
	before = snapshot(row, "qbo", now)
	if not force and before == now:
		return "skipped"  # unchanged in QuickBooks since the last sync (or our own push)
	keys = None if force else (changed_keys(before, now) if before is not None else first_sync_keys(now))
	erp_now = normalize(erp_values(doc))
	erp_before = snapshot(row, "erp", erp_now)
	if not force and before is not None and erp_before is not None and erp_before != erp_now:
		if record_conflict("Pull", doc, record, row.origin if row else None, record["Id"]) == "ERPNext":
			employee_push.push(doc, force=True)
			return "conflict"
		keys = None  # QuickBooks wins: its whole version
	fill(doc, record, keys)
	__save(doc)
	qb_entity_map.record(DOCTYPE, doc.name, ENTITY, record, "Pull")
	set_snapshots(record["Id"], doc, record)
	return "updated"


def pull_one(qbo_id):
	"""
	Background job: read one QuickBooks employee and apply all of it (a
	conflict won by QuickBooks).

	Parameters:
		qbo_id (str, required): The QuickBooks id.

	Returns:
		str: The outcome.
	"""
	from quickbooks_connector.core.client import QuickBooksAPI

	record = QuickBooksAPI().make_request(f"employee/{qbo_id}", params=PARAMS)[ENTITY]
	name = linked_name(qbo_id)
	outcome = update_existing(record, name, force=True) if name else "skipped"
	frappe.db.commit()
	return outcome


def retry(issue):
	"""
	Retry a pull Sync Issue of a QuickBooks employee.

	Parameters:
		issue (Document, required): The Quickbooks Sync Issue.

	Returns:
		None
	"""
	from quickbooks_connector.pull import run as qb_pull
	from quickbooks_connector.core.client import QuickBooksAPI

	record = QuickBooksAPI().make_request(f"employee/{issue.qbo_id}", params=PARAMS)[ENTITY]
	previous = frappe.flags.in_quickbooks_pull
	frappe.flags.in_quickbooks_pull = True
	try:
		qb_pull.pull_master(ENTITY, record, PULL_FN)
	finally:
		frappe.flags.in_quickbooks_pull = previous


# ------------------------------------------------------------------ on demand


def ensure(api, ref):
	"""
	The ERPNext Employee for a QuickBooks EntityRef on a transaction, linked,
	matched or created (even when inactive in QuickBooks).

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		ref (dict, required): {"value": id, "name": display name}.

	Returns:
		str: The Employee.
	"""
	name = linked_name(ref["value"])
	if name:
		return name
	record = api.make_request(f"employee/{ref['value']}", params=PARAMS)[ENTITY]
	create_or_update(record, create_inactive=True)
	name = linked_name(record["Id"])
	if not name:
		frappe.throw(_("Employee {0} was not created").format(ref.get("name") or ref["value"]))
	return name


# ------------------------------------------------------------------ apply


def names(record):
	"""
	(first, middle, last) for a QuickBooks employee: its name parts, else its
	DisplayName split at the first space. ERPNext needs a first name.

	Parameters:
		record (dict, required): The QuickBooks Employee.

	Returns:
		tuple
	"""
	given, middle, family = record.get("GivenName") or "", record.get("MiddleName") or "", record.get("FamilyName") or ""
	if not (given or family):
		given, _sep, family = (record.get("DisplayName") or "").strip().partition(" ")
	if not given:
		given, family = family, ""
	return given, middle, family


def fill(doc, record, keys=None):
	"""
	Write the QuickBooks values to the Employee (not saved).

	Parameters:
		doc (Document, required): The Employee.
		record (dict, required): The QuickBooks Employee.
		keys (list, optional): The qbo_values() keys to apply (all when None).

	Returns:
		None
	"""
	want = lambda key: keys is None or key in keys
	values = qbo_values(record)
	if any(want(key) for key in ("given", "middle", "family", "name")):
		doc.first_name, doc.middle_name, doc.last_name = names(record)
	if want("email"):
		setattr(doc, "personal_email" if doc.get("prefered_contact_email") == "Personal Email" else "company_email",
			values["email"])
	if want("phone"):
		doc.cell_number = values["phone"]
	if want("address"):
		doc.current_address = values["address"]
	if want("number"):
		doc.employee_number = values["number"]
	if want("active") or want("released"):
		__status(doc, values)


def __status(doc, values):
	"""
	ERPNext status from QuickBooks Active / ReleasedDate.

	Parameters:
		doc (Document, required): The Employee.
		values (dict, required): qbo_values().

	Returns:
		None
	"""
	if values["active"]:
		if doc.get("status") != "Active":
			doc.status, doc.relieving_date = "Active", None
	elif values["released"]:
		doc.status, doc.relieving_date = "Left", values["released"]
	elif (doc.get("status") or "Active") == "Active":
		doc.status = "Inactive"


def __match(record):
	"""
	The one Employee of the company with the record's name and no link yet.

	Parameters:
		record (dict, required): The QuickBooks Employee.

	Returns:
		str | None
	"""
	from quickbooks_connector.core.settings import get_settings

	display = (record.get("DisplayName") or "").strip()
	if not display:
		return None
	found = [name for name in frappe.get_all(DOCTYPE, filters={"employee_name": display, "company": get_settings().company},
		pluck="name") if not linked_id(name)]
	return found[0] if len(found) == 1 else None


def __create(record):
	"""
	Create the Employee of a QuickBooks employee and link it.

	Parameters:
		record (dict, required): The QuickBooks Employee.

	Returns:
		Document: The Employee.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.core.settings import get_settings

	doc = frappe.new_doc(DOCTYPE)
	doc.company = get_settings().company
	doc.status = "Active"
	fill(doc, record)
	released = record.get("ReleasedDate")
	joined = record.get("HiredDate") or (min(str(getdate(released)), today()) if released else today())
	doc.date_of_joining = joined
	if record.get("BirthDate"):
		doc.date_of_birth = record["BirthDate"]
	if record.get("Gender") and frappe.db.exists("Gender", record["Gender"]):
		doc.gender = record["Gender"]
	__save(doc)
	qb_entity_map.record(DOCTYPE, doc.name, ENTITY, record, "Pull", origin="QuickBooks")
	set_snapshots(record["Id"], doc, record)
	missing = [doc.meta.get_label(f) for f in ("gender", "date_of_birth") if not doc.get(f)]
	note = _(" Fill in {0}: QuickBooks did not have it.").format(", ".join(missing)) if missing else ""
	doc.add_comment("Comment", _("Created from QuickBooks employee {0}.").format(record["Id"]) + note)
	return doc


def __save(doc):
	"""
	Save an Employee written by the pull: no push back, and ERPNext's
	required fields QuickBooks does not have may stay empty.

	Parameters:
		doc (Document, required): The Employee.

	Returns:
		None
	"""
	doc.flags.from_quickbooks = True
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.save()
