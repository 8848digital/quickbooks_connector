# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Payment Entry rules of QuickBooks: warn on save, fail the push.

| Payment                       | Rule (QuickBooks error otherwise)                          |
|-------------------------------|------------------------------------------------------------|
| Customer or Supplier payment  | bank account in the company currency or the party currency |
|                               | (6000 "only one foreign currency per transaction")         |
| Receive from a Customer       | bank account not a Credit Card account in QuickBooks       |
|                               | (6430 payment cannot go into a credit card account)        |
| Internal Transfer             | not two different foreign currencies (6000)                |

ERPNext never blocks these documents (client decision, #34):
- Save of a draft shows an orange message (validate).
- The push stops before it calls QuickBooks and fails with the rule and
  how to fix it (check_before_push); the Sync Issue keeps that message.
  It is not retried automatically (qb_issues.NO_RETRY_PREFIX) and closes
  when the Payment Entry is cancelled (on_cancel), before it is amended.

Checked only when QuickBooks is connected, for the QuickBooks company, on or
after the sync start date. Documents written by the pull are not checked.
The checks read local data only (no QuickBooks call).
"""

import frappe
from frappe import _
from frappe.utils import getdate

from quickbooks_connector.core.doc_hooks import pull_in_progress

CREDIT_CARD = "Credit Card"


class QuickBooksRule(frappe.ValidationError):
	"""The Payment Entry breaks a QuickBooks rule; the push can't succeed."""


def validate(doc, method=None):
	"""
	doc_events validate for Payment Entry: on save of a draft, show an
	orange message for every QuickBooks rule the payment breaks. It never
	stops the save or the submit.

	Parameters:
		doc (Document, required): The Payment Entry.
		method (str, optional): The hook event name passed by Frappe.

	Returns:
		None
	"""
	if doc.docstatus != 0 or not applies(doc):
		return
	found = problems(doc)
	if not found:
		return
	lines = [_("{0} To fix it: {1}.").format(p.rule, p.fix) for p in found]
	lines.append(_("You can submit it, but the push to QuickBooks will fail with a Sync Issue."))
	frappe.msgprint("<br><br>".join(lines), title=_("QuickBooks will refuse this payment"), indicator="orange")


def on_cancel(doc, method=None):
	"""
	doc_events on_cancel for Payment Entry: close the Sync Issue of a
	QuickBooks rule the payment broke; the cancel is the fix (an amendment
	is a new document).

	Parameters:
		doc (Document, required): The Payment Entry.
		method (str, optional): The hook event name passed by Frappe.

	Returns:
		None
	"""
	from quickbooks_connector.core import issues as qb_issues

	qb_issues.close_rule_issues(doc.doctype, doc.name, _("The Payment Entry was cancelled; nothing is sent to QuickBooks."))


def check_before_push(doc):
	"""
	Raise QuickBooksRule when QuickBooks would refuse the payment, with the
	rule and how to fix it. Called by the push before any QuickBooks call.

	Parameters:
		doc (Document, required): The submitted Payment Entry.

	Returns:
		None
	"""
	found = problems(doc)
	if found:
		from quickbooks_connector.core.issues import NO_RETRY_PREFIX

		raise QuickBooksRule(" ".join(_("{0} {1} How to fix: cancel {2}, amend it, {3}, and submit it again.").format(
			NO_RETRY_PREFIX, p.rule, doc.name, p.fix) for p in found))


def applies(doc):
	"""
	True when the Payment Entry goes to QuickBooks: connected, the
	QuickBooks company, on or after the sync start date, not from the pull.

	Parameters:
		doc (Document, required): The Payment Entry.

	Returns:
		bool: True to check the document.
	"""
	if pull_in_progress(doc):
		return False
	from quickbooks_connector.core.settings import get_settings

	try:
		settings = get_settings()
	except Exception:
		return False
	if not settings.get("is_connected") or doc.company != settings.get("company"):
		return False
	start = settings.get("sync_start_date")
	return not (start and getdate(doc.posting_date) < getdate(start))


def problems(doc):
	"""
	The messages for every rule the Payment Entry breaks.

	Parameters:
		doc (Document, required): The Payment Entry.

	Returns:
		list: frappe._dict(rule, fix) per broken rule, translated; empty when
			QuickBooks accepts the payment.
	"""
	home = frappe.get_cached_value("Company", doc.company, "default_currency")
	if doc.payment_type == "Internal Transfer":
		return _transfer_problems(doc, home)
	if doc.party_type not in ("Customer", "Supplier") or not doc.party:
		return []
	return _party_problems(doc, home)


def _party_problems(doc, home):
	"""
	Currency and account-type rules for a Customer or Supplier payment.

	Parameters:
		doc (Document, required): The Payment Entry.
		home (str, required): The company currency.

	Returns:
		list: Translated messages.
	"""
	receive = doc.payment_type == "Receive"
	bank = doc.paid_to if receive else doc.paid_from
	if not bank:
		return []
	bank_currency = (doc.paid_to_account_currency if receive else doc.paid_from_account_currency) or home
	party_currency = (doc.paid_from_account_currency if receive else doc.paid_to_account_currency) or home
	found = []
	if bank_currency not in (home, party_currency):
		allowed = home if party_currency == home else _("{0} or {1}").format(home, party_currency)
		found.append(_problem(_("QuickBooks accepts only one foreign currency per payment. {0} {1} uses {2}, but {3} "
			"is in {4}.").format(_(doc.party_type), doc.party, party_currency, bank, bank_currency),
			_("use an account in {0}").format(allowed)))
	if doc.party_type == "Customer" and receive and qbo_account_type(bank) == CREDIT_CARD:
		found.append(_problem(_("QuickBooks can't deposit a customer payment into a credit card account, and {0} is "
			"a Credit Card account in QuickBooks.").format(bank), _("use a Bank or Cash account")))
	return found


def _transfer_problems(doc, home):
	"""
	Currency rule for an Internal Transfer.

	Parameters:
		doc (Document, required): The Payment Entry.
		home (str, required): The company currency.

	Returns:
		list: Translated messages.
	"""
	source = doc.paid_from_account_currency or home
	target = doc.paid_to_account_currency or home
	if source == home or target == home or source == target:
		return []
	return [_problem(_("QuickBooks accepts only one foreign currency per transfer. {0} is in {1} and {2} is in "
		"{3}.").format(doc.paid_from, source, doc.paid_to, target),
		_("transfer through an account in {0} (two transfers)").format(home))]


def _problem(rule, fix):
	"""
	One broken QuickBooks rule.

	Parameters:
		rule (str, required): What QuickBooks refuses and why, translated.
		fix (str, required): What to change, translated, e.g. "use an account in USD".

	Returns:
		frappe._dict: rule, fix.
	"""
	return frappe._dict(rule=rule, fix=fix)


def qbo_account_type(account):
	"""
	QuickBooks AccountType of an ERPNext account, from local data: the
	Account Link row in Quickbooks Setting, else the Account Type Map /
	account type (qb_accounts.qbo_account_type_for).

	Parameters:
		account (str, required): The ERPNext Account name.

	Returns:
		str: The QuickBooks AccountType, e.g. "Bank" or "Credit Card".
	"""
	linked = frappe.db.get_value("QuickBooks Account Link", {"parenttype": "Quickbooks Setting",
		"erpnext_account": account}, "qbo_account_type")
	if linked:
		return linked
	from quickbooks_connector.masters.accounts import qbo_account_type_for

	return qbo_account_type_for(frappe.get_cached_doc("Account", account))
