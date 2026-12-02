# Copyright (c) 2026, sms and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class QuickBooksEntityMap(Document):
	pass


def on_doctype_update():
	# one row per QuickBooks record (ids are per company and entity)
	frappe.db.add_unique("QuickBooks Entity Map", ["realm_id", "qbo_entity", "qbo_id"], constraint_name="unique_qbo_record")
	frappe.db.add_index("QuickBooks Entity Map", ["reference_doctype", "reference_name"])
