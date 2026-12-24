# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Paid ERPNext Purchase Invoice (Is Paid) → QuickBooks Purchase (expense).

A Purchase Invoice with is_paid = 1 is paid in the invoice itself, from its
Cash/Bank Account. In QuickBooks that is a Purchase (an expense, a cheque or
a card charge): the lines, tax and currency of a Bill, plus the account the
money came from (AccountRef). A Bill would show the supplier unpaid.

| ERPNext Purchase Invoice (is_paid)  | QuickBooks Purchase                          |
|-------------------------------------|----------------------------------------------|
| items, taxes, charges, write-off    | as for a Bill (api.create_qb_bill_from_…)    |
| supplier                            | EntityRef, type Vendor                       |
| Cash/Bank Account                   | AccountRef (Cash → Undeposited Funds,        |
|                                     | qb_accounts.qbo_account_for)                 |
| account type, Mode of Payment       | PaymentType: Credit Card → CreditCard; Bank  |
|                                     | → Check for a cheque, else Cash; other Cash  |
| Cancel                              | delete (api.QB_CANCEL_OPERATION)             |
| Amend                               | a new Purchase (the original was deleted),   |
|                                     | or an update when it still exists (amend())  |

Not supported yet (Sync Issue, nothing sent): a paid return (money back into
the account), an invoice not fully paid, no Cash/Bank Account, a paying
account in a third currency.

The pull reads a Purchase through qb_expenses; the stored SyncToken, the
Entity Map row and the push registry stop it from coming back.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

from quickbooks_connector.core.constants import MINOR_VERSION

ENTITY = "Purchase"
PAYMENT_TYPES = {"Credit Card": "CreditCard", "Bank": "Check"}
CHEQUE_WORDS = ("cheque", "check")


class NotSupported(frappe.ValidationError):
	"""A paid Purchase Invoice the Purchase push can't send yet."""


def is_purchase(pi):
	"""
	Whether the Purchase Invoice goes to QuickBooks as a Purchase.

	Parameters:
		pi (Document, required): The Purchase Invoice.

	Returns:
		bool: True for a paid invoice that is not a return.
	"""
	return bool(cint(getattr(pi, "is_paid", 0)) and not cint(getattr(pi, "is_return", 0)))


def entity_of(pi):
	"""
	The QuickBooks entity a (not return) Purchase Invoice is pushed as.

	Parameters:
		pi (Document, required): The Purchase Invoice.

	Returns:
		str: "Purchase" or "Bill".
	"""
	return ENTITY if is_purchase(pi) else "Bill"


def check(pi):
	"""
	Raise NotSupported with the reason when the paid invoice can't be sent
	as one QuickBooks Purchase.

	Parameters:
		pi (Document, required): The Purchase Invoice (is_paid).

	Returns:
		None
	"""
	if cint(getattr(pi, "is_return", 0)):
		_refuse(_("a paid return (money back into {0}); QuickBooks has no vendor refund for it. Make the return "
			"against an unpaid invoice, or record the refund in QuickBooks").format(
			getattr(pi, "cash_bank_account", None) or _("the account")))
	outstanding = flt(getattr(pi, "outstanding_amount", 0), 2)
	if abs(outstanding) > 0.01:
		_refuse(_("a paid Purchase Invoice that is not fully paid (outstanding {0}). Pay the rest, or untick "
			"Is Paid and record the payment as a Payment Entry").format(outstanding))
	account = getattr(pi, "cash_bank_account", None)
	if not account:
		_refuse(_("a paid Purchase Invoice without a Cash/Bank Account"))
	_check_currency(pi, account)


def apply_to_payload(payload, pi, api, settings):
	"""
	Turn a Bill payload into a Purchase payload: the supplier as EntityRef,
	no due date or terms, the paying account and payment type, and the
	"ERPNext <name>" note the pull recognises.

	Parameters:
		payload (dict, required): The Bill payload; changed in place.
		pi (Document, required): The Purchase Invoice (is_paid).
		api (QuickBooksAPI, required): The QuickBooks client.
		settings (Document, required): Quickbooks Setting.

	Returns:
		dict: The payload.
	"""
	from quickbooks_connector.core import refs as qb_refs
	from quickbooks_connector.masters import accounts as qb_accounts

	check(pi)
	vendor = payload.pop("VendorRef")
	for key in ("DueDate", "SalesTermRef"):
		payload.pop(key, None)
	account = qb_accounts.qbo_account_for(api, settings, pi.cash_bank_account)
	payload["EntityRef"] = {"value": str(vendor["value"]), "type": "Vendor"}
	payload["AccountRef"] = {"value": str(account["Id"])}
	payload["PaymentType"] = payment_type(account, getattr(pi, "mode_of_payment", None))
	payload["PrivateNote"] = qb_refs.private_note(pi.name, getattr(pi, "remarks", None))
	return payload


def payment_type(account, mode_of_payment=None):
	"""
	QuickBooks PaymentType for the paying account (sandbox: Check and Cash
	from a bank, CreditCard from a card, Cash from Undeposited Funds).

	Parameters:
		account (dict, required): The QuickBooks account (AccountType).
		mode_of_payment (str, optional): The invoice's Mode of Payment.

	Returns:
		str: "CreditCard", "Check" or "Cash".
	"""
	kind = PAYMENT_TYPES.get(account.get("AccountType"))
	if kind == "Check" and not any(w in (mode_of_payment or "").lower() for w in CHEQUE_WORDS):
		return "Cash"
	return kind or "Cash"


def amend(pi, original_id, original_entity, api, create):
	"""
	Push an amended paid Purchase Invoice, or an amendment whose original
	was a Purchase. Cancel deleted the original, so normally a new record
	is made; a Purchase that still exists is updated.

	Parameters:
		pi (Document, required): The amended Purchase Invoice.
		original_id (str, required): The QuickBooks id of the cancelled original.
		original_entity (str, required): Its QuickBooks entity.
		api (QuickBooksAPI, required): The QuickBooks client.
		create (callable, required): api.create_qb_bill_from_purchase_invoice.

	Returns:
		dict: success, message and the QuickBooks id, or success False and the error.
	"""
	from quickbooks_connector.pull import deleted as qb_deleted

	entity = entity_of(pi)
	found = api.make_request(f"{original_entity.lower()}/{original_id}", params={"minorversion": MINOR_VERSION},
		missing_ok=True).get(original_entity) or {}
	if found and qb_deleted.removed_in_quickbooks("Purchase Invoice", pi.amended_from):
		found = {}  # voided in QuickBooks: not reused, a new record is made
	if found and original_entity != entity:
		return {"success": False, "error": _("QuickBooks {0} {1} of {2} still exists, and this amendment is a {3}. "
			"Delete the {0} in QuickBooks, then click Push to QuickBooks.").format(
			original_entity, original_id, pi.amended_from, entity)}
	result = create(pi, update=found or None)
	qbo_id = result.get("qb_bill_id")
	if found:
		message = _("QB {0} {1} updated successfully").format(entity, qbo_id)
	else:
		message = _("QB {0} {1} was deleted on cancel; created QB {2} {3}").format(original_entity, original_id,
			entity, qbo_id)
	return {"success": True, "message": message, "qb_bill_id": qbo_id}


def _check_currency(pi, account):
	"""
	QuickBooks rule: the paying account is in the company currency or the
	invoice currency (one foreign currency per transaction).

	Parameters:
		pi (Document, required): The Purchase Invoice.
		account (str, required): The Cash/Bank Account.

	Returns:
		None
	"""
	home = frappe.get_cached_value("Company", pi.company, "default_currency")
	currency = frappe.get_cached_value("Account", account, "account_currency") or home
	if currency not in (home, pi.currency):
		_refuse(_("a {0} Purchase Invoice paid from {1}, which is in {2}. QuickBooks accepts only one foreign "
			"currency per transaction: use an account in {3} or {0}").format(pi.currency, account, currency, home))


def _refuse(what):
	"""
	Raise NotSupported for the paid Purchase Invoice.

	Parameters:
		what (str, required): What is not supported, translated.

	Returns:
		None. Always raises.
	"""
	raise NotSupported(_("Not supported yet: {0}.").format(what))
