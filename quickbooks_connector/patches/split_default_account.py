# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""The "Default Account" setting had two jobs: the fallback account of pulled
payments and the income account of imported items. Pulled payments now use
(or create) the account QuickBooks uses, with no fallback, so only the income
account is kept: copy the old value into it, when it is empty."""

import frappe

DOCTYPE = "Quickbooks Setting"


def execute():
	"""
	Copy default_account into default_income_account of every Quickbooks Setting.

	Returns:
		None
	"""
	if not frappe.db.has_column(DOCTYPE, "default_account"):
		return
	for row in frappe.db.sql(f"select name, default_account from `tab{DOCTYPE}` where ifnull(default_account, '') != ''", as_dict=True):
		if not frappe.db.get_value(DOCTYPE, row.name, "default_income_account"):
			frappe.db.set_value(DOCTYPE, row.name, {"default_income_account": row.default_account}, update_modified=False)
