# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Payment Entries with an employee → QuickBooks (#104).

| ERPNext Payment Entry          | QuickBooks                                            |
|--------------------------------|-------------------------------------------------------|
| Pay, Employee                  | Check (Purchase, PaymentType Check or CreditCard)     |
|                                | from the paid-from account, payee the employee,       |
|                                | one line on the employee's account (paid to)          |
| Receive, Employee              | Deposit to the paid-to account, one line on the       |
|                                | employee's account (paid from) with the employee      |

QuickBooks Payment and BillPayment are for customers and vendors only, so
an employee payment is a Check or a Deposit. QuickBooks employees have no
currency: both accounts must be in the company currency. Allocations to
other documents (e.g. a Journal Entry) are not sent; the amounts meet on
the employee's account. Taxes and deductions are not supported. Cancel
deletes the Check / Deposit (payments.push.remove_from_quickbooks).
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate

from quickbooks_connector.core import refs as qb_refs

DOCTYPE = "Payment Entry"
PAY_TYPES = {"Bank": "Check", "Credit Card": "CreditCard"}


def applies(pe):
	"""
	Whether the Payment Entry pays or receives money from an employee.

	Parameters:
		pe (Document, required): The Payment Entry.

	Returns:
		bool
	"""
	return pe.party_type == "Employee" and pe.payment_type in ("Pay", "Receive")


def push(pe, api, settings):
	"""
	Send a submitted employee Payment Entry to QuickBooks, once.

	Parameters:
		pe (Document, required): The Payment Entry.
		api (QuickBooksAPI, required): The QuickBooks client.
		settings (Document, required): Quickbooks Setting.

	Returns:
		dict: status, entity, qb_id, message.
	"""
	from quickbooks_connector.pull import deleted as qb_deleted
	from quickbooks_connector.payments import push as payment
	from quickbooks_connector.masters import employee_push

	row = payment.main_row(pe.name)
	if row and row.status not in qb_deleted.REMOVED:
		return {"status": "skipped", "entity": row.qbo_entity, "qb_id": row.qbo_id,
			"message": _("Already in QuickBooks as {0} {1}").format(row.qbo_entity, row.qbo_id)}
	__check(pe)
	entity = "Purchase" if pe.payment_type == "Pay" else "Deposit"
	data = payload(pe, api, settings, employee_push.ensure(pe.party, api))
	saved = payment._post(api, entity, data, pe)
	payment._saved(pe, entity, saved, "Main")
	label = _("Check") if entity == "Purchase" else _("Deposit")
	message = _("QuickBooks {0} {1} created").format(label, saved["Id"])
	pe.add_comment("Comment", message)
	payment._log(f"ERPNext employee Payment Entry -> QuickBooks {entity} created", pe, entity, saved, {"employee": pe.party})
	return {"status": "synced", "entity": entity, "qb_id": saved["Id"], "message": message}


def __check(pe):
	"""
	Refuse what QuickBooks can't hold for an employee payment.

	Parameters:
		pe (Document, required): The Payment Entry.

	Returns:
		None. Raises NotSupported.
	"""
	from quickbooks_connector.payments.push import deductions, not_supported

	if pe.get("taxes") or deductions(pe):
		not_supported(_("taxes or deductions on an employee payment"))
	home = frappe.get_cached_value("Company", pe.company, "default_currency")
	for currency in (pe.get("paid_from_account_currency"), pe.get("paid_to_account_currency")):
		if currency and currency != home:
			not_supported(_("an employee payment in {0}: QuickBooks employees have no currency, so both accounts must be "
				"in {1}").format(currency, home))


def payload(pe, api, settings, employee_id):
	"""
	The QuickBooks Check (Pay) or Deposit (Receive).

	Parameters:
		pe (Document, required): The Payment Entry.
		api (QuickBooksAPI, required): The QuickBooks client.
		settings (Document, required): Quickbooks Setting.
		employee_id (str, required): The QuickBooks employee id.

	Returns:
		dict
	"""
	from quickbooks_connector.masters import accounts as qb_accounts
	from quickbooks_connector.payments import push as payment
	from quickbooks_connector.masters.employee_party import check_account

	pay = pe.payment_type == "Pay"
	money_account, party_account = (pe.paid_from, pe.paid_to) if pay else (pe.paid_to, pe.paid_from)
	money = qb_accounts.qbo_account_for(api, settings, money_account)
	party = qb_accounts.qbo_account_for(api, settings, party_account)
	check_account(party, party_account, pe.party)
	amount = flt(pe.paid_amount if pay else pe.received_amount, 2)
	common = {"TxnDate": str(getdate(pe.posting_date)), "PrivateNote": qb_refs.private_note(pe.name, pe.get("remarks"))}
	if not pay:
		return {**common, "DepositToAccountRef": {"value": str(money["Id"])}, "Line": [{"DetailType": "DepositLineDetail",
			"Amount": amount, "DepositLineDetail": {"AccountRef": {"value": str(party["Id"])},
			"Entity": {"value": str(employee_id), "type": "Employee"}}}]}
	pay_type = PAY_TYPES.get(money.get("AccountType"))
	if not pay_type:
		frappe.throw(_("QuickBooks pays an employee only from a Bank or Credit Card account; {0} is linked to {1} ({2}). "
			"Link it in Quickbooks Setting → Account Links.").format(money_account, money.get("Name"), money.get("AccountType")))
	return {**common, "PaymentType": pay_type, "AccountRef": {"value": str(money["Id"])},
		"EntityRef": {"value": str(employee_id), "type": "Employee"}, "DocNumber": payment.reference_number(pe, "Purchase"),
		"Line": [{"DetailType": "AccountBasedExpenseLineDetail", "Amount": amount,
			"AccountBasedExpenseLineDetail": {"AccountRef": {"value": str(party["Id"])}}}]}
