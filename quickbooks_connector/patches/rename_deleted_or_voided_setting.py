# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""The setting "When a document made in ERPNext is deleted in QuickBooks"
now covers voids too: its field deleted_in_quickbooks_action is renamed
deleted_or_voided_in_quickbooks_action. Copy the value chosen so far into the
new field (the old column stays in the table, unused)."""

import frappe

DOCTYPE = "Quickbooks Setting"
OLD = "deleted_in_quickbooks_action"
NEW = "deleted_or_voided_in_quickbooks_action"
CHOICES = ("Keep and flag", "Cancel in ERPNext")


def execute():
	"""
	Copy deleted_in_quickbooks_action into deleted_or_voided_in_quickbooks_action
	of every Quickbooks Setting.

	Returns:
		None
	"""
	if not frappe.db.has_column(DOCTYPE, OLD) or not frappe.db.has_column(DOCTYPE, NEW):
		return
	for row in frappe.db.sql(f"select name, `{OLD}` as value from `tab{DOCTYPE}`", as_dict=True):
		if row.value in CHOICES:
			frappe.db.set_value(DOCTYPE, row.name, NEW, row.value, update_modified=False)
