# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Base records a blank test site needs before the first test.

test_guard.bootstrap_site gives the site ERPNext's test setup (company
"Wind Power LLC", chart of accounts). This module adds what the
connector's tests use, the same names as the sandbox company of the
manual tests:

| Record             | Values                                                  |
|--------------------|---------------------------------------------------------|
| Company            | US Test Co (abbr UTC, USD, standard chart)              |
| Accounts           | Checking, Savings, EUR Petty Cash (Bank); Mastercard,   |
|                    | Visa (Bank under Current Liabilities: QuickBooks credit |
|                    | cards); Advertising (expense); Debtors EUR              |
| Currency           | EUR enabled                                             |
| Quickbooks Setting | US Test Co, realm TEST-REALM, not connected, no tokens  |

Code under test that reads the settings without a mock (the Entity Map
realm, the push registry key, the Sync Dashboard) finds them, and no test
depends on the data of a working site.

Runs only on a test site (test_guard.is_test_site): from before_tests and
from tests/__init__.py. Each step does nothing when its record exists.
"""

import frappe

TEST_REALM = "TEST-REALM"
SETTINGS_DOCTYPE = "Quickbooks Setting"
TEST_COMPANY, TEST_ABBR = "US Test Co", "UTC"
# (account name, parent group without abbr, account type, currency)
TEST_ACCOUNTS = (
	("Checking", "Bank Accounts", "Bank", "USD"),
	("Savings", "Bank Accounts", "Bank", "USD"),
	("EUR Petty Cash", "Bank Accounts", "Bank", "EUR"),
	("Mastercard", "Current Liabilities", "Bank", "USD"),
	("Visa", "Current Liabilities", "Bank", "USD"),
	("Advertising", "Indirect Expenses", "", "USD"),
	("Debtors EUR", "Accounts Receivable", "Receivable", "EUR"),
)


def ensure_base():
	"""
	Make every base record of the test site (see the table above).

	Returns:
		None
	"""
	from quickbooks_connector.core import test_guard

	if not test_guard.is_test_site():
		return
	ensure_test_company()
	ensure_test_settings()


def ensure_test_company():
	"""
	Make company US Test Co with the standard chart and the test accounts,
	and enable EUR.

	Returns:
		str: The company name.
	"""
	if not frappe.db.exists("Company", TEST_COMPANY):
		company = frappe.get_doc({"doctype": "Company", "company_name": TEST_COMPANY, "abbr": TEST_ABBR,
			"default_currency": "USD", "country": "United States",
			"create_chart_of_accounts_based_on": "Standard Template", "chart_of_accounts": "Standard"})
		company.flags.ignore_permissions = True
		company.insert()
	frappe.db.set_value("Currency", "EUR", "enabled", 1)
	for name, parent, account_type, currency in TEST_ACCOUNTS:
		_ensure_account(name, parent, account_type, currency)
	frappe.db.commit()
	return TEST_COMPANY


def _ensure_account(name, parent, account_type, currency):
	"""
	Make one ledger account of US Test Co when it is missing.

	Parameters:
		name (str, required): Account name without abbr.
		parent (str, required): Parent group without abbr.
		account_type (str, required): ERPNext account type, or "".
		currency (str, required): Account currency.

	Returns:
		str: The account (with abbr).
	"""
	full = f"{name} - {TEST_ABBR}"
	if not frappe.db.exists("Account", full):
		account = frappe.get_doc({"doctype": "Account", "account_name": name, "company": TEST_COMPANY,
			"parent_account": f"{parent} - {TEST_ABBR}", "account_type": account_type, "account_currency": currency,
			"is_group": 0})
		account.flags.ignore_permissions = True
		account.insert()
	return full


def ensure_test_settings():
	"""
	Make the test site's Quickbooks Setting when it has none: company
	US Test Co (else the first company), realm TEST_REALM, not connected,
	no tokens.

	Returns:
		str | None: The settings name, or None when the site has no company
			yet or is not a test site.
	"""
	from quickbooks_connector.core import test_guard

	if not test_guard.is_test_site():
		return None
	existing = frappe.get_all(SETTINGS_DOCTYPE, pluck="name", limit=1)
	if existing:
		return existing[0]
	company = TEST_COMPANY if frappe.db.exists("Company", TEST_COMPANY) else \
		frappe.db.get_value("Company", {}, "name", order_by="creation asc")
	if not company:
		return None
	doc = frappe.get_doc({"doctype": SETTINGS_DOCTYPE, "company": company, "realm_id_company_id": TEST_REALM,
		"is_connected": 0})
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.insert()
	frappe.db.commit()
	return doc.name


def ensure_customer(name, qbo_id):
	"""
	A customer linked to a QuickBooks id, made once.

	Parameters:
		name (str, required): Customer name.
		qbo_id (str, required): Its QuickBooks Customer id.

	Returns:
		frappe._dict: name, quickbooks_id.
	"""
	if not frappe.db.exists("Customer", name):
		doc = frappe.get_doc({"doctype": "Customer", "customer_name": name, "customer_type": "Company",
			"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
			"territory": frappe.db.get_value("Territory", {"is_group": 0}, "name") or "All Territories"})
		doc.flags.ignore_permissions = True
		doc.insert()
	frappe.db.set_value("Customer", name, "quickbooks_id", qbo_id, update_modified=False)
	return frappe._dict(name=name, quickbooks_id=qbo_id)


def ensure_service_item(code, qbo_id):
	"""
	A non-stock sales item linked to a QuickBooks id, made once.

	Parameters:
		code (str, required): Item code.
		qbo_id (str, required): Its QuickBooks Item id.

	Returns:
		frappe._dict: name, quickbooks_id.
	"""
	if not frappe.db.exists("Item", code):
		doc = frappe.get_doc({"doctype": "Item", "item_code": code, "item_name": code, "is_stock_item": 0,
			"is_sales_item": 1, "stock_uom": "Nos", "item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name")})
		doc.flags.ignore_permissions = True
		doc.insert()
	frappe.db.set_value("Item", code, "quickbooks_id", qbo_id, update_modified=False)
	return frappe._dict(name=code, quickbooks_id=qbo_id)


def ensure_price_list(name, currency, selling=1):
	"""
	An enabled price list, made once.

	Parameters:
		name (str, required): Price list name.
		currency (str, required): Its currency.
		selling (int, optional): 1 for selling, 0 for buying.

	Returns:
		str: The price list name.
	"""
	if not frappe.db.exists("Price List", name):
		doc = frappe.get_doc({"doctype": "Price List", "price_list_name": name, "currency": currency,
			"selling": selling, "buying": 0 if selling else 1, "enabled": 1})
		doc.flags.ignore_permissions = True
		doc.insert()
	return name
