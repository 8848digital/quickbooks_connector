# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""The income account of an item, owned by the system the item was made in
(#91).

QuickBooks books an invoice line to the item's IncomeAccountRef; ERPNext
books it to the row's income account, which comes from the item's defaults.
To keep both on one account:

- item made in ERPNext (Entity Map origin ERPNext): the push sets
  IncomeAccountRef to the QuickBooks account of the ERPNext income account
  (Item Default, Item Group default, Brand default, company default);
- item made in QuickBooks (origin QuickBooks): QuickBooks is not changed; the
  pull sets the ERPNext Item Default income account (for the company) to the
  ERPNext account of IncomeAccountRef (Account Links, Entity Map, the same
  name of the same kind, else a new account, as for other pulled accounts).

"ERPNext charge - <account>" items are left alone: qb_totals.charge_item
sets their income account.

Example: item Design made in QuickBooks on "Design income" -> ERPNext Item
Default income account "Design income - UTC" (created when missing); item
HOSE-P3 made in ERPNext on Sales - UTC -> QuickBooks IncomeAccountRef
"Sales".
"""

import frappe

from quickbooks_connector.core.constants import MINOR_VERSION

CHARGE_ITEM_PREFIX = "ERPNext charge - "


def is_charge_item(name):
	"""
	Whether the item is a charge item of qb_totals.

	Parameters:
		name (str, required): Item code or QuickBooks item name.

	Returns:
		bool
	"""
	return str(name or "").startswith(CHARGE_ITEM_PREFIX)


def origin(item_code):
	"""
	Where the item was made: the Entity Map origin of its Item row.

	Parameters:
		item_code (str, required): The Item.

	Returns:
		str: "ERPNext", "QuickBooks" or None.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map

	return frappe.db.get_value(qb_entity_map.DOCTYPE, {"reference_doctype": "Item", "reference_name": item_code,
		"qbo_entity": "Item", "status": "Linked"}, "origin")


def erpnext_income_account(item_code, company):
	"""
	The income account ERPNext gives a sales row of the item: Item Default,
	Item Group default, Brand default, then the company's default income
	account.

	Parameters:
		item_code (str, required): The Item.
		company (str, required): The company.

	Returns:
		str: The account, or None.
	"""
	from erpnext.setup.doctype.brand.brand import get_brand_defaults
	from erpnext.setup.doctype.item_group.item_group import get_item_group_defaults
	from erpnext.stock.doctype.item.item import get_item_defaults

	if not item_code or not company or not frappe.db.exists("Item", item_code):
		return None
	return (get_item_defaults(item_code, company).get("income_account")
		or get_item_group_defaults(item_code, company).get("income_account")
		or get_brand_defaults(item_code, company).get("income_account")
		or frappe.get_cached_value("Company", company, "default_income_account"))


def qbo_income_id(api, settings, item_code, read_only=False):
	"""
	The QuickBooks account of the item's ERPNext income account, without
	creating one (Account Links, Entity Map, the same name).

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		settings (Document, required): Quickbooks Setting.
		item_code (str, required): The Item.
		read_only (bool, optional): Save nothing (a same-name match is not
			stored as an Account Link): for dry runs.

	Returns:
		str: The QuickBooks account id, or None (no income account, or not in
			QuickBooks).
	"""
	from quickbooks_connector.masters import accounts as qb_accounts

	account = erpnext_income_account(item_code, settings.company)
	if not account:
		return None
	if read_only:
		found = qb_accounts.find_qbo_account(api, settings, account)
		return str(found["Id"]) if found else None
	try:
		return str(qb_accounts.qbo_account_for(api, settings, account, create=False)["Id"])
	except frappe.ValidationError:
		frappe.clear_messages()
		return None


def erpnext_account_for(ctx, qbo_id, create=True):
	"""
	The ERPNext account of a QuickBooks account: an Account Link or the Entity
	Map (of the same kind), else the same name (qb_accounts.ensure_account,
	which creates the account when create is set).

	Parameters:
		ctx (object, required): company, api (qb_accounts.ensure_account context).
		qbo_id (str, required): QuickBooks account id.
		create (bool, optional): Create the ERPNext account when missing.

	Returns:
		str: The account, or None.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.masters import accounts as qb_accounts
	from quickbooks_connector.core.settings import get_settings

	qbo_id = str(qbo_id)
	qbo = qb_accounts.qbo_account(ctx, qbo_id)
	if not qbo:
		return None
	candidates = [row.erpnext_account for row in get_settings().get("account_links") or []
		if str(row.qbo_account_id) == qbo_id]
	candidates += frappe.get_all(qb_entity_map.DOCTYPE, filters={"qbo_entity": "Account", "qbo_id": qbo_id,
		"reference_doctype": "Account", "status": "Linked"}, pluck="reference_name")
	for name in candidates:
		acc = frappe.db.get_value("Account", name, ["company", "is_group", "root_type"], as_dict=True)
		if acc and acc.company == ctx.company and not acc.is_group and qb_accounts.compatible(qbo, acc.root_type):
			return name
	if create:
		return qb_accounts.ensure_account(ctx, {"value": qbo_id, "name": qbo.get("FullyQualifiedName")})
	name = (qbo.get("Name") or "").strip()
	return qb_accounts._same_name_account(ctx.company, name, qbo) or qb_accounts._same_name_account(
		ctx.company, (qbo.get("FullyQualifiedName") or name).replace(":", " ").strip(), qbo)


def set_item_income_account(item_code, company, account):
	"""
	Set the Item Default income account of the company (the row is added
	when missing). Written directly: the Item is not saved, so no push hook
	runs.

	Parameters:
		item_code (str, required): The Item.
		company (str, required): The company.
		account (str, required): The income account.

	Returns:
		bool: True when it changed.
	"""
	item = frappe.get_doc("Item", item_code)
	row = next((d for d in item.item_defaults if d.company == company), None)
	if row and row.income_account == account:
		return False
	if row:
		frappe.db.set_value("Item Default", row.name, "income_account", account, update_modified=False)
	else:
		item.append("item_defaults", {"company": company, "income_account": account}).db_insert()
	item.clear_cache()
	return True


def qbo_item(api, qbo_id):
	"""
	The QuickBooks Item.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		qbo_id (str, required): The item id.

	Returns:
		dict: The item ({} when missing).
	"""
	return api.make_request(f"item/{qbo_id}", params={"minorversion": MINOR_VERSION}, missing_ok=True).get("Item") or {}
