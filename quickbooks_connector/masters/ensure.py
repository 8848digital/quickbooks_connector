"""Two-way master data sync: Customer, Supplier and Item.

ERPNext -> QuickBooks
	ensure_master() returns the QuickBooks Id of an ERPNext record. If the record
	has none, it links to an active QuickBooks record with the same name, or
	creates one, and stores the Id on the ERPNext record. Invoice / bill pushes
	call ensure_sales_masters() / ensure_purchase_masters() first, so a missing
	customer, supplier or item no longer blocks the push.

QuickBooks -> ERPNext
	find_unlinked() lets the pull sync link a same-named ERPNext record instead
	of creating a duplicate (or failing on the duplicate name).

Names are matched exactly: Customer.customer_name <-> Customer.DisplayName,
Supplier.supplier_name <-> Vendor.DisplayName, Item.item_code <-> Item.Name
(the pull sync already creates items with item_code = QuickBooks Name).
"""

import frappe
from frappe import _
from frappe.utils import cint, strip_html

from quickbooks_connector.core.constants import MINOR_VERSION

DUPLICATE_NAME_CODE = "6240"

# QuickBooks limits: Item.Name 100, DisplayName 500 (we keep 100 for both).
QB_NAME_MAX = 100

SPECS = {
	"Customer": {"entity": "Customer", "name_field": "customer_name", "qb_field": "DisplayName"},
	"Supplier": {"entity": "Vendor", "name_field": "supplier_name", "qb_field": "DisplayName"},
	"Item": {"entity": "Item", "name_field": "item_code", "qb_field": "Name"},
}

# Preferred QuickBooks accounts for new items when the settings leave them blank.
_INCOME_SUBTYPES = ("SalesOfProductIncome", "ServiceFeeIncome", "OtherPrimaryIncome")
_SKIP_INCOME_SUBTYPES = ("DiscountsRefundsGiven", "UnappliedCashPaymentIncome")
_EXPENSE_SUBTYPES = ("SuppliesMaterialsCogs", "SuppliesMaterials", "OtherMiscellaneousServiceCost")
_SKIP_EXPENSE_SUBTYPES = ("UnappliedCashBillPaymentExpense",)


# ---------------------------------------------------------------- helpers


def auto_create_enabled(settings):
	"""'Create missing masters in QuickBooks' setting; on unless switched off."""
	value = getattr(settings, "auto_create_masters", None)
	return True if value is None or value == "" else bool(cint(value))


def qb_name(value, max_len=QB_NAME_MAX):
	"""A name QuickBooks accepts as-is.

	A ':' makes QuickBooks create a parent and a sub-item ("a:b" -> item "b"
	under a new item "a"), so it is replaced. Tabs/newlines are flattened.
	"""
	text = " ".join(str(value or "").replace(":", "-").split())
	return text[:max_len].strip()


def _quote(value):
	"""Escape a value for a QuickBooks query string literal."""
	return str(value).replace("\\", "\\\\").replace("'", "\\'")


def _api(api=None):
	if api:
		return api
	from quickbooks_connector.core.client import QuickBooksAPI

	return QuickBooksAPI()


def _query(api, sql):
	return api.make_request("query", params={"query": sql, "minorversion": MINOR_VERSION}).get(
		"QueryResponse", {}
	)


# ---------------------------------------------------------- ERPNext -> QB


def find_qb_id(api, doctype, display_name):
	"""Id of the active QuickBooks record with this exact name, or None.

	Inactive QuickBooks records are renamed "<name> (deleted)", so they never
	match and never block creating a new one.
	"""
	spec = SPECS[doctype]
	fields = "Id, Name, FullyQualifiedName" if doctype == "Item" else f"Id, {spec['qb_field']}"
	rows = _query(
		api,
		f"SELECT {fields} FROM {spec['entity']} WHERE {spec['qb_field']} = '{_quote(display_name)}'",
	).get(spec["entity"], [])
	if not rows:
		return None
	if doctype == "Item":
		# Sub-items share Names across parents: prefer the top-level item.
		top = [r for r in rows if r.get("FullyQualifiedName") in (None, r.get("Name"))]
		rows = top or rows
	return str(rows[0]["Id"])


def ensure_master(doctype, name, api=None):
	"""QuickBooks Id for an ERPNext Customer / Supplier / Item, linking to or
	creating the QuickBooks record when the ERPNext record has no Id yet."""
	qb_id = frappe.db.get_value(doctype, name, "quickbooks_id")
	if qb_id:
		return str(qb_id)

	spec = SPECS[doctype]
	api = _api(api)
	doc = frappe.get_doc(doctype, name)
	display = qb_name(doc.get(spec["name_field"]) or name)
	if not display:
		frappe.throw(_("{0} {1} has no name to use in QuickBooks").format(_(doctype), name))

	qb_id = find_qb_id(api, doctype, display)
	if qb_id:
		action = "Linked"
		other = frappe.db.get_value(doctype, {"quickbooks_id": qb_id, "name": ["!=", name]}, "name")
		if other:
			frappe.throw(
				_(
					"QuickBooks {0} '{1}' (Id {2}) is already linked to {3} {4}. "
					"Rename one of them in ERPNext or QuickBooks."
				).format(spec["entity"], display, qb_id, _(doctype), other)
			)
	else:
		action = "Created"
		qb_id = _create(api, doctype, doc, display)

	frappe.db.set_value(doctype, name, "quickbooks_id", qb_id, update_modified=False)
	from quickbooks_connector.core import entity_map as qb_entity_map

	qb_entity_map.record(doctype, name, spec["entity"], qb_id, "Push",
		origin="ERPNext" if action == "Created" else "QuickBooks")
	_log(f"{doctype} {action} in QuickBooks", doctype, name, {"quickbooks_id": qb_id, "name": display})
	return qb_id


def _create(api, doctype, doc, display):
	payload = PAYLOAD_BUILDERS[doctype](doc, display, api)
	entity = SPECS[doctype]["entity"]
	try:
		response = api.make_request(
			entity.lower(), method="POST", data=payload, params={"minorversion": MINOR_VERSION}
		)
	except Exception as e:
		if DUPLICATE_NAME_CODE in str(e):
			# DisplayName is unique across Customers, Vendors and Employees.
			frappe.throw(
				_(
					"Cannot create {0} '{1}' in QuickBooks: the name is already used by another "
					"QuickBooks customer, vendor or employee. Rename the {2} in ERPNext or the "
					"record in QuickBooks."
				).format(entity, display, _(doctype))
			)
		raise
	return str(response[entity]["Id"])


def ensure_sales_masters(si, api=None):
	"""Make sure the Sales Invoice customer and items exist in QuickBooks."""
	_ensure_document_masters("Customer", si.customer, si, api)


def ensure_purchase_masters(pi, api=None):
	"""Make sure the Purchase Invoice supplier and items exist in QuickBooks."""
	_ensure_document_masters("Supplier", pi.supplier, pi, api)


def _ensure_document_masters(party_type, party, doc, api):
	from quickbooks_connector.core.settings import get_settings

	if not auto_create_enabled(get_settings()):
		return
	api = _api(api)
	if party:
		ensure_master(party_type, party, api)
	for item_code in dict.fromkeys(row.item_code for row in doc.items if row.item_code):
		ensure_master("Item", item_code, api)


# --------------------------------------------------------------- payloads


def _contact_fields(doc, payload):
	if doc.get("email_id"):
		payload["PrimaryEmailAddr"] = {"Address": doc.email_id}
	if doc.get("mobile_no"):
		payload["PrimaryPhone"] = {"FreeFormNumber": doc.mobile_no}


def _primary_bill_addr(doctype, doc, settings):
	from frappe.contacts.doctype.address.address import get_default_address

	from quickbooks_connector.core.address import bill_addr

	address_name = doc.get(f"{doctype.lower()}_primary_address") or get_default_address(doctype, doc.name)
	if not address_name:
		return {}
	return bill_addr(frappe.db.get_value("Address", address_name, "*", as_dict=True), settings)


def _party_payload(doctype, doc, display, api):
	payload = {"DisplayName": display}
	# QuickBooks fixes a customer's / vendor's currency when it is created
	currency = doc.get("default_currency")
	company = getattr(api.settings, "company", None)
	if currency and company:
		try:
			home = frappe.get_cached_value("Company", company, "default_currency")
		except Exception:
			home = None
		if home and currency != home:
			payload["CurrencyRef"] = {"value": currency}
	if doc.get(f"{doctype.lower()}_type") == "Company":
		payload["CompanyName"] = display
	_contact_fields(doc, payload)
	addr = _primary_bill_addr(doctype, doc, api.settings)
	if addr:
		payload["BillAddr"] = addr
	return payload


def customer_payload(doc, display, api):
	return _party_payload("Customer", doc, display, api)


def vendor_payload(doc, display, api):
	"""
	The QuickBooks Vendor of a new supplier, with its 1099 flag and tax ID
	(#97).

	Parameters:
		doc (Document, required): The Supplier.
		display (str, required): The QuickBooks display name.
		api (QuickBooksAPI, required): QuickBooks client.

	Returns:
		dict: The payload.
	"""
	from quickbooks_connector.masters import contractor

	return contractor.add_to_payload(_party_payload("Supplier", doc, display, api), doc, lambda key: True)


def item_payload(doc, display, api):
	"""Stock items go in as NonInventory: ERPNext stays the owner of stock
	quantities, so QuickBooks does not track a second (diverging) quantity."""
	payload = {
		"Name": display,
		"Type": "NonInventory" if cint(doc.get("is_stock_item")) else "Service",
		"Active": not cint(doc.get("disabled")),
	}
	# QuickBooks Name = item_code; the item name is the description
	description = doc.get("item_name") or strip_html(doc.get("description") or "").strip()
	if description:
		payload["Description"] = description[:4000]

	is_sales = cint(doc.get("is_sales_item"))
	is_purchase = cint(doc.get("is_purchase_item"))
	if is_sales or not is_purchase:
		payload["IncomeAccountRef"] = {"value": item_income_id(doc, api)}
	if is_purchase:
		payload["ExpenseAccountRef"] = {"value": expense_account_id(api)}
		if description:
			payload["PurchaseDesc"] = description[:1000]
	return payload


PAYLOAD_BUILDERS = {"Customer": customer_payload, "Supplier": vendor_payload, "Item": item_payload}


# --------------------------------------------------------------- accounts


def item_income_id(doc, api):
	"""
	QuickBooks income account of a new item made in ERPNext: the QuickBooks
	account of the item's ERPNext income account (#91), else
	income_account_id().

	Parameters:
		doc (Document, required): The Item.
		api (QuickBooksAPI, required): QuickBooks client.

	Returns:
		str: The QuickBooks account id.
	"""
	from quickbooks_connector.masters import item_accounts as qb_item_accounts

	mapped = None
	if not qb_item_accounts.is_charge_item(doc.get("item_code") or doc.name) and getattr(api.settings, "company", None):
		mapped = qb_item_accounts.qbo_income_id(api, api.settings, doc.name)
	return mapped or income_account_id(api)


def income_account_id(api):
	"""QuickBooks income account for new items: the setting, else the first
	of Sales of Product Income / Services / other primary income."""
	configured = getattr(api.settings, "qb_item_income_account", None)
	if configured:
		return str(configured)
	return _pick_account(api, "Income", _INCOME_SUBTYPES, _SKIP_INCOME_SUBTYPES)


def expense_account_id(api):
	"""QuickBooks expense account for new items: the setting, else the account
	bills already use (mapped Expense / COGS), else a supplies / COGS account."""
	configured = getattr(api.settings, "qb_item_expense_account", None)
	if configured:
		return str(configured)
	from quickbooks_connector.purchases.bill_lines import get_qb_expense_account_id

	mapped = get_qb_expense_account_id(api.settings)
	if mapped:
		return str(mapped)
	return _pick_account(
		api, "('Cost of Goods Sold', 'Expense')", _EXPENSE_SUBTYPES, _SKIP_EXPENSE_SUBTYPES
	)


def _pick_account(api, account_type, preferred, skipped):
	# cached per client: one push / bulk run looks each account type up once
	cache = api.__dict__.setdefault("_qb_master_accounts", {})
	if account_type in cache:
		return cache[account_type]

	where = f"AccountType IN {account_type}" if account_type.startswith("(") else f"AccountType = '{account_type}'"
	rows = [
		r
		for r in _query(api, f"SELECT Id, Name, AccountSubType FROM Account WHERE {where} AND Active = true").get(
			"Account", []
		)
		if r.get("AccountSubType") not in skipped
	]
	if not rows:
		frappe.throw(
			_("No active {0} account found in QuickBooks for new items. Set one in Quickbooks Setting.").format(
				account_type
			)
		)
	rank = {subtype: i for i, subtype in enumerate(preferred)}
	rows.sort(key=lambda r: rank.get(r.get("AccountSubType"), len(preferred)))
	cache[account_type] = str(rows[0]["Id"])
	return cache[account_type]


# ---------------------------------------------------------- QB -> ERPNext


def find_unlinked(doctype, display_name):
	"""ERPNext record with this exact name and no QuickBooks Id yet, or None."""
	if not display_name:
		return None
	return frappe.db.get_value(
		doctype,
		{SPECS[doctype]["name_field"]: display_name, "quickbooks_id": ["is", "not set"]},
		"name",
	)


# ------------------------------------------------------------------- bulk


def unlinked_names(doctype):
	"""Enabled ERPNext records that have no QuickBooks Id yet."""
	filters = {"quickbooks_id": ["is", "not set"], "disabled": 0}
	if doctype == "Item":
		filters["has_variants"] = 0  # templates never appear on invoices
	return frappe.get_all(doctype, filters=filters, pluck="name", order_by="creation asc")


def push_missing(doctypes=("Customer", "Supplier", "Item"), api=None):
	"""Link or create every unlinked ERPNext master in QuickBooks.

	One failure does not stop the rest; each one is returned (and logged).
	"""
	api = _api(api)
	summary = {}
	for doctype in doctypes:
		done, errors = 0, []
		for name in unlinked_names(doctype):
			try:
				ensure_master(doctype, name, api)
				frappe.db.commit()
				done += 1
			except Exception as e:
				frappe.db.rollback()
				frappe.clear_messages()
				errors.append({"name": name, "error": str(e)[:300]})
		summary[doctype] = {"synced": done, "failed": len(errors), "errors": errors}
	return summary


def _log(action, doctype, name, details):
	from quickbooks_connector.core.sync_log import log_action

	log_action(action, details, status="Success", entity_type=doctype, entity_id=name)
