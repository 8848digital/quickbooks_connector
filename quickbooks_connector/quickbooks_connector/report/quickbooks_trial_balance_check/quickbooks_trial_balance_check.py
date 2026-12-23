# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""QuickBooks Trial Balance Check: the Trial Balance (as of a date) or the
Profit and Loss (for a range), QuickBooks vs ERPNext per account, with the
likely cause and the documents of each difference. Read-only: see
quickbooks_connector.reconcile_trial_balance."""

import frappe
from frappe import _
from frappe.utils import cint

from quickbooks_connector import reconcile_trial_balance as rtb


def execute(filters=None):
	"""
	Script report entry point.

	Parameters:
		filters (dict, optional): company, kind, as_of, from_date, to_date, show_zero, show_documents.

	Returns:
		tuple: (columns, data, message).
	"""
	filters = frappe._dict(filters or {})
	from quickbooks_connector.core.settings import get_settings

	settings = get_settings()
	if not settings.is_connected:
		frappe.throw(_("Not connected to QuickBooks"))
	result = rtb.check(filters.company or settings.company, filters.kind or rtb.TRIAL_BALANCE, filters.as_of,
		filters.from_date, filters.to_date, cint(filters.show_zero), cint(filters.show_documents), settings=settings)
	start, end = result["period"]
	message = _("{0}: {1} match, {2} mismatch. {3}, amounts in {4}.").format(result["kind"], result["match"],
		result["mismatch"], _("As of {0}, income and expense from {1}").format(end, start)
		if result["kind"] == rtb.TRIAL_BALANCE else _("{0} to {1}").format(start, end), result["home"])
	return columns(), data(result), message


def columns():
	"""The report columns."""
	return [
		{"fieldname": "status", "label": _("Status"), "fieldtype": "Data", "width": 70},
		{"fieldname": "qbo_account", "label": _("QuickBooks Account"), "fieldtype": "Data", "width": 220},
		{"fieldname": "erp_accounts", "label": _("ERPNext Account(s)"), "fieldtype": "Data", "width": 220},
		{"fieldname": "currency", "label": _("Currency"), "fieldtype": "Data", "width": 70},
		{"fieldname": "quickbooks", "label": _("QuickBooks"), "fieldtype": "Float", "precision": 2, "width": 120},
		{"fieldname": "erpnext", "label": _("ERPNext"), "fieldtype": "Float", "precision": 2, "width": 120},
		{"fieldname": "diff", "label": _("Difference"), "fieldtype": "Float", "precision": 2, "width": 110},
		{"fieldname": "cause", "label": _("Likely Cause / Note"), "fieldtype": "Data", "width": 380},
		{"fieldname": "reference_doctype", "label": _("Document Type"), "fieldtype": "Link", "options": "DocType", "width": 130},
		{"fieldname": "reference_name", "label": _("Document"), "fieldtype": "Dynamic Link", "options": "reference_doctype",
			"width": 170},
		{"fieldname": "qbo_txn", "label": _("QuickBooks Transaction"), "fieldtype": "Data", "width": 170},
	]


def data(result):
	"""Account rows (indent 0) and their documents (indent 1)."""
	out = []
	for row in result["rows"]:
		out.append({"status": "✓" if row["ok"] else "✗", "qbo_account": row["qbo_account"] or _("(not linked)"),
			"erp_accounts": ", ".join(row["erp_accounts"]) or _("(not linked)"), "currency": row["currency"],
			"quickbooks": row["quickbooks"], "erpnext": row["erpnext"], "diff": row["diff"],
			"cause": "; ".join(row["causes"]), "indent": 0})
		for doc in row["documents"]:
			out.append({"status": "", "qbo_account": doc["side"], "erp_accounts": "", "currency": "",
				"quickbooks": doc["quickbooks"], "erpnext": doc["erpnext"], "diff": round(doc["erpnext"] - doc["quickbooks"], 2),
				"cause": doc["note"], "reference_doctype": doc["reference_doctype"], "reference_name": doc["reference_name"],
				"qbo_txn": " ".join(filter(None, (doc["qbo_type"], doc["qbo_txn"], doc["date"]))), "indent": 1})
	return out
