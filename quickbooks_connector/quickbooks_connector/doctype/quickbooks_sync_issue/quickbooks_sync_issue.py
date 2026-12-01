# Copyright (c) 2026, sms and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class QuickBooksSyncIssue(Document):
	pass


def on_doctype_update():
	frappe.db.add_index("QuickBooks Sync Issue", ["resolution", "direction", "qbo_entity", "qbo_id"])
	frappe.db.add_index("QuickBooks Sync Issue", ["resolution", "reference_doctype", "reference_name"])
	frappe.db.add_index("QuickBooks Sync Issue", ["resolution", "next_retry_at"])
