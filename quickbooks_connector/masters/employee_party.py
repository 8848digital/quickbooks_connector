# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Employee as a party on transactions (#104).

| Where                         | ERPNext                       | QuickBooks                         |
|-------------------------------|-------------------------------|------------------------------------|
| Journal Entry row (push/pull) | party type Employee           | line Entity, Type Employee         |
| Deposit line (pull)           | party on receivable / payable | DepositLineDetail Entity Employee  |
|                               | rows only (as for customers)  |                                    |
| Expense / check (pull)        | Journal Entry "Pay To / Recd  | Purchase EntityRef type Employee   |
|                               | From"; party on receivable /  |                                    |
|                               | payable rows                  |                                    |

QuickBooks needs a customer on Accounts Receivable lines and a vendor on
Accounts Payable lines, so an employee row on an account linked to
QuickBooks A/R or A/P is refused with the fix. Payment Entries are in
employee_payment.
"""

import frappe
from frappe import _

PARTY_TYPE = "Employee"
QBO_PARTY_ACCOUNT_TYPES = ("Accounts Receivable", "Accounts Payable")


def is_employee(value):
	"""
	Whether a QuickBooks entity type ("Employee", "EMPLOYEE") or an ERPNext
	party type is an employee.

	Parameters:
		value (str, optional): The type.

	Returns:
		bool
	"""
	return (value or "").title() == PARTY_TYPE


def check_account(qbo_account, erp_account, employee):
	"""
	Refuse an employee on a QuickBooks A/R or A/P account.

	Parameters:
		qbo_account (dict, required): The QuickBooks account (Name, AccountType).
		erp_account (str, required): The ERPNext account.
		employee (str, required): The Employee.

	Returns:
		None. Raises NotSupported.
	"""
	from quickbooks_connector.payments.push import not_supported

	if qbo_account.get("AccountType") in QBO_PARTY_ACCOUNT_TYPES:
		not_supported(_("employee {0} on account {1}, which is linked to QuickBooks {2} ({3}). QuickBooks allows only a "
			"customer on Accounts Receivable and a vendor on Accounts Payable. Link {1} to another QuickBooks account "
			"type (e.g. Other Current Liabilities or Other Current Assets) in Quickbooks Setting → Account Links").format(
			employee, erp_account, qbo_account.get("Name"), qbo_account.get("AccountType")))


# ------------------------------------------------------------------ journal push


def journal_entity(row, api, settings):
	"""
	The QuickBooks line Entity for a Journal Entry row with an employee,
	creating the QuickBooks employee when needed.

	Parameters:
		row (Document, required): The Journal Entry Account row.
		api (QuickBooksAPI, required): The QuickBooks client.
		settings (Document, required): Quickbooks Setting.

	Returns:
		dict: {"Type": "Employee", "EntityRef": {"value": id}}.
	"""
	from quickbooks_connector.masters import accounts as qb_accounts
	from quickbooks_connector.masters import employee_push

	check_account(qb_accounts.qbo_account_for(api, settings, row.account, create=True), row.account, row.party)
	return {"Type": PARTY_TYPE, "EntityRef": {"value": str(employee_push.ensure(row.party, api))}}


def party_id(row):
	"""
	The QuickBooks id of a row's employee ("" when not linked), for the
	journal pull's line comparison.

	Parameters:
		row (Document, required): The Journal Entry Account row.

	Returns:
		str
	"""
	from quickbooks_connector.masters.employee import linked_id

	return str(linked_id(row.party) or "") if row.party else ""


# ------------------------------------------------------------------ pull


def party(ctx, entity):
	"""
	(party type, party) of a QuickBooks Entity / EntityRef with an employee,
	the Employee created when needed; None when it is not an employee.

	Parameters:
		ctx (PullContext, required): The running pull.
		entity (dict, optional): {"Type"/"type": ..., "EntityRef": {...}} or an EntityRef with type.

	Returns:
		tuple | None
	"""
	from quickbooks_connector.masters import employee_pull

	if not entity or not is_employee(entity.get("Type") or entity.get("type")):
		return None
	ref = entity.get("EntityRef") or entity
	if not ref.get("value"):
		return None
	return PARTY_TYPE, employee_pull.ensure(ctx.api, ref)


def mark_payee(ctx, je, record):
	"""
	An expense paid to an employee: the employee is the Journal Entry's
	payee, and the party of its receivable / payable rows (ERPNext needs a
	party there).

	Parameters:
		ctx (PullContext, required): The running pull.
		je (Document, required): The Journal Entry being built.
		record (dict, required): The QuickBooks Purchase.

	Returns:
		None
	"""
	found = party(ctx, record.get("EntityRef"))
	if not found:
		return
	employee = found[1]
	je.pay_to_recd_from = frappe.db.get_value("Employee", employee, "employee_name") or employee
	for row in je.accounts:
		if not row.get("party") and frappe.get_cached_value("Account", row.account, "account_type") in ("Receivable", "Payable"):
			row.party_type, row.party = PARTY_TYPE, employee
