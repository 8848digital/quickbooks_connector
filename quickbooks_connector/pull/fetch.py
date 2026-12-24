# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Reading QuickBooks for the pull: changed records (query or CDC), one
record, QuickBooks date-times, voided records, reused numbers."""

from zoneinfo import ZoneInfo

import frappe
from frappe.utils import flt, get_datetime, get_system_timezone

from quickbooks_connector.pull import specs as pull_specs
from quickbooks_connector.core.constants import MINOR_VERSION


def fetch_changed(ctx, entity, since):
	"""
	Records of an entity changed since a datetime (query_changed, or the
	entity's own finder for records the query can't list).

	Parameters:
		ctx (PullContext, required): The running pull.
		entity (str, required): QuickBooks entity.
		since (datetime, required): Changed after.

	Returns:
		list: QuickBooks records.
	"""
	rows = list(query_changed(ctx.api, entity, since))
	if entity == "Transfer":  # sales tax payments: Transfers the query doesn't list (qb_bank_transfers)
		from quickbooks_connector.payments import bank_transfers as qb_bank_transfers

		seen = {str(r["Id"]) for r in rows}
		try:
			rows += [r for r in qb_bank_transfers.sales_tax_payments(ctx.api, since) if str(r["Id"]) not in seen]
		except Exception as e:  # the report is extra: the rest of the pull goes on, the next pull tries again
			frappe.clear_messages()
			from quickbooks_connector.core.sync_log import log_action

			log_action("QuickBooks sales tax payments not read", {"error": str(e)[:500], "since": str(since)},
				status="Failed", entity_type="Transfer")
	return rows


def qbo_datetime(value):
	"""ERPNext (system timezone) datetime → ISO string with offset for QBO queries."""
	dt = get_datetime(value)
	if dt.tzinfo is None:
		dt = dt.replace(tzinfo=ZoneInfo(get_system_timezone()))
	return dt.isoformat(timespec="seconds")


def from_qbo_datetime(value):
	"""QBO '2026-12-01T03:05:00-08:00' → naive datetime in the system timezone."""
	from datetime import datetime

	dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
	return dt.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)


def query_changed(api, entity, since):
	start = 1
	while True:
		sql = (
			f"SELECT * FROM {entity} WHERE MetaData.LastUpdatedTime > '{qbo_datetime(since)}' "
			f"ORDERBY MetaData.LastUpdatedTime STARTPOSITION {start} MAXRESULTS {pull_specs.PAGE_SIZE}"
		)
		rows = api.make_request("query", params={"query": sql, "minorversion": MINOR_VERSION}).get(
			"QueryResponse", {}
		)
		rows = records_of(rows, entity)
		yield from rows
		if len(rows) < pull_specs.PAGE_SIZE:
			return
		start += pull_specs.PAGE_SIZE


def records_of(response, entity):
	"""
	The records of an entity in a query or CDC response block.

	Parameters:
		response (dict, required): QueryResponse block.
		entity (str, required): Entity name as sent (e.g. "CreditCardPayment").

	Returns:
		list
	"""
	return response.get(entity) or response.get(pull_specs.RESPONSE_KEYS.get(entity, entity)) or []


def fetch_one(api, entity, qbo_id):
	"""
	One QuickBooks record by id, or None when it is gone (error 610).

	Parameters:
		api (QuickBooksAPI, required): The QuickBooks client.
		entity (str, required): Entity name (e.g. "CreditCardPayment").
		qbo_id (str, required): QuickBooks id.

	Returns:
		dict | None
	"""
	response = api.make_request(f"{entity.lower()}/{qbo_id}", params={"minorversion": MINOR_VERSION}, missing_ok=True)
	return response.get(entity) or response.get(pull_specs.RESPONSE_KEYS.get(entity, entity))


def query_changed_invoices(api, since):
	return query_changed(api, "Invoice", since)


def is_voided(record):
	return flt(record.get("TotalAmt")) == 0 and "voided" in (record.get("PrivateNote") or "").lower()


def number_reused(spec, doc_number, record):
	"""The QuickBooks record carries the number of an ERPNext document but is
	not that document: the ERPNext document is linked to another QuickBooks
	record and belongs to another party (the naming series restarted after
	documents were deleted). Anything less certain is still skipped, so our
	own pushes (link not written yet) are never imported back."""
	values = frappe.db.get_value(spec.doctype, doc_number,
		["quickbooks_id", "customer" if spec.selling else "supplier"], as_dict=True)
	linked_to = str(values.get("quickbooks_id") or "")
	if not linked_to or linked_to == str(record.get("Id")):
		return False
	party = values.get("customer") or values.get("supplier")
	party_qbo = str(frappe.db.get_value(spec.party_type, party, "quickbooks_id") or "")
	return bool(party_qbo) and party_qbo != str((record.get(spec.party_ref) or {}).get("value") or "")
