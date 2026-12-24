# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""QuickBooks classes and locations, both ways. Optional: both settings are
off by default, and then nothing here runs (no QuickBooks call, no change).

| QuickBooks                  | ERPNext                                        | Setting          |
|-----------------------------|------------------------------------------------|------------------|
| Class                       | Cost Center (leaf, under the company's root)   | Sync Classes     |
| Department ("Location")     | QuickBooks Location, the accounting dimension  | Sync Locations   |
|                             | "QuickBooks Location" (made when turned on)    |                  |

Where they go:

| Transaction                         | Class                                  | Location            |
|-------------------------------------|----------------------------------------|---------------------|
| Invoice, CreditMemo, SalesReceipt   | each line (class per line) or the      | header (else the    |
|                                     | header (one class per transaction)     | rows', #108)        |
| Bill, VendorCredit, Purchase        | each line                              | header (same)       |
| JournalEntry                        | each line                              | each line           |

QuickBooks Payment, BillPayment, Deposit and Transfer are not covered: a
customer payment has no class or location in QuickBooks, and the others are
not built yet.

Rules:
- The company's default cost center ("Main - UTC") and group cost centers
  are sent without a class; a QuickBooks line without a class gets the
  default cost center, as before.
- A cost center or location missing on the other side is created there,
  and the pair is kept in the Entity Map (Class → Cost Center, Department
  → QuickBooks Location). Names are matched before anything is created.
- QuickBooks Preferences decide what is sent: class tracking per line or
  per transaction, location tracking. A setting can't be turned on while
  QuickBooks tracking is off; if tracking is turned off later, classes or
  locations are skipped without an error.
- When on, a class or location changed in QuickBooks counts as a financial
  edit of a pulled document (it changes the GL): the pull amends it.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt

from quickbooks_connector.core.constants import MINOR_VERSION
from quickbooks_connector.masters import document_location

LOCATION_DOCTYPE = "QuickBooks Location"
DIMENSION_LABEL = "QuickBooks Location"
LOCATION_FIELD = "quickbooks_location"
PREFS_CACHE_KEY = "quickbooks_accounting_prefs"
PREFS_CACHE_SECONDS = 600
SALES_ENTITIES = ("Invoice", "CreditMemo", "SalesReceipt", "RefundReceipt")
LINE_DETAILS = ("SalesItemLineDetail", "ItemBasedExpenseLineDetail", "AccountBasedExpenseLineDetail",
	"JournalEntryLineDetail")
PARAMS = {"minorversion": MINOR_VERSION}
OFF = frappe._dict(classes=False, class_per_line=False, class_per_txn=False, locations=False)


# ---------------------------------------------------------------- settings


def wanted(settings):
	"""
	The two settings, without asking QuickBooks.

	Parameters:
		settings (Document | dict, required): Quickbooks Setting.

	Returns:
		tuple: (sync_classes, sync_locations) as bools.
	"""
	return _flag(settings, "sync_classes"), _flag(settings, "sync_locations")


def _flag(settings, field):
	"""
	A Check setting that is really on (1). Anything else, also a test
	double's placeholder value, counts as off.

	Parameters:
		settings (Document | dict | object, required): Quickbooks Setting.
		field (str, required): The field name.

	Returns:
		bool
	"""
	getter = getattr(settings, "get", None)
	value = getter(field) if callable(getter) and isinstance(settings, dict | Document) else getattr(settings, field, 0)
	return value in (1, "1", True)


def state(settings, api=None):
	"""
	What to sync now: the settings, narrowed by QuickBooks Preferences.
	Both settings off: OFF, and QuickBooks is not asked.

	Parameters:
		settings (Document | dict, required): Quickbooks Setting.
		api (QuickBooksAPI, optional): QuickBooks client.

	Returns:
		frappe._dict: classes, class_per_line, class_per_txn, locations.
	"""
	classes, locations = wanted(settings)
	if not (classes or locations):
		return OFF
	prefs = accounting_prefs(api)
	per_line = classes and bool(prefs.get("ClassTrackingPerTxnLine"))
	per_txn = classes and not per_line and bool(prefs.get("ClassTrackingPerTxn"))
	return frappe._dict(classes=per_line or per_txn, class_per_line=per_line, class_per_txn=per_txn,
		locations=locations and bool(prefs.get("TrackDepartments")))


def ctx_state(ctx):
	"""
	state() for a pull context; off when it has no settings.

	Parameters:
		ctx (PullContext, required): The pull.

	Returns:
		frappe._dict: As state().
	"""
	settings = getattr(ctx, "settings", None)
	return state(settings, getattr(ctx, "api", None)) if settings is not None else OFF


def accounting_prefs(api=None, fresh=False):
	"""
	QuickBooks Preferences.AccountingInfoPrefs, cached for 10 minutes.

	Parameters:
		api (QuickBooksAPI, optional): QuickBooks client.
		fresh (bool, optional): Ask QuickBooks even when cached.

	Returns:
		dict: The prefs ({} when QuickBooks can't be read).
	"""
	cache = frappe.cache()
	if not fresh:
		cached = cache.get_value(PREFS_CACHE_KEY, expires=True)
		if cached is not None:
			return cached
	try:
		response = _api(api).make_request("preferences", params=PARAMS)
		prefs = (response or {}).get("Preferences", {}).get("AccountingInfoPrefs") or {}
	except Exception as e:
		frappe.log_error("QuickBooks Preferences", f"Could not read AccountingInfoPrefs: {e}")
		return {}
	cache.set_value(PREFS_CACHE_KEY, prefs, expires_in_sec=PREFS_CACHE_SECONDS)
	return prefs


def validate_settings(doc):
	"""
	Quickbooks Setting validate: a setting turned on needs QuickBooks
	tracking on. Throws a clear message otherwise.

	Parameters:
		doc (Document, required): Quickbooks Setting being saved.

	Returns:
		None
	"""
	classes, locations = wanted(doc)
	before = doc.get_doc_before_save() if hasattr(doc, "get_doc_before_save") else None
	was_classes, was_locations = wanted(before) if before else (False, False)
	turned_on = (classes and not was_classes, locations and not was_locations)
	if not any(turned_on):
		return
	if not cint(doc.get("is_connected")):
		frappe.throw(_("Connect to QuickBooks before you turn on Sync Classes or Sync Locations."))
	prefs = accounting_prefs(fresh=True)
	if turned_on[0] and not (prefs.get("ClassTrackingPerTxnLine") or prefs.get("ClassTrackingPerTxn")):
		frappe.throw(_("Class tracking is off in QuickBooks. Turn it on first: QuickBooks > Settings > "
			"Account and settings > Advanced > Categories > Track classes. Then save again."),
			title=_("Sync Classes"))
	if turned_on[1] and not prefs.get("TrackDepartments"):
		frappe.throw(_("Location tracking is off in QuickBooks. Turn it on first: QuickBooks > Settings > "
			"Account and settings > Advanced > Categories > Track locations. Then save again."),
			title=_("Sync Locations"))


def on_settings_update(doc):
	"""
	Quickbooks Setting on_update: Sync Locations on makes the accounting
	dimension "QuickBooks Location" when it does not exist.

	Parameters:
		doc (Document, required): The saved Quickbooks Setting.

	Returns:
		None
	"""
	if wanted(doc)[1]:
		ensure_dimension()


def ensure_dimension():
	"""
	The accounting dimension "QuickBooks Location" (ERPNext adds its field
	quickbooks_location to every accounting document).

	Returns:
		str: The Accounting Dimension name.
	"""
	name = frappe.db.get_value("Accounting Dimension", {"document_type": LOCATION_DOCTYPE})
	if name:
		return name
	doc = frappe.get_doc({"doctype": "Accounting Dimension", "document_type": LOCATION_DOCTYPE, "label": DIMENSION_LABEL})
	doc.flags.ignore_permissions = True
	doc.insert()
	return doc.name


# ---------------------------------------------------------------- ERPNext → QuickBooks


def class_ref(cost_center, api):
	"""
	ClassRef for a cost center: the linked class, else the class with the
	same name, else a new class. None for no cost center, a group or the
	company's default cost center.

	Parameters:
		cost_center (str, optional): ERPNext Cost Center.
		api (QuickBooksAPI, optional): QuickBooks client; made when needed.

	Returns:
		dict | None: {"value": Class Id}.
	"""
	from quickbooks_connector.masters import ensure as qb_masters

	if not cost_center or not sends_class(cost_center):
		return None
	linked = _linked_id("Class", "Cost Center", cost_center)
	if linked:
		return {"value": linked}
	api = _api(api)
	name = qb_masters.qb_name(frappe.db.get_value("Cost Center", cost_center, "cost_center_name") or cost_center)
	found = _find(api, "Class", name)
	record = found or _create(api, "Class", {"Name": name})
	_link("Class", record, "Cost Center", cost_center, "QuickBooks" if found else "ERPNext")
	return {"value": str(record["Id"])}


def sends_class(cost_center):
	"""
	True for a leaf cost center that is not its company's default.

	Parameters:
		cost_center (str, required): ERPNext Cost Center.

	Returns:
		bool
	"""
	row = frappe.db.get_value("Cost Center", cost_center, ["is_group", "company"], as_dict=True)
	if not row or cint(row.is_group):
		return False
	return cost_center != frappe.get_cached_value("Company", row.company, "cost_center")


def department_ref(location, api):
	"""
	DepartmentRef for a QuickBooks Location: its QuickBooks ID, else the
	department with the same name, else a new department.

	Parameters:
		location (str, optional): QuickBooks Location name.
		api (QuickBooksAPI, optional): QuickBooks client; made when needed.

	Returns:
		dict | None: {"value": Department Id}.
	"""
	from quickbooks_connector.masters import ensure as qb_masters

	if not location:
		return None
	qbo_id = frappe.db.get_value(LOCATION_DOCTYPE, location, "quickbooks_id") or _linked_id(
		"Department", LOCATION_DOCTYPE, location)
	if qbo_id:
		return {"value": str(qbo_id)}
	api = _api(api)
	name = qb_masters.qb_name(location)
	found = _find(api, "Department", name)
	record = found or _create(api, "Department", {"Name": name})
	frappe.db.set_value(LOCATION_DOCTYPE, location, "quickbooks_id", str(record["Id"]), update_modified=False)
	_link("Department", record, LOCATION_DOCTYPE, location, "QuickBooks" if found else "ERPNext")
	return {"value": str(record["Id"])}


def add_line_class(line, row, api, st):
	"""
	Put the row's class on a pushed line: sales lines only with class per
	line; expense and journal lines with either class mode.

	Parameters:
		line (dict, required): The QuickBooks line.
		row (Document, required): The ERPNext row (cost_center, quickbooks_location).
		api (QuickBooksAPI, required): QuickBooks client.
		st (frappe._dict, required): state().

	Returns:
		dict: The line.
	"""
	if not (st.classes or st.locations):
		return line
	kind = line.get("DetailType")
	detail = line.get(kind)
	if kind not in LINE_DETAILS or detail is None:
		return line
	if st.classes and (st.class_per_line or kind != "SalesItemLineDetail"):
		ref = class_ref(row.get("cost_center"), api)
		if ref:
			detail["ClassRef"] = ref
	if st.locations and kind == "JournalEntryLineDetail":
		ref = department_ref(row.get(LOCATION_FIELD), api)
		if ref:
			detail["DepartmentRef"] = ref
	return line


def apply_header(payload, doc, entity, api, st):
	"""
	Header class (sales, one class per transaction) and location.

	Parameters:
		payload (dict, required): The QuickBooks payload.
		doc (Document, required): The ERPNext document.
		entity (str, required): QuickBooks entity of the payload.
		api (QuickBooksAPI, required): QuickBooks client.
		st (frappe._dict, required): state().

	Returns:
		dict: The payload.
	"""
	if st.class_per_txn and entity in SALES_ENTITIES:
		ref = class_ref(header_cost_center(doc), api)
		if ref:
			payload["ClassRef"] = ref
	if st.locations and entity != "JournalEntry":
		ref = department_ref(document_location.location_to_push(doc, entity), api)  # header, else the rows' (#108)
		if ref:
			payload["DepartmentRef"] = ref
	return payload


def header_cost_center(doc):
	"""
	The document's cost center, else that of its first row that has one.

	Parameters:
		doc (Document, required): A Sales Invoice.

	Returns:
		str | None
	"""
	if doc.get("cost_center"):
		return doc.cost_center
	for row in doc.get("items") or []:
		if row.get("cost_center"):
			return row.cost_center
	return None


# ---------------------------------------------------------------- QuickBooks → ERPNext


def cost_center_for(ref, company, api):
	"""
	Cost Center of a QuickBooks class: the linked one, else one with the
	same name in the company, else a new leaf under the company's root.

	Parameters:
		ref (dict, optional): ClassRef.
		company (str, required): ERPNext company.
		api (QuickBooksAPI, required): QuickBooks client.

	Returns:
		str | None: The cost center; None for no class.
	"""
	qbo_id = str((ref or {}).get("value") or "")
	if not qbo_id:
		return None
	linked = _linked_name("Class", qbo_id, "Cost Center")
	if linked and frappe.db.get_value("Cost Center", linked, "company") == company:
		return linked
	record = api.make_request(f"class/{qbo_id}", params=PARAMS).get("Class") or {"Id": qbo_id, "Name": ref.get("name")}
	name = class_name(record)
	found = frappe.db.get_value("Cost Center", {"company": company, "cost_center_name": name, "is_group": 0})
	cost_center = found or _new_cost_center(company, name)
	_link("Class", record, "Cost Center", cost_center, "ERPNext" if found else "QuickBooks")
	return cost_center


def class_name(record):
	"""
	Cost center name of a class: its full name, sub-classes joined with
	" - " ("East:Boston" → "East - Boston").

	Parameters:
		record (dict, required): QuickBooks Class.

	Returns:
		str
	"""
	full = record.get("FullyQualifiedName") or record.get("Name") or f"Class {record.get('Id')}"
	return " - ".join(part.strip() for part in str(full).split(":"))[:140]


def location_for(ref, api):
	"""
	QuickBooks Location of a department: by QuickBooks ID, else by name,
	else a new one.

	Parameters:
		ref (dict, optional): DepartmentRef.
		api (QuickBooksAPI, required): QuickBooks client.

	Returns:
		str | None: The QuickBooks Location; None for no department.
	"""
	qbo_id = str((ref or {}).get("value") or "")
	if not qbo_id:
		return None
	found = frappe.db.get_value(LOCATION_DOCTYPE, {"quickbooks_id": qbo_id}) or _linked_name(
		"Department", qbo_id, LOCATION_DOCTYPE)
	if found and frappe.db.exists(LOCATION_DOCTYPE, found):
		return found
	record = api.make_request(f"department/{qbo_id}", params=PARAMS).get("Department") or {
		"Id": qbo_id, "Name": ref.get("name")}
	name = class_name(record)
	found = frappe.db.exists(LOCATION_DOCTYPE, name)
	if found:
		frappe.db.set_value(LOCATION_DOCTYPE, name, "quickbooks_id", qbo_id, update_modified=False)
	else:
		doc = frappe.get_doc({"doctype": LOCATION_DOCTYPE, "location_name": name, "quickbooks_id": qbo_id,
			"disabled": 0 if record.get("Active", True) else 1})
		doc.flags.ignore_permissions = True
		doc.insert()
	_link("Department", record, LOCATION_DOCTYPE, name, "ERPNext" if found else "QuickBooks")
	return name


def apply_to_pulled(doc, record, ctx):
	"""
	Classes and location of a pulled Invoice / CreditMemo / SalesReceipt /
	RefundReceipt / Bill / VendorCredit / Purchase on its document. The
	build appends one item per item or account line, in order; a sales
	"ERPNext charge" line is a taxes-table row instead, and takes the class
	of its own line (#93).

	Parameters:
		doc (Document, required): The unsaved Sales / Purchase Invoice.
		record (dict, required): The QuickBooks record.
		ctx (PullContext, required): The pull (api, settings, company).

	Returns:
		Document: The document.
	"""
	st = ctx_state(ctx)
	if not (st.classes or st.locations):
		return doc
	if st.classes:
		header = cost_center_for(record.get("ClassRef"), ctx.company, ctx.api)
		if header and doc.meta.has_field("cost_center"):
			doc.cost_center = header
		lines = [l for l in record.get("Line", []) if l.get("DetailType") in LINE_DETAILS]
		items = [l for l in lines if not is_charge_line(l)]
		for row, line in zip(doc.get("items") or [], items):
			_set_pulled_cost_center(row, line, header, ctx)
		for row, line in _charge_pairs(doc, [l for l in lines if is_charge_line(l)]):
			_set_pulled_cost_center(row, line, header, ctx)
	if st.locations:
		location = location_for(record.get("DepartmentRef"), ctx.api)
		if location:
			set_location(doc, location)
	return doc


def is_charge_line(line):
	"""
	True for a sales line on an "ERPNext charge - <account>" item: a charge
	or the rounding the push sent below the items (qb_totals.charge_item).

	Parameters:
		line (dict, required): A QuickBooks line.

	Returns:
		bool
	"""
	from quickbooks_connector.tax.totals import CHARGE_ITEM_PREFIX

	if line.get("DetailType") != "SalesItemLineDetail":
		return False
	name = (((line.get("SalesItemLineDetail") or {}).get("ItemRef") or {}).get("name") or "")
	return name.startswith(CHARGE_ITEM_PREFIX)


def _charge_pairs(doc, lines):
	"""
	(taxes-table charge row, QuickBooks charge line) pairs, matched by
	amount in order (after the discount, or the row's amount while the
	pulled document is not calculated yet). A line with no row of its amount (the rounding) is
	left out.

	Parameters:
		doc (Document, required): The pulled Sales Invoice.
		lines (list, required): Its QuickBooks charge lines.

	Returns:
		list
	"""
	from quickbooks_connector.tax import totals as qb_totals

	if not lines:
		return []
	free = list(qb_totals.charge_rows(doc))
	pairs = []
	for line in lines:
		amount = abs(flt(line.get("Amount"), 2))
		row = next((r for r in free if amount in (abs(qb_totals.charge_amount(r, doc)), abs(flt(r.tax_amount, 2)))),
			None)
		if row:
			free.remove(row)
			pairs.append((row, line))
	return pairs


def _set_pulled_cost_center(row, line, header, ctx):
	"""
	Cost center of a pulled row: the class of its line, else the header
	class. A row whose cost center sends a class gets the company default
	when QuickBooks has no class for it (the class was removed).

	Parameters:
		row (Document, required): The item or taxes-table row.
		line (dict, required): Its QuickBooks line.
		header (str, optional): Cost center of the header class.
		ctx (PullContext, required): The pull.

	Returns:
		None
	"""
	ref = (line.get(line["DetailType"]) or {}).get("ClassRef")
	cost_center = cost_center_for(ref, ctx.company, ctx.api) or header
	if cost_center:
		row.cost_center = cost_center
	elif row.get("cost_center") and sends_class(row.cost_center):
		row.cost_center = frappe.get_cached_value("Company", ctx.company, "cost_center")


def set_location(doc, location):
	"""
	Location on the document and its item and tax rows, where the
	dimension field exists.

	Parameters:
		doc (Document, required): The document.
		location (str, required): QuickBooks Location.

	Returns:
		None
	"""
	if doc.meta.has_field(LOCATION_FIELD):
		doc.set(LOCATION_FIELD, location)
	for table in ("items", "taxes"):
		for row in doc.get(table) or []:
			if row.meta.has_field(LOCATION_FIELD):
				row.set(LOCATION_FIELD, location)


def header_location(record, ctx):
	"""
	Location of a whole pulled transaction (its DepartmentRef), or None when
	locations are off.

	Parameters:
		record (dict, required): The QuickBooks record.
		ctx (PullContext, required): The pull.

	Returns:
		str | None
	"""
	if not ctx_state(ctx).locations:
		return None
	return location_for(record.get("DepartmentRef"), ctx.api)


def apply_to_journal_row(row, detail, ctx, header_location=None):
	"""
	Class and location of one pulled journal / expense line on its Journal
	Entry row (a dict, before it is appended).

	Parameters:
		row (dict, required): The Journal Entry Account row.
		detail (dict, required): The QuickBooks line detail.
		ctx (PullContext, required): The pull.
		header_location (str, optional): Location of the whole transaction.

	Returns:
		dict: The row.
	"""
	st = ctx_state(ctx)
	if st.classes:
		cost_center = cost_center_for((detail or {}).get("ClassRef"), ctx.company, ctx.api)
		if cost_center:
			row["cost_center"] = cost_center
	if st.locations:
		location = location_for((detail or {}).get("DepartmentRef"), ctx.api) or header_location
		if location and _has_location_field("Journal Entry Account"):
			row[LOCATION_FIELD] = location
	return row


# ---------------------------------------------------------------- edit detection


def changes(doc, record, ctx):
	"""
	"class" / "location" when they differ between a document and the
	QuickBooks record; empty when both settings are off. Both sides count
	the same lines: item rows, and the charge and US purchase tax rows the
	push sends as lines. With one class per transaction, a sales document
	compares its header class (#93).

	Parameters:
		doc (Document, required): The ERPNext document (items or accounts).
		record (dict, required): The QuickBooks record.
		ctx (PullContext, required): The pull (settings, api).

	Returns:
		list: The differences.
	"""
	st = ctx_state(ctx)
	found = []
	if st.classes:
		if st.class_per_txn and doc.doctype == "Sales Invoice":
			qbo, erp = _header_class_ids(record, doc)
		else:
			qbo, erp = qbo_class_ids(record), erp_class_ids(doc, ctx.settings)
		if sorted(qbo) != sorted(erp):
			found.append("class")
	# distinct ids: a pulled expense copies its one location onto every journal row
	if st.locations and set(qbo_department_ids(record)) != set(erp_department_ids(doc)):
		found.append("location")
	return found


def _header_class_ids(record, doc):
	"""
	([QuickBooks header class], [class of the document's header cost
	center]): what one class per transaction sends (apply_header).

	Parameters:
		record (dict, required): The QuickBooks record.
		doc (Document, required): The Sales Invoice.

	Returns:
		tuple: (list, list)
	"""
	qbo = str((record.get("ClassRef") or {}).get("value") or "")
	cost_center = header_cost_center(doc)
	erp = _class_id(cost_center) if cost_center and sends_class(cost_center) else ""
	return [qbo] if qbo else [], [erp] if erp else []


def qbo_class_ids(record):
	"""
	Class Id of each QuickBooks line that has one (a header class counts
	for each item line without its own).

	Parameters:
		record (dict, required): The QuickBooks record.

	Returns:
		list
	"""
	header = str((record.get("ClassRef") or {}).get("value") or "")
	ids = []
	for line in record.get("Line", []):
		kind = line.get("DetailType")
		if kind not in LINE_DETAILS:
			continue
		value = str(((line.get(kind) or {}).get("ClassRef") or {}).get("value") or "") or header
		if value:
			ids.append(value)
	return ids


def erp_class_ids(doc, settings=None):
	"""
	Linked Class Id of each row whose cost center sends a class: the item
	or journal rows, and the taxes-table rows the push sends as lines
	(charges; US purchase tax) when settings are given.

	Parameters:
		doc (Document, required): The document.
		settings (Document, optional): Quickbooks Setting.

	Returns:
		list
	"""
	ids = []
	for row in (doc.get("items") or doc.get("accounts") or []) + _line_tax_rows(doc, settings):
		cost_center = row.get("cost_center")
		if cost_center and sends_class(cost_center):
			ids.append(_class_id(cost_center))
	return ids


def _line_tax_rows(doc, settings):
	"""
	Taxes-table rows the push sends as QuickBooks lines with their class:
	charge rows (qb_totals.apply_sales_charges / apply_purchase_charges)
	and, on a Purchase Invoice, the US tax rows (qb_tax.apply_purchase_tax).
	None outside the US region.

	Parameters:
		doc (Document, required): The Sales or Purchase Invoice.
		settings (Document, optional): Quickbooks Setting.

	Returns:
		list
	"""
	from quickbooks_connector.tax import payloads as qb_tax
	from quickbooks_connector.tax import totals as qb_totals

	if not settings or not doc.get("taxes") or not qb_totals.applies(settings):
		return []
	rows = list(qb_totals.charge_rows(doc))
	if doc.doctype == "Purchase Invoice":
		rows += [r for r in qb_tax.us_tax_rows(doc) if r.get("category") != "Valuation"
			and qb_totals.charge_amount(r, doc)]
	return rows


def _class_id(cost_center):
	"""Linked Class Id of a cost center (or a marker when unlinked)."""
	return _linked_id("Class", "Cost Center", cost_center) or f"unlinked:{cost_center}"


def keeps_cost_center(cost_center, detail, ctx):
	"""
	Whether a Journal Entry amendment keeps the cost center of the original
	row: always with classes off; with classes on, only when QuickBooks has
	no class on the line and the cost center sends none (the default). A
	class set, changed or removed in QuickBooks wins (#93).

	Parameters:
		cost_center (str, required): Cost center of the original row.
		detail (dict, required): The QuickBooks line detail.
		ctx (PullContext, required): The pull.

	Returns:
		bool
	"""
	if not ctx_state(ctx).classes:
		return True
	if ((detail or {}).get("ClassRef") or {}).get("value"):
		return False
	return not sends_class(cost_center)


def qbo_department_ids(record):
	"""
	Department Ids of the record: the header one, or each journal line's.

	Parameters:
		record (dict, required): The QuickBooks record.

	Returns:
		list
	"""
	header = str((record.get("DepartmentRef") or {}).get("value") or "")
	if header:
		return [header]
	return [str(l["JournalEntryLineDetail"]["DepartmentRef"]["value"]) for l in record.get("Line", [])
		if ((l.get("JournalEntryLineDetail") or {}).get("DepartmentRef") or {}).get("value")]


def erp_department_ids(doc):
	"""
	QuickBooks Ids of the document's location (header), or of each journal
	row's location.

	Parameters:
		doc (Document, required): The document.

	Returns:
		list
	"""
	if doc.doctype != "Journal Entry":
		location = document_location.location_of(doc)  # the rule the push uses (#108)
		return [_location_id(location)] if location else []
	return [_location_id(r.get(LOCATION_FIELD)) for r in doc.accounts if r.get(LOCATION_FIELD)]


# ---------------------------------------------------------------- helpers


def _location_id(location):
	"""QuickBooks ID of a QuickBooks Location (or a marker when unlinked)."""
	return frappe.db.get_value(LOCATION_DOCTYPE, location, "quickbooks_id") or f"unlinked:{location}"


def _has_location_field(doctype):
	"""True when the accounting dimension's field exists on the doctype."""
	return frappe.get_meta(doctype).has_field(LOCATION_FIELD)


def _api(api=None):
	"""The given client, or a new one."""
	if api:
		return api
	from quickbooks_connector.core.client import QuickBooksAPI

	return QuickBooksAPI()


def _linked_id(entity, doctype, name):
	"""QuickBooks Id the Entity Map links to an ERPNext record, in this realm."""
	from quickbooks_connector.core import entity_map as qb_entity_map

	return frappe.db.get_value(qb_entity_map.DOCTYPE, {"realm_id": qb_entity_map.realm_id(), "qbo_entity": entity,
		"reference_doctype": doctype, "reference_name": name, "status": "Linked"}, "qbo_id")


def _linked_name(entity, qbo_id, doctype):
	"""ERPNext record the Entity Map links to a QuickBooks Id, in this realm."""
	from quickbooks_connector.core import entity_map as qb_entity_map

	row = qb_entity_map.get(entity, qbo_id)
	if row and row.reference_doctype == doctype and row.status == "Linked":
		return row.reference_name
	return None


def _link(entity, record, doctype, name, origin):
	"""Record the pair in the Entity Map."""
	from quickbooks_connector.core import entity_map as qb_entity_map

	qb_entity_map.record(doctype, name, entity, record, "Pull" if origin == "QuickBooks" else "Push", origin=origin)


def _find(api, entity, name):
	"""Active or inactive QuickBooks Class / Department with this name."""
	from quickbooks_connector.masters import ensure as qb_masters

	sql = f"SELECT * FROM {entity} WHERE Name = '{qb_masters._quote(name)}'"
	rows = api.make_request("query", params={"query": sql, **PARAMS}).get("QueryResponse", {}).get(entity) or []
	return rows[0] if rows else None


def _create(api, entity, body):
	"""Create a QuickBooks Class / Department."""
	saved = api.make_request(entity.lower(), method="POST", data=body, params=PARAMS).get(entity)
	if not saved or not saved.get("Id"):
		frappe.throw(_("QuickBooks did not create {0} {1}").format(entity, body.get("Name")))
	return saved


def _new_cost_center(company, name):
	"""A leaf cost center under the company's root cost center."""
	root = frappe.db.get_value("Cost Center", {"company": company, "is_group": 1}, order_by="lft asc")
	doc = frappe.get_doc({"doctype": "Cost Center", "cost_center_name": name, "parent_cost_center": root,
		"company": company, "is_group": 0})
	doc.flags.ignore_permissions = True
	doc.insert()
	return doc.name
