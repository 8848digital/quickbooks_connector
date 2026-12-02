"""Multi-currency helpers (phase 4)."""

import frappe
from frappe import _


def party_account(party_type, party, company, currency):
	frappe.throw(_("{0} {1} uses {2}; multi-currency is not available yet").format(party_type, party, currency))
