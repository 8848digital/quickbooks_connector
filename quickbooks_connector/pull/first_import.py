# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""The first import of QuickBooks transactions (Import from QuickBooks), and
import_entities for a chosen set of types."""

import frappe
from frappe import _
from frappe.utils import add_days, get_datetime, now_datetime

from quickbooks_connector.tax import masters as qb_tax_masters
from quickbooks_connector.masters import employee_pull
from quickbooks_connector.pull import context as pull_context
from quickbooks_connector.pull import fetch as pull_fetch
from quickbooks_connector.pull import run as pull_run
from quickbooks_connector.pull import specs as pull_specs


@frappe.whitelist()
def start_import():
	"""Button "Import from QuickBooks since <Sync Start Date>": a background
	job on the long queue (it can take a while on a real company)."""
	from quickbooks_connector.core.settings import get_settings

	frappe.only_for(("System Manager", "Accounts Manager"))
	settings = get_settings()
	if not settings.get("sync_start_date"):
		frappe.throw(_("Set the Sync Start Date first"))
	if not settings.is_connected:
		frappe.throw(_("Not connected to QuickBooks"))
	frappe.enqueue("quickbooks_connector.pull.first_import.run_import", queue="long", timeout=4 * 3600,
		job_id="quickbooks_import", deduplicate=True)
	return {"message": _("Import from QuickBooks since {0} started in the background. Results: Sync Log "
		"(\"QuickBooks Import\") and the Sync Dashboard.").format(frappe.format(settings.sync_start_date, "Date"))}


def run_import(since=None):
	"""Everything changed in QuickBooks since the Sync Start Date: masters
	(customers, vendors, items), then invoices, credit memos, bills, vendor
	credits, expenses and payments, page by page, each record through the
	normal pull (one savepoint per record, a Sync Issue when it fails),
	then records deleted in QuickBooks (CDC, at most 30 days back).
	Waits for a running pull; doesn't move Last Pull At."""
	from quickbooks_connector.core import currency as qb_currency
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings
	from quickbooks_connector.core.sync_log import log_action

	lock = frappe.cache().lock("quickbooks_invoice_pull", timeout=4 * 3600, blocking_timeout=900)
	if not lock.acquire(blocking=True):
		frappe.throw(_("A QuickBooks pull is still running; try the import again later"))
	try:
		settings = get_settings()
		since = get_datetime(since or settings.get("sync_start_date"))
		ctx = pull_context.PullContext(QuickBooksAPI(), settings)
		masters = {}
		frappe.flags.in_quickbooks_pull = True
		try:
			qb_currency.pull_currencies(ctx)
			frappe.db.commit()
			frappe.cache().delete_value(qb_tax_masters.THROTTLE_KEY)
			qb_tax_masters.pull_with_pull(ctx)
			for entity, fn in pull_specs.MASTER_PULL:
				counts = masters.setdefault(entity, {})
				for record in pull_fetch.query_changed(ctx.api, entity, since):
					outcome = pull_run.pull_master(entity, record, fn)
					counts[outcome] = counts.get(outcome, 0) + 1
			employee_pull.pull_changed(ctx.api, since, masters.setdefault("Employee", {}))
			for entity in pull_specs.PULL_ORDER:
				for record in pull_fetch.fetch_changed(ctx, entity, since):
					ctx.process(entity, record)
			pull_run.pull_deleted_and_voided(ctx, max(since, add_days(now_datetime(), -pull_specs.CDC_MAX_DAYS)))
		finally:
			frappe.flags.in_quickbooks_pull = False
		summary = {"since": str(since), "masters": masters, **ctx.summary()}
		log_action("QuickBooks Import", summary, status="Failed" if summary["failed"] else "Success",
			entity_type="Transactions")
		frappe.db.commit()
		return summary
	finally:
		try:
			lock.release()
		except Exception:
			pass


def import_entities(entities, since, dry_run=1):
	"""
	Pull the given QuickBooks entity types changed since a date, through the
	normal pull: for records older than the pull cursor, for example after
	an update adds a new entity type (Deposit, Transfer, ...).

	    bench --site <site> execute quickbooks_connector.pull.first_import.import_entities \
	        --kwargs "{'entities': ['Deposit'], 'since': '2026-01-01'}"

	Parameters:
		entities (list, required): QuickBooks entity names.
		since (str, required): Date or datetime.
		dry_run (int, optional): 1 (default) lists the records not in ERPNext yet and changes nothing.

	Returns:
		dict: The plan (dry run) or the pull summary.
	"""
	from quickbooks_connector.core import entity_map as qb_entity_map
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings
	from quickbooks_connector.core.sync_log import log_action

	if isinstance(entities, str):
		entities = frappe.parse_json(entities) if entities.startswith("[") else [entities]
	ctx = pull_context.PullContext(QuickBooksAPI(), get_settings())
	since = get_datetime(since)
	if int(dry_run):
		plan = []
		for entity in entities:
			for record in pull_fetch.fetch_changed(ctx, entity, since):
				row = qb_entity_map.get(entity, record["Id"])
				plan.append({"entity": entity, "qb_id": record["Id"], "date": record.get("TxnDate"),
					"amount": record.get("TotalAmt", record.get("Amount")),
					"in_erpnext": f"{row.reference_doctype} {row.reference_name}" if row else None})
		print(frappe.as_json({"dry_run": 1, "records": plan}))
		return {"dry_run": 1, "records": plan}
	frappe.flags.in_quickbooks_pull = True
	try:
		for entity in entities:
			for record in pull_fetch.fetch_changed(ctx, entity, since):
				ctx.process(entity, record)
	finally:
		frappe.flags.in_quickbooks_pull = False
	frappe.db.commit()
	summary = ctx.summary()
	log_action("QuickBooks Import (entities)", {"entities": entities, "since": str(since), **summary},
		status="Failed" if summary["failed"] else "Success", entity_type="Transactions")
	frappe.db.commit()
	return summary
