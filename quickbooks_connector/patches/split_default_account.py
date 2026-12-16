# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""The "Default Account" setting had two jobs: the fallback account of pulled
payments and the income account of imported items. It is now two settings.
Copy the old value into both, when they are empty."""

import frappe

DOCTYPE = "Quickbooks Setting"


def execute():
	"""
	Copy default_account into the two new settings of every Quickbooks Setting.

	Returns:
		None
	"""
	if not frappe.db.has_column(DOCTYPE, "default_account"):
		return
	for row in frappe.db.sql(f"select name, default_account from `tab{DOCTYPE}` where ifnull(default_account, '') != ''", as_dict=True):
		values = frappe.db.get_value(DOCTYPE, row.name, ["pulled_payment_fallback_account", "default_income_account"], as_dict=True)
		updates = {field: row.default_account for field in ("pulled_payment_fallback_account", "default_income_account")
			if not values.get(field)}
		if updates:
			frappe.db.set_value(DOCTYPE, row.name, updates, update_modified=False)
