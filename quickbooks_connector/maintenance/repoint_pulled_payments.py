"""Move pulled Payment Entries to the bank / cash / card account QuickBooks uses
(gap audit G1: the pull used to put every payment on "Default Account", and
put a payment into an unlinked QuickBooks account on the fallback account).

    bench --site <site> execute quickbooks_connector.maintenance.repoint_pulled_payments.run
    bench --site <site> execute quickbooks_connector.maintenance.repoint_pulled_payments.run --kwargs "{'dry_run': 0}"

Dry run (default): reads each pulled Payment / BillPayment from QuickBooks,
lists the Payment Entries whose account differs and saves the plan to
private/files/qb_repoint_plan.json. Nothing is changed and no account is
created: a QuickBooks account with no ERPNext account shows as "<name> (new,
<type>)", and the real run creates it.

Real run: reads only the saved plan. Each Payment Entry still as planned is
cancelled and amended on the new account, under the pull flags, so ERPNext
sends nothing to QuickBooks. Any QuickBooks call fails the run (asserted).
The Entity Map row moves to the amendment. A Payment Entry whose account
would change currency is listed as skipped, never changed.
"""

import json
import os
from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.utils import flt

PLAN_FILE = "qb_repoint_plan.json"


def run(dry_run=1):
	"""
	Plan (dry run) or apply the account changes.

	Parameters:
		dry_run (int, optional): 1 to list and save the plan, 0 to apply it.

	Returns:
		dict: The plan (dry run) or the results (real run).
	"""
	return __plan() if int(dry_run) else __apply()


def __plan():
	"""
	Compare every pulled payment with QuickBooks and save the plan.

	Returns:
		dict: {"change": [...], "skip": [...]}.
	"""
	from quickbooks_connector.payments import accounts as qb_payment_accounts
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings

	settings, api = get_settings(), QuickBooksAPI()
	ctx = SimpleNamespace(api=api, settings=settings, company=settings.company)
	plan = {"change": [], "skip": []}
	for row in __pulled_payments(settings.company):
		record = api.make_request(f"{row.qbo_entity.lower()}/{row.qbo_id}", params={"minorversion": 75}, missing_ok=True).get(row.qbo_entity)
		if not record:
			plan["skip"].append({**row, "reason": "not in QuickBooks"})
			continue
		currency = (record.get("CurrencyRef") or {}).get("value") or frappe.get_cached_value("Company", settings.company, "default_currency")
		found = qb_payment_accounts.resolve(ctx, settings.company, record, currency, create=False)
		item = {**row, "qbo_account": found.label, "to": found.account}
		if found.source == "failed":
			plan["skip"].append({**item, "reason": f"no ERPNext account can be found or created: {found.error}"})
			continue
		if found.source == "create":
			item["create"] = {"ref": found.ref, "qbo": found.qbo}
			target_currency = (found.qbo.get("CurrencyRef") or {}).get("value") or __currency(row.current)
		elif found.account == row.current:
			continue
		else:
			target_currency = __currency(found.account)
		if target_currency != __currency(row.current):
			plan["skip"].append({**item, "reason": "the account currency would change"})
			continue
		plan["change"].append(item)
	__save(plan)
	__print(plan)
	return plan


def __apply():
	"""
	Cancel and amend each planned Payment Entry on its new account, with no
	QuickBooks call.

	Returns:
		dict: {"done": [...], "skipped": [...], "failed": [...]}.
	"""
	plan = __load()
	result = {"done": [], "skipped": [], "failed": []}
	calls = []
	with mock.patch("quickbooks_connector.core.client.QuickBooksAPI.make_request", side_effect=lambda *a, **k: calls.append(a)
			or (_ for _ in ()).throw(AssertionError("QuickBooks call during the repair"))), \
		mock.patch("requests.request", side_effect=AssertionError("HTTP call during the repair")):
		frappe.flags.in_quickbooks_pull = True
		try:
			for item in plan["change"]:
				__apply_one(item, result)
		finally:
			frappe.flags.in_quickbooks_pull = False
	assert not calls, f"{len(calls)} QuickBooks calls"
	print(json.dumps(result, indent=1, default=str))
	return result


def __apply_one(item, result):
	"""
	Cancel + amend one Payment Entry on its new account and move its map row.

	Parameters:
		item (dict, required): Plan row.
		result (dict, required): Results, appended in place.

	Returns:
		None
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.payments import pull as qb_payments

	pe = frappe.get_doc("Payment Entry", item["payment_entry"])
	field = "paid_to" if pe.payment_type == "Receive" else "paid_from"
	if pe.docstatus != 1 or pe.get(field) != item["current"]:
		result["skipped"].append({"payment_entry": pe.name, "reason": "changed since the dry run"})
		return
	try:
		pe.flags.from_quickbooks = True
		pe.flags.ignore_permissions = True
		pe.cancel()
		target = __target(item, pe.company)
		new = qb_payments._draft_copy(pe)
		new.set(field, target)
		new.insert(ignore_permissions=True)
		new.submit()
		qb_entity_map.record("Payment Entry", new.name, item["qbo_entity"], item["qbo_id"], "Pull")
		message = f"Account {item['current']} -> {target} (QuickBooks {item['qbo_entity']} {item['qbo_id']} uses {item['qbo_account']})."
		pe.add_comment("Comment", f"Amended by the account repair: {message}")
		new.add_comment("Comment", f"Amends {pe.name}: {message}")
		frappe.db.commit()
		result["done"].append({"from": pe.name, "to": new.name, "account": target, "amount": flt(new.paid_amount)})
	except Exception as e:
		frappe.db.rollback()
		result["failed"].append({"payment_entry": pe.name, "error": str(e)[:300]})


def __target(item, company):
	"""
	The new account of a plan row; creates (or reuses by name) the account the
	dry run planned, from the QuickBooks data saved in the plan.

	Parameters:
		item (dict, required): Plan row.
		company (str, required): The ERPNext company.

	Returns:
		str: The ERPNext account.
	"""
	from quickbooks_connector.payments import accounts as qb_payment_accounts
	from quickbooks_connector.core.settings import get_settings

	if not item.get("create"):
		return item["to"]
	ref, qbo = item["create"]["ref"], item["create"]["qbo"]
	ctx = SimpleNamespace(api=None, settings=get_settings(), company=company, _qbo_accounts={ref["value"]: qbo})
	currency = (qbo.get("CurrencyRef") or {}).get("value") or frappe.get_cached_value("Company", company, "default_currency")
	return qb_payment_accounts.create_account(ctx, company, ref, currency)


def __pulled_payments(company):
	"""
	Submitted Payment Entries made by the pull, with their money account.

	Parameters:
		company (str, required): The ERPNext company.

	Returns:
		list: frappe._dict rows (payment_entry, qbo_entity, qbo_id, current, amount).
	"""
	return frappe.db.sql("""
		select pe.name payment_entry, m.qbo_entity, m.qbo_id, pe.payment_type, pe.party, pe.paid_amount amount,
			if(pe.payment_type = 'Receive', pe.paid_to, pe.paid_from) current
		from `tabPayment Entry` pe
		join `tabQuickBooks Entity Map` m on m.reference_doctype = 'Payment Entry' and m.reference_name = pe.name
			and m.origin = 'QuickBooks' and m.status = 'Linked' and ifnull(m.link_role, '') in ('', 'Main')
			and m.qbo_entity in ('Payment', 'BillPayment')
		where pe.docstatus = 1 and pe.company = %s
		order by pe.name""", company, as_dict=True)


def __currency(account):
	"""
	Account currency.

	Parameters:
		account (str, required): ERPNext account.

	Returns:
		str: The currency.
	"""
	return frappe.get_cached_value("Account", account, "account_currency")


def __path():
	"""
	The plan file path (site private files).

	Returns:
		str: Absolute path.
	"""
	return frappe.get_site_path("private", "files", PLAN_FILE)


def __save(plan):
	"""
	Write the plan file.

	Parameters:
		plan (dict, required): The plan.

	Returns:
		None
	"""
	with open(__path(), "w") as f:
		json.dump(plan, f, indent=1, default=str)


def __load():
	"""
	Read the plan file of the last dry run.

	Returns:
		dict: The plan. Throws when there is none.
	"""
	if not os.path.exists(__path()):
		frappe.throw("Run the dry run first")
	with open(__path()) as f:
		return json.load(f)


def __print(plan):
	"""
	Print the plan as a table.

	Parameters:
		plan (dict, required): The plan.

	Returns:
		None
	"""
	print(f"{'Payment Entry':<22}{'QBO':<18}{'QBO account':<22}{'now':<18}{'to':<18}{'amount':>10}")
	for item in plan["change"]:
		print(f"{item['payment_entry']:<22}{item['qbo_entity'] + ' ' + item['qbo_id']:<18}{item['qbo_account'][:21]:<22}"
			f"{item['current']:<18}{item['to']:<18}{flt(item['amount']):>10.2f}")
	for item in plan["skip"]:
		print(f"SKIP {item['payment_entry']}: {item['reason']}")
	print(f"{len(plan['change'])} to change, {len(plan['skip'])} skipped. Plan: {__path()}")
