"""Credit notes / debit notes pulled from QuickBooks: link them to the
invoice / bill QuickBooks applied them to (phase 3)."""

import frappe
from frappe import _


def link_credit_notes(ctx, spec, record, credit_links):
	frappe.throw(_("Linking QuickBooks credits to invoices is not available yet"))
