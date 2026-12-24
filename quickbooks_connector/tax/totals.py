# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Make the QuickBooks total of a pushed invoice or bill equal the ERPNext total.

The item lines alone miss what ERPNext adds or takes off below them. US region
only: UK payloads stay exactly as they were (tests/tax/test_uk_payload_snapshot).

| ERPNext                         | QuickBooks Invoice / SalesReceipt / CreditMemo | QuickBooks Bill / VendorCredit        |
|---------------------------------|------------------------------------------------|---------------------------------------|
| Additional Discount             | DiscountLineDetail, tax after the discount     | lines at net_amount (bills take no    |
|                                 | (ApplyTaxAfterDiscount)                         | discount line: sandbox error 2020)    |
| Taxes table rows not on a Tax   | a line on the Service item "ERPNext charge -   | an account line on that account       |
| account (freight, handling)     | <account>", not taxable                        | (Deduct: negative; Valuation: none)   |
| Rounding Adjustment             | a line on "ERPNext charge - <Round Off>"       | an account line on the Round Off      |
|                                 | (may be negative)                              | account (may be negative)             |
| Write Off Amount (Purchase      | -                                              | a negative account line on the write- |
| Invoice)                        |                                                | off account: balance = outstanding    |

Example: 2 x 50 = 100, discount 10, 6% tax on 90. ERPNext grand total 95.40;
QuickBooks gets 100 - 10 + 5.40 = 95.40 (sandbox, 18 Dec).

Total check, every region: after a successful push (qb_issues.track_push),
the QuickBooks TotalAmt of each record pushed (qb_entity_map.record ->
note_pushed) is compared with the ERPNext total, in cents. A JournalEntry
always comes back with TotalAmt 0, so its total is the sum of its debit
lines (in the journal currency). A difference:
sync status "Synced with Warning" and a Total Mismatch Sync Issue with both
totals, not retried (a person reviews it).

| ERPNext document | QuickBooks record (role Main)        | ERPNext total compared                    |
|------------------|--------------------------------------|-------------------------------------------|
| Sales Invoice    | Invoice, SalesReceipt, CreditMemo     | rounded total, else grand total           |
| Purchase Invoice | Bill, VendorCredit                    | rounded / grand total less the write-off  |
| Payment Entry    | Payment, BillPayment, JournalEntry    | the amount in the party currency          |
|                  | (supplier advance)                    |                                           |
| Journal Entry    | JournalEntry in the company currency  | total debit                               |
| Purchase Order   | PurchaseOrder                         | rounded total, else grand total           |
"""

import frappe
from frappe import _
from frappe.utils import flt

from quickbooks_connector.masters import classes as qb_classes
from quickbooks_connector.tax import payloads as qb_tax
from quickbooks_connector.core.constants import MINOR_VERSION

CHARGE_ITEM_PREFIX = "ERPNext charge - "
ITEM_NAME_LENGTH = 100  # QuickBooks Item.Name


def applies(settings):
	"""
	Whether the lines below the items are sent: US region only.

	Parameters:
		settings (Document, required): Quickbooks Setting.

	Returns:
		bool: True for the US region.
	"""
	return qb_tax.is_us(settings)


def sign(doc):
	"""
	-1 for a return, whose ERPNext amounts are negative while the QuickBooks
	CreditMemo / VendorCredit lines are positive; else 1.

	Parameters:
		doc (Document, required): The Sales or Purchase Invoice.

	Returns:
		int: 1 or -1.
	"""
	return -1 if getattr(doc, "is_return", 0) else 1


def sales_discount(doc):
	"""
	The Additional Discount before tax, as a positive amount.

	ERPNext keeps it as total - net_total: with "Apply Additional Discount On"
	Grand Total, part of the discount lowers the tax instead, and the tax
	sent (tax_amount_after_discount_amount) already has that part.

	Parameters:
		doc (Document, required): The Sales Invoice.

	Returns:
		float: The discount, 0 when there is none.
	"""
	if not flt(getattr(doc, "discount_amount", 0)):
		return 0.0
	return abs(flt(flt(getattr(doc, "total", 0)) - flt(getattr(doc, "net_total", 0)), 2))


def apply_sales_discount(payload, doc, settings, api):
	"""
	Add the Additional Discount to an Invoice / SalesReceipt / CreditMemo
	payload as a discount line; tax is worked out after the discount.

	Parameters:
		payload (dict, required): The payload; changed in place.
		doc (Document, required): The Sales Invoice.
		settings (Document, required): Quickbooks Setting.
		api (QuickBooksAPI, optional): QuickBooks client, for the discount account.

	Returns:
		dict: The payload.
	"""
	amount = sales_discount(doc) if applies(settings) else 0
	if not amount:
		return payload
	detail = {"PercentBased": False}
	account = getattr(doc, "additional_discount_account", None)
	if account and api:
		from quickbooks_connector.masters import accounts as qb_accounts

		detail["DiscountAccountRef"] = {"value": str(qb_accounts.qbo_account_for(api, settings, account, create=True)["Id"])}
	payload["Line"].append({"DetailType": "DiscountLineDetail", "Amount": amount, "DiscountLineDetail": detail})
	payload["ApplyTaxAfterDiscount"] = True
	return payload


def purchase_amount(row, doc, settings):
	"""
	The amount of a Bill / VendorCredit line: after the Additional Discount
	(net_amount) when the invoice has one, else the row amount.

	Parameters:
		row (Document, required): The Purchase Invoice Item.
		doc (Document, required): The Purchase Invoice.
		settings (Document, required): Quickbooks Setting.

	Returns:
		float: The amount, with the row's sign.
	"""
	if applies(settings) and flt(getattr(doc, "discount_amount", 0)) and getattr(row, "net_amount", None) is not None:
		return flt(row.net_amount, 2)
	return float(row.amount or 0)


def charge_rows(doc):
	"""
	Taxes-table rows that are charges, not sales tax: an amount on an
	account that is not a Tax account. Purchase rows for valuation only
	(category Valuation) are left out: they don't add to the bill.

	Parameters:
		doc (Document, required): The Sales or Purchase Invoice.

	Returns:
		list: The rows.
	"""
	rows = []
	for row in getattr(doc, "taxes", None) or []:
		if not row.account_head or not flt(row.tax_amount) or getattr(row, "category", None) == "Valuation":
			continue
		if frappe.db.get_value("Account", row.account_head, "account_type") != "Tax":
			rows.append(row)
	return rows


def charge_amount(row, doc):
	"""
	What a charge row adds to the QuickBooks document: after the discount,
	negative for a Deduct row, positive on a return's CreditMemo / VendorCredit.

	Parameters:
		row (Document, required): The taxes-table row.
		doc (Document, required): The Sales or Purchase Invoice.

	Returns:
		float: The amount.
	"""
	after = getattr(row, "tax_amount_after_discount_amount", None)
	amount = flt(row.tax_amount if after is None else after)
	if getattr(row, "add_deduct_tax", None) == "Deduct":
		amount = -amount
	return flt(amount * sign(doc), 2)


def charge_item(api, settings, account):
	"""
	QuickBooks Service item for the charges booked to an ERPNext account:
	"ERPNext charge - <account name>". Its income account is always the
	QuickBooks account mapped from that ERPNext account (Account Links, the
	Entity Map, the same name, else created), so the QuickBooks P&L books the
	charge where ERPNext does: an item found with another income account
	(changed in QuickBooks, or a new mapping) is corrected. Found by name,
	made active again, or created.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		settings (Document, required): Quickbooks Setting.
		account (str, required): The ERPNext account.

	Returns:
		str: The QuickBooks Item Id.
	"""
	from quickbooks_connector.masters import accounts as qb_accounts

	cache = api.__dict__.setdefault("_charge_items", {})
	if account in cache:
		return cache[account]
	label = frappe.get_cached_value("Account", account, "account_name") or account
	name = (CHARGE_ITEM_PREFIX + label).replace(":", "-")[:ITEM_NAME_LENGTH]
	income = {"value": str(qb_accounts.qbo_account_for(api, settings, account, create=True)["Id"])}
	params = {"minorversion": MINOR_VERSION}
	query = f"SELECT * FROM Item WHERE Name = '{qb_accounts._quote(name)}'"
	found = api.make_request("query", params={**params, "query": query}).get("QueryResponse", {}).get("Item")
	if not found:  # an inactive item keeps its name: make it active again
		found = api.make_request("query", params={**params, "query": query + " AND Active = false"}).get(
			"QueryResponse", {}).get("Item")
		if found:
			found[0]["Active"] = False
	if found:
		item = found[0]
		if item.get("Active") is False or (item.get("IncomeAccountRef") or {}).get("value") != income["value"]:
			item = api.make_request("item", method="POST", data={"Id": item["Id"], "SyncToken": item["SyncToken"],
				"sparse": True, "Active": True, "IncomeAccountRef": income}, params=params)["Item"]
	else:
		item = api.make_request("item", method="POST", data={"Name": name, "Type": "Service",
			"Description": _("Charges booked in ERPNext to {0}").format(account), "IncomeAccountRef": income},
			params=params)["Item"]
	cache[account] = str(item["Id"])
	return cache[account]


def apply_sales_charges(payload, doc, settings, api, classes):
	"""
	Add one line per charge row to an Invoice / SalesReceipt / CreditMemo
	payload, on its charge item; not taxable (the tax stays ERPNext's).

	Parameters:
		payload (dict, required): The payload; changed in place.
		doc (Document, required): The Sales Invoice.
		settings (Document, required): Quickbooks Setting.
		api (QuickBooksAPI, required): QuickBooks client.
		classes (frappe._dict, required): qb_classes.state().

	Returns:
		dict: The payload.
	"""
	if not applies(settings):
		return payload
	for row in charge_rows(doc):
		amount = charge_amount(row, doc)
		line = {"DetailType": "SalesItemLineDetail", "Amount": amount, "Description": row.description or row.account_head,
			"SalesItemLineDetail": {"ItemRef": {"value": charge_item(api, settings, row.account_head)}, "Qty": 1,
				"UnitPrice": amount, "TaxCodeRef": {"value": qb_tax.US_NON_TAXABLE}}}
		_add_line(payload, line, row, api, classes)
	return payload


def apply_purchase_charges(payload, doc, settings, api, classes):
	"""
	Add one account line per charge row to a Bill / VendorCredit payload,
	on the QuickBooks account of the row's account.

	Parameters:
		payload (dict, required): The payload; changed in place.
		doc (Document, required): The Purchase Invoice.
		settings (Document, required): Quickbooks Setting.
		api (QuickBooksAPI, required): QuickBooks client.
		classes (frappe._dict, required): qb_classes.state().

	Returns:
		dict: The payload.
	"""
	if not applies(settings):
		return payload
	for row in charge_rows(doc):
		_add_line(payload, account_line(api, settings, row.account_head, charge_amount(row, doc),
			row.description or row.account_head), row, api, classes)
	return payload


def rounding(doc):
	"""
	The Rounding Adjustment as the QuickBooks document needs it, and the
	company's Round Off account it is booked to.

	Example: 105.74 rounded to 106.00: (Round Off account, 0.26).

	Parameters:
		doc (Document, required): The Sales or Purchase Invoice.

	Returns:
		tuple: (account, amount); amount 0 when there is no rounding.
	"""
	amount = flt(flt(getattr(doc, "rounding_adjustment", 0)) * sign(doc), 2)
	if not amount:
		return None, 0.0
	account = frappe.get_cached_value("Company", doc.company, "round_off_account")
	if not account:
		frappe.throw(_("Set the Round Off Account of company {0}: the rounding adjustment of {1} is booked there "
			"(missing mapping)").format(doc.company, doc.name))
	return account, amount


def apply_sales_rounding(payload, doc, settings, api, classes):
	"""
	Add the Rounding Adjustment to an Invoice / SalesReceipt / CreditMemo
	payload: a non-taxable line on the Round Off account's charge item.

	Parameters:
		payload (dict, required): The payload; changed in place.
		doc (Document, required): The Sales Invoice.
		settings (Document, required): Quickbooks Setting.
		api (QuickBooksAPI, required): QuickBooks client.
		classes (frappe._dict, required): qb_classes.state().

	Returns:
		dict: The payload.
	"""
	account, amount = rounding(doc) if applies(settings) else (None, 0)
	if amount:
		payload["Line"].append({"DetailType": "SalesItemLineDetail", "Amount": amount,
			"Description": _("Rounding adjustment"), "SalesItemLineDetail": {
				"ItemRef": {"value": charge_item(api, settings, account)}, "Qty": 1, "UnitPrice": amount,
				"TaxCodeRef": {"value": qb_tax.US_NON_TAXABLE}}})
	return payload


def apply_purchase_rounding(payload, doc, settings, api, classes):
	"""
	Add the Rounding Adjustment to a Bill / VendorCredit payload: an account
	line on the Round Off account.

	Parameters:
		payload (dict, required): The payload; changed in place.
		doc (Document, required): The Purchase Invoice.
		settings (Document, required): Quickbooks Setting.
		api (QuickBooksAPI, required): QuickBooks client.
		classes (frappe._dict, required): qb_classes.state().

	Returns:
		dict: The payload.
	"""
	account, amount = rounding(doc) if applies(settings) else (None, 0)
	if amount:
		payload["Line"].append(account_line(api, settings, account, amount, _("Rounding adjustment")))
	return payload


def apply_purchase_write_off(payload, doc, settings, api, classes):
	"""
	Add a Purchase Invoice's Write Off Amount to a Bill / VendorCredit
	payload: a negative account line on the write-off account, so the
	QuickBooks balance equals the ERPNext outstanding.

	Example: grand total 100, write-off 6: lines 100 and -6, Bill 94
	(sandbox P6).

	Parameters:
		payload (dict, required): The payload; changed in place.
		doc (Document, required): The Purchase Invoice.
		settings (Document, required): Quickbooks Setting.
		api (QuickBooksAPI, required): QuickBooks client.
		classes (frappe._dict, required): qb_classes.state().

	Returns:
		dict: The payload.
	"""
	amount = flt(-flt(getattr(doc, "write_off_amount", 0)) * sign(doc), 2) if applies(settings) else 0
	if not amount:
		return payload
	account = getattr(doc, "write_off_account", None) or frappe.get_cached_value("Company", doc.company,
		"write_off_account")
	if not account:
		frappe.throw(_("Set the Write Off Account of {0}: its write-off is booked there (missing mapping)").format(doc.name))
	payload["Line"].append(account_line(api, settings, account, amount, _("Write-off")))
	return payload


def account_line(api, settings, account, amount, description):
	"""
	A Bill / VendorCredit line on the QuickBooks account of an ERPNext account.

	Parameters:
		api (QuickBooksAPI, required): QuickBooks client.
		settings (Document, required): Quickbooks Setting.
		account (str, required): The ERPNext account.
		amount (float, required): The amount (may be negative).
		description (str, required): The line description.

	Returns:
		dict: The line.
	"""
	from quickbooks_connector.masters import accounts as qb_accounts

	qbo = qb_accounts.qbo_account_for(api, settings, account, create=True)
	return {"DetailType": "AccountBasedExpenseLineDetail", "Amount": amount, "Description": description,
		"AccountBasedExpenseLineDetail": {"AccountRef": {"value": str(qbo["Id"])}}}


def _add_line(payload, line, row, api, classes):
	"""
	Append a line, with the row's class when classes are synced.

	Parameters:
		payload (dict, required): The payload; changed in place.
		line (dict, required): The QuickBooks line.
		row (Document, required): The ERPNext row (cost_center).
		api (QuickBooksAPI, required): QuickBooks client.
		classes (frappe._dict, required): qb_classes.state().

	Returns:
		None
	"""
	if classes and (classes.get("classes") or classes.get("locations")) and hasattr(row, "get"):
		line = qb_classes.add_line_class(line, row, api, classes)
	payload["Line"].append(line)


CHECKED = {
	"Sales Invoice": ("Invoice", "SalesReceipt", "CreditMemo"),
	"Purchase Invoice": ("Bill", "VendorCredit", "Purchase"),
	"Payment Entry": ("Payment", "BillPayment", "JournalEntry"),
	"Journal Entry": ("JournalEntry",),
	"Purchase Order": ("PurchaseOrder",),
}
WARNING = "Synced with Warning"


def note_pushed(doctype, name, entity, role, qbo):
	"""
	Keep the last version of a pushed QuickBooks record for check_pushed().
	Called by qb_entity_map.record for every record a push links.

	Parameters:
		doctype (str, required): The ERPNext DocType.
		name (str, required): The ERPNext document.
		entity (str, required): The QuickBooks entity.
		role (str, optional): The Entity Map role; links and deductions are not checked.
		qbo (dict, required): The QuickBooks record as saved.

	Returns:
		None
	"""
	if role not in (None, "Main") or entity not in CHECKED.get(doctype, ()) or not isinstance(qbo, dict) \
			or qbo.get("TotalAmt") is None:
		return
	pushed = getattr(frappe.local, "qb_pushed_totals", None)
	if pushed is None:
		pushed = frappe.local.qb_pushed_totals = {}
	pushed[(doctype, name, entity)] = qbo


def forget_pushed():
	"""
	Drop the records kept for the total check (the push failed).

	Returns:
		None
	"""
	frappe.local.qb_pushed_totals = {}


def check_pushed():
	"""
	Compare every record kept since the push started with its ERPNext
	total; warn on a difference. Never raises: the push itself succeeded.

	Returns:
		list: (doctype, name, message) of the differences found.
	"""
	pushed = getattr(frappe.local, "qb_pushed_totals", None) or {}
	frappe.local.qb_pushed_totals = {}
	found = []
	for (doctype, name, entity), qbo in pushed.items():
		try:
			message = mismatch(frappe.get_doc(doctype, name), entity, qbo)
			if message:
				warn(doctype, name, entity, qbo, message)
				found.append((doctype, name, message))
		except Exception as e:
			frappe.log_error("QuickBooks total check", f"{doctype} {name} / {entity} {qbo.get('Id')}: {e}")
	return found


def expected_total(doc, entity, qbo):
	"""
	The ERPNext total the QuickBooks record must show, positive.

	Parameters:
		doc (Document, required): The ERPNext document.
		entity (str, required): The QuickBooks entity.
		qbo (dict, required): The QuickBooks record.

	Returns:
		float: The total, or None when this record is not checked.
	"""
	if doc.doctype in ("Sales Invoice", "Purchase Order"):
		return abs(flt(flt(doc.get("rounded_total")) or flt(doc.get("grand_total")), 2))
	if doc.doctype == "Purchase Invoice":
		total = flt(doc.get("rounded_total")) or flt(doc.get("grand_total"))
		return abs(flt(total - flt(doc.get("write_off_amount")), 2))
	if doc.doctype == "Payment Entry":
		from quickbooks_connector.payments import push as qb_payment_push

		kind = "receive" if doc.get("payment_type") == "Receive" else "pay"
		return abs(flt(qb_payment_push.party_currency_and_rate(doc, kind)[2], 2))
	if doc.doctype == "Journal Entry":
		home = frappe.get_cached_value("Company", doc.company, "default_currency")
		if ((qbo.get("CurrencyRef") or {}).get("value") or home) != home:
			return None  # sent in the foreign currency: its rows were converted (qb_journal_push)
		return abs(flt(doc.get("total_debit"), 2))
	return None


def mismatch(doc, entity, qbo):
	"""
	The warning text when the QuickBooks total differs from the ERPNext
	total by a cent or more, else None.

	Example: "Total check: QuickBooks Invoice 1079 total is 105.40, ERPNext
	total is 95.40 (difference 10.00) ..."

	Parameters:
		doc (Document, required): The ERPNext document.
		entity (str, required): The QuickBooks entity.
		qbo (dict, required): The QuickBooks record.

	Returns:
		str: The warning, or None.
	"""
	expected = expected_total(doc, entity, qbo)
	if expected is None:
		return None
	actual = actual_total(entity, qbo)
	difference = flt(actual - expected, 2)
	if not difference:
		return None
	return _("Total check: QuickBooks {0} {1} total is {2}, ERPNext total is {3} (difference {4}). The document is "
		"synced; review it in QuickBooks.").format(entity, qbo.get("Id"), f"{actual:.2f}", f"{expected:.2f}",
		f"{difference:.2f}")


def actual_total(entity, qbo):
	"""
	The total of the QuickBooks record, positive. QuickBooks returns
	TotalAmt 0 for every JournalEntry (sandbox, 18 Dec), so a journal's total
	is the sum of its debit lines, in the journal currency.

	Parameters:
		entity (str, required): The QuickBooks entity.
		qbo (dict, required): The QuickBooks record.

	Returns:
		float: The total.
	"""
	if entity != "JournalEntry":
		return abs(flt(qbo.get("TotalAmt"), 2))
	debit = sum(flt(line.get("Amount")) for line in qbo.get("Line") or []
		if (line.get("JournalEntryLineDetail") or {}).get("PostingType") == "Debit")
	return abs(flt(debit, 2))


def warn(doctype, name, entity, qbo, message):
	"""
	Mark the document Synced with Warning and open a Total Mismatch Sync
	Issue with both totals.

	Parameters:
		doctype (str, required): The ERPNext DocType.
		name (str, required): The ERPNext document.
		entity (str, required): The QuickBooks entity.
		qbo (dict, required): The QuickBooks record.
		message (str, required): The warning from mismatch().

	Returns:
		None
	"""
	from quickbooks_connector.core import issues as qb_issues

	error = frappe.db.get_value(doctype, name, "quickbooks_sync_error") or ""
	if error and "Total check:" not in error:  # keep the US sales tax warning
		message_on_doc = f"{error}\n{message}"
	else:
		message_on_doc = message
	frappe.db.set_value(doctype, name, {"quickbooks_sync_status": WARNING, "quickbooks_sync_error": message_on_doc},
		update_modified=False)
	qb_issues.record_failure("Push", message, entity=entity, qbo_id=qbo.get("Id"), doc_number=qbo.get("DocNumber"),
		reference_doctype=doctype, reference_name=name, operation="total check", status="Partial",
		error_type="Total Mismatch")
