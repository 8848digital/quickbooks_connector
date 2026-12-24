# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Building the ERPNext Sales / Purchase Invoice of a QuickBooks record:
items, charges, discount and tax rows (a part of PullContext)."""

import frappe
from frappe import _
from frappe.utils import flt, getdate, now_datetime

from quickbooks_connector.sales import sales_receipt_pull as qb_sales_receipts
from quickbooks_connector.masters import classes as qb_classes
from quickbooks_connector.tax import masters as qb_tax_masters
from quickbooks_connector.pull import documents as pull_docs
from quickbooks_connector.pull import edits as pull_edits
from quickbooks_connector.pull import specs as pull_specs
from quickbooks_connector.pull import taxes as pull_taxes
from quickbooks_connector.core.constants import MINOR_VERSION


class PullBuilder:
	"""Builds the ERPNext document of a QuickBooks record (a part of PullContext)."""

	def build(self, spec, record, amended_from=None):
		sign = -1 if spec.is_return else 1
		currency = (record.get("CurrencyRef") or {}).get("value") or frappe.get_cached_value(
			"Company", self.company, "default_currency"
		)
		posting_date = getdate(record.get("TxnDate"))
		due_date = getdate(record.get("DueDate") or record.get("TxnDate"))
		memo = (record.get("CustomerMemo") or {}).get("value") or record.get("PrivateNote") or record.get("Memo")

		doc = frappe.new_doc(spec.doctype)
		doc.flags.from_quickbooks = True
		doc.flags.ignore_permissions = True
		doc.update({
			"company": self.company,
			"posting_date": posting_date,
			"set_posting_time": 1,
			"due_date": max(due_date, posting_date),
			"currency": currency,
			"conversion_rate": flt(record.get("ExchangeRate")) or 1,
			"ignore_pricing_rule": 1,
			"update_stock": 0,
			"disable_rounded_total": 1,
			"is_return": spec.is_return,
			"remarks": memo or None,
			"quickbooks_id": str(record["Id"]),
			"quickbooks_entity": spec.entity,
			"quickbooks_doc_number": record.get("DocNumber"),
			"quickbooks_sync_status": "Synced",
			"quickbooks_last_sync": now_datetime(),
			"quickbooks_sync_token": str(record.get("SyncToken")),
		})
		party = self.ensure_party(spec, record[spec.party_ref])
		home_currency = frappe.get_cached_value("Company", self.company, "default_currency")
		party_account = None
		if currency != home_currency:
			from quickbooks_connector.core import currency as qb_currency

			party_account = qb_currency.party_account(spec.party_type, party, self.company, currency)
			doc.plc_conversion_rate = doc.conversion_rate  # price list is in the document currency
		if spec.selling:
			doc.customer = party
			doc.selling_price_list = pull_docs.price_list(currency, selling=True)
			if party_account:
				doc.debit_to = party_account
		else:
			doc.supplier = party
			doc.buying_price_list = pull_docs.price_list(currency, selling=False)
			if party_account:
				doc.credit_to = party_account
			doc.bill_no = record.get("DocNumber") or f"QB-{record['Id']}"
			doc.bill_date = posting_date
		if amended_from:
			doc.amended_from = amended_from

		income_account = self.settings.get("default_income_account") or frappe.get_cached_value(
			"Company", self.company, "default_income_account"
		)
		charges = []
		for line in record.get("Line", []):
			kind = line.get("DetailType")
			charge = self.charge_row(line, sign) if spec.selling else None
			if charge:
				charges.append(charge)
				continue
			if kind in ("SalesItemLineDetail", "ItemBasedExpenseLineDetail"):
				detail = line[kind]
				qty = flt(detail.get("Qty")) or 1
				rate = flt(detail.get("UnitPrice")) if detail.get("UnitPrice") is not None else flt(line.get("Amount")) / qty
				item_code = self.ensure_item(detail["ItemRef"])
				if qty != int(qty):
					pull_docs.allow_fractions(item_code)
				row = {
					"item_code": item_code,
					"description": line.get("Description") or detail["ItemRef"].get("name"),
					"qty": sign * qty,
					"rate": rate,
				}
				if spec.selling:
					row["income_account"] = income_account
				else:
					# non-stock: the item's default expense account; stock items
					# go to Stock Received But Not Billed (ERPNext's rule)
					expense = frappe.db.get_value("Item Default", {"parent": row["item_code"], "company": self.company},
						"expense_account")
					if expense and not frappe.db.get_value("Item", row["item_code"], "is_stock_item"):
						row["expense_account"] = expense
				doc.append("items", row)
			elif kind == "AccountBasedExpenseLineDetail":
				account_ref = line[kind]["AccountRef"]
				doc.append("items", {
					"item_code": pull_docs.generic_expense_item(),
					"item_name": account_ref.get("name") or pull_specs.GENERIC_EXPENSE_ITEM,
					"description": line.get("Description") or account_ref.get("name"),
					"qty": sign * 1,
					"rate": flt(line.get("Amount")),
					"expense_account": self.ensure_expense_account(account_ref),
				})
			elif kind == "DiscountLineDetail":
				doc.apply_discount_on = "Net Total"
				doc.discount_amount = flt(doc.discount_amount) + sign * flt(line.get("Amount"))
		if not doc.items:
			frappe.throw(_("QuickBooks {0} {1} has no lines ERPNext can use").format(spec.label, record.get("Id")))

		original = frappe.get_doc(spec.doctype, amended_from) if amended_from and spec.selling else None
		template, tax_rows = (self.template_tax_rows(record, sign, original) if spec.selling else (None, None))
		if tax_rows is None:
			tax_rows = self.rate_tax_rows(spec, record, sign)
		if template:
			doc.taxes_and_charges = template
		for row in tax_rows + charges:
			doc.append("taxes", row)
		if original:
			pull_taxes.keep_erpnext_taxes(doc, original, record)
		qb_classes.apply_to_pulled(doc, record, self)
		if spec.entity in qb_sales_receipts.POS_ENTITIES:
			qb_sales_receipts.add_payment(self, doc, record, currency, sign)
		return doc

	def rate_tax_rows(self, spec, record, sign):
		"""
		One Actual taxes-table row per QuickBooks tax line, on the account of
		its tax rate (made when missing).

		Parameters:
			spec (Spec, required): The pull spec.
			record (dict, required): The QuickBooks record.
			sign (int, required): -1 for a return, else 1.

		Returns:
			list: The rows.
		"""
		rows = []
		for tax_line in (record.get("TxnTaxDetail") or {}).get("TaxLine", []):
			amount = flt(tax_line.get("Amount"))
			if not amount:
				continue
			detail = tax_line.get("TaxLineDetail") or {}
			rate_name, percent = self.tax_rate(detail)
			row = {
				"charge_type": "Actual",
				"account_head": self.ensure_tax_account(rate_name, percent, record,
					rate_id=(detail.get("TaxRateRef") or {}).get("value")),
				"description": f"{rate_name} ({flt(percent)}%)",
				"tax_amount": sign * amount,
			}
			if not spec.selling:
				row.update({"category": "Total", "add_deduct_tax": "Add"})
			rows.append(row)
		return rows

	def template_tax_rows(self, record, sign, original=None):
		"""
		The Sales Taxes and Charges Template of a QuickBooks sales record and
		its tax rows (#79), or (None, None) to keep one row per tax line:

		1. the record's TaxCode has a template "QBO - <TaxCode>" and every
		   tax line's rate is on one of its rows: the QuickBooks amounts on
		   the template's accounts, in the template's order;
		2. an amendment of an invoice that had a template, when QuickBooks
		   shows the setting's US Sales Tax Code (pushed before #79) or a code
		   without a template: that template, with the lines on its rows as
		   in 1, else the QuickBooks tax total split over its rows by rate.
		The amounts always add up to the QuickBooks tax.

		Parameters:
			record (dict, required): The QuickBooks record.
			sign (int, required): -1 for a return, else 1.
			original (Document, optional): The invoice being amended.

		Returns:
			tuple: (template name, rows) or (None, None).
		"""
		lines = [line for line in (record.get("TxnTaxDetail") or {}).get("TaxLine", []) if flt(line.get("Amount"))]
		if not lines:
			return None, None
		code = ((record.get("TxnTaxDetail") or {}).get("TxnTaxCodeRef") or {}).get("value")
		template = self.template_of_code(code)
		kept = original.get("taxes_and_charges") if original else None
		if kept and template != kept and str(code) == str(self.settings.get("us_sales_tax_code") or ""):
			template = None  # the setting's code, which the push put on every invoice before #79
		for name in (template, kept):
			rows = pull_taxes.template_rows_for_lines(name, lines, sign, self.company) if name else None
			if rows is not None:
				return name, rows
		if kept:
			rows = pull_taxes.split_over_template(original, sum(flt(line.get("Amount")) for line in lines), sign)
			if rows:
				return kept, rows
		return None, None

	def template_of_code(self, code_id):
		"""
		The enabled Sales Taxes and Charges Template "QBO - <TaxCode name>" of
		the company for a QuickBooks TaxCode, or None.

		Parameters:
			code_id (str, optional): QuickBooks TaxCode Id.

		Returns:
			str | None: The template name.
		"""
		if not code_id or code_id in ("TAX", "NON", "CustomSalesTax"):
			return None
		codes = self.__dict__.setdefault("_tax_codes", {})
		if code_id not in codes:
			codes[code_id] = self.api.make_request(f"taxcode/{code_id}", params={"minorversion": MINOR_VERSION},
				missing_ok=True).get("TaxCode") or {}
		if not codes[code_id]:
			return None
		return frappe.db.get_value("Sales Taxes and Charges Template", {"company": self.company, "disabled": 0,
			"title": qb_tax_masters.template_title(codes[code_id])})

	def charge_row(self, line, sign):
		"""
		The taxes-table row for a line on an "ERPNext charge - <account>"
		item (qb_totals.charge_item: a charge or the rounding the push sent),
		or None for any other line. The account is the ERPNext account of that
		name, else the account of the item's QuickBooks income account.

		Parameters:
			line (dict, required): A QuickBooks sales line.
			sign (int, required): -1 for a return, else 1.

		Returns:
			dict | None: The row (charge type Actual).
		"""
		label = pull_edits.charge_label(line)
		if not label:
			return None
		account = frappe.db.get_value("Account", {"company": self.company, "account_name": label, "is_group": 0})
		ref = (line.get("SalesItemLineDetail") or {}).get("ItemAccountRef")
		if not account and ref:
			account = self.ensure_expense_account(ref)
		if not account:
			return None
		return {"charge_type": "Actual", "account_head": account, "description": line.get("Description") or label,
			"tax_amount": sign * flt(line.get("Amount"))}

	# kept for callers/tests of the invoice-only version
	def build_sales_invoice(self, record, amended_from=None):
		return self.build(pull_specs.SPECS["Invoice"], record, amended_from)
