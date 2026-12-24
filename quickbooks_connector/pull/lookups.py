# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""The masters a pulled document needs: party, item, expense account, tax
rate and tax account, found or created (a part of PullContext)."""

import frappe
from frappe import _

from quickbooks_connector.tax import masters as qb_tax_masters
from quickbooks_connector.pull import specs as pull_specs
from quickbooks_connector.core.constants import MINOR_VERSION


class PullLookups:
	"""Finds or creates the masters a pulled document needs (a part of PullContext)."""

	def ensure_party(self, spec, ref):
		from quickbooks_connector.masters.party_pull import create_or_update_customer, create_or_update_supplier

		doctype = spec.party_type
		name_field = "customer_name" if doctype == "Customer" else "supplier_name"
		name = frappe.db.get_value(doctype, {"quickbooks_id": ref["value"]})
		if name:
			return name
		name = frappe.db.get_value(doctype, {name_field: ref.get("name"), "quickbooks_id": ["is", "not set"]})
		if name:
			frappe.db.set_value(doctype, name, "quickbooks_id", ref["value"], update_modified=False)
			return name
		if doctype == "Customer":
			qbo = self.api.make_request(f"customer/{ref['value']}", params={"minorversion": MINOR_VERSION})["Customer"]
			result = create_or_update_customer(qbo)
		else:
			qbo = self.api.make_request(f"vendor/{ref['value']}", params={"minorversion": MINOR_VERSION})["Vendor"]
			result = create_or_update_supplier(qbo)
		if result == "error":
			frappe.throw(_("Could not create {0} {1} (see Error Log)").format(_(doctype), ref.get("name")))
		name = frappe.db.get_value(doctype, {"quickbooks_id": ref["value"]})
		if not name:
			frappe.throw(_("{0} {1} was not created").format(_(doctype), ref.get("name")))
		currency = (qbo.get("CurrencyRef") or {}).get("value")
		if currency and currency != frappe.get_cached_value("Company", self.company, "default_currency"):
			from quickbooks_connector.core import currency as qb_currency

			qb_currency.party_account(doctype, name, self.company, currency)
		return name

	def ensure_customer(self, ref):
		return self.ensure_party(pull_specs.SPECS["Invoice"], ref)

	def ensure_item(self, ref):
		from quickbooks_connector.masters.item_pull import create_or_update_item

		name = frappe.db.get_value("Item", {"quickbooks_id": ref["value"]})
		if name:
			return name
		qbo_item = self.api.make_request(f"item/{ref['value']}", params={"minorversion": MINOR_VERSION})["Item"]
		if qbo_item.get("Type") == "Category":
			frappe.throw(_("Line item {0} is a QuickBooks category").format(ref.get("name")))
		if create_or_update_item(qbo_item) == "error":
			frappe.throw(_("Could not create item {0} (see Error Log: Item Processing Error)").format(ref.get("name")))
		name = frappe.db.get_value("Item", {"quickbooks_id": ref["value"]})
		if not name:
			frappe.throw(_("Item {0} was not created").format(ref.get("name")))
		return name

	def ensure_expense_account(self, ref):
		"""ERPNext account for a QuickBooks account on a bill / expense line:
		same name in the company, else created under the group for its
		QuickBooks account type (qb_accounts)."""
		from quickbooks_connector.masters import accounts as qb_accounts

		return qb_accounts.ensure_account(self, ref)

	def tax_rate(self, detail):
		ref = detail.get("TaxRateRef") or {}
		rate_id = ref.get("value")
		if rate_id and rate_id not in self._tax_rates:
			rate = self.api.make_request(f"taxrate/{rate_id}", params={"minorversion": MINOR_VERSION}).get("TaxRate", {})
			self._tax_rates[rate_id] = (rate.get("Name") or ref.get("name") or f"Tax rate {rate_id}", rate.get("RateValue"))
		name, value = self._tax_rates.get(rate_id, (ref.get("name") or "Sales tax", None))
		return name, detail.get("TaxPercent") if detail.get("TaxPercent") is not None else value

	def ensure_tax_account(self, rate_name, percent, record, rate_id=None):
		"""
		Tax account of a tax line: "<state> - <rate>" (the state of the ship-to
		or bill-to address) when it exists, else the account the Entity Map
		links to the TaxRate (qb_tax_masters), else a new account, linked to
		the TaxRate so the next state does not make a second one.

		Parameters:
			rate_name (str, required): QuickBooks TaxRate name.
			percent (float, optional): The rate.
			record (dict, required): The QuickBooks transaction.
			rate_id (str, optional): QuickBooks TaxRate id.

		Returns:
			str: The account name.
		"""
		state = ((record.get("ShipAddr") or record.get("BillAddr") or {}).get("CountrySubDivisionCode") or "").strip()
		account_name = f"{state} - {rate_name}" if state and not rate_name.upper().startswith(state.upper()) else rate_name
		account_name = account_name[:120]
		existing = frappe.db.get_value("Account", {"company": self.company, "account_name": account_name, "is_group": 0})
		if existing:
			return existing
		mapped = qb_tax_masters.mapped_account(rate_id, self.company)
		if mapped:
			return mapped
		account = qb_tax_masters.create_tax_account(self.company, account_name, percent,
			qb_tax_masters.tax_parent(self.settings, self.company))
		qb_tax_masters.link_rate(rate_id, account)
		return account
