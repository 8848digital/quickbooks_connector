# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Payment Terms Template <-> QuickBooks Term, matched by name.

ERPNext -> QuickBooks: term_ref() links the QuickBooks Term with the same name,
or creates it ("Net 30": due 30 days after the invoice date).
QuickBooks -> ERPNext: template_for() finds the Payment Terms Template with
the Term's name, or creates it with one Payment Term.

Only simple terms map: one installment, due N days after the invoice date.
Anything else raises NotSupported ("Not supported yet: ...") for a Sync Issue.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

from quickbooks_connector.core.constants import MINOR_VERSION

PARAMS = {"minorversion": MINOR_VERSION}
DAYS_AFTER_INVOICE = "Day(s) after invoice date"


class NotSupported(frappe.ValidationError):
	"""A payment term QuickBooks or ERPNext can't represent."""


def term_ref(api, template):
	"""
	QuickBooks TermRef for a Payment Terms Template, creating the Term if needed.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		template (str, required): Payment Terms Template name.

	Returns:
		dict: {"value": Term Id, "name": Term name}. Raises NotSupported.
	"""
	days = due_days(template)
	name = template[:31]  # QuickBooks Term.Name limit
	rows = api.make_request("query", params={**PARAMS, "query": f"select * from Term where Name = '{name.replace(chr(39), chr(92) + chr(39))}'"}
		).get("QueryResponse", {}).get("Term", [])
	if rows:
		return {"value": str(rows[0]["Id"]), "name": rows[0]["Name"]}
	term = api.make_request("term", method="POST", data={"Name": name, "DueDays": days}, params=PARAMS)["Term"]
	return {"value": str(term["Id"]), "name": term["Name"]}


def due_days(template):
	"""
	Days after the invoice date of a one-installment template.

	Parameters:
		template (str, required): Payment Terms Template name.

	Returns:
		int: The credit days. Raises NotSupported for other templates.
	"""
	rows = frappe.get_all("Payment Terms Template Detail", filters={"parent": template},
		fields=["credit_days", "due_date_based_on", "invoice_portion"])
	if len(rows) != 1 or flt(rows[0].invoice_portion) != 100 or rows[0].due_date_based_on != DAYS_AFTER_INVOICE:
		raise NotSupported(_("Not supported yet: payment terms \"{0}\" in QuickBooks. QuickBooks terms have one "
			"installment due a number of days after the invoice date.").format(template))
	return cint(rows[0].credit_days)


def template_for(api, ref):
	"""
	Payment Terms Template for a QuickBooks TermRef, creating it if needed.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		ref (dict, required): The QuickBooks SalesTermRef / TermRef.

	Returns:
		str: The template name. Raises NotSupported for a date-driven Term.
	"""
	term = api.make_request(f"term/{ref['value']}", params=PARAMS)["Term"]
	name = term["Name"]
	if frappe.db.exists("Payment Terms Template", name):
		return name
	if term.get("Type") == "DATE_DRIVEN" or term.get("DueDays") is None:
		raise NotSupported(_("Not supported yet: QuickBooks term \"{0}\" is due on a day of the month. "
			"Create the Payment Terms Template in ERPNext by hand.").format(name))
	days = cint(term["DueDays"])
	if not frappe.db.exists("Payment Term", name):
		frappe.get_doc({"doctype": "Payment Term", "payment_term_name": name, "invoice_portion": 100,
			"due_date_based_on": DAYS_AFTER_INVOICE, "credit_days": days}).insert(ignore_permissions=True)
	frappe.get_doc({"doctype": "Payment Terms Template", "template_name": name, "terms": [{
		"payment_term": name, "invoice_portion": 100, "due_date_based_on": DAYS_AFTER_INVOICE,
		"credit_days": days}]}).insert(ignore_permissions=True)
	return name
