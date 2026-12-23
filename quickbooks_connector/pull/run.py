# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""QuickBooks → ERPNext pull of transactions.

| QuickBooks   | ERPNext                     |
|--------------|-----------------------------|
| Invoice      | Sales Invoice               |
| CreditMemo   | Sales Invoice (return)      |
| Bill         | Purchase Invoice            |
| VendorCredit | Purchase Invoice (return)   |
| Purchase     | Purchase Invoice / Journal Entry (qb_expenses) |
| JournalEntry | Journal Entry (qb_journal_pull) |
| SalesReceipt | Sales Invoice, paid (is_pos, qb_sales_receipts) |
| RefundReceipt | Sales Invoice return + refund Payment Entry (qb_refund_receipts) |
| Deposit      | Journal Entry (qb_bank_journals) |
| Transfer     | Payment Entry Internal Transfer / Journal Entry (qb_bank_transfers) |
| CreditCardPayment | Payment Entry Internal Transfer, bank → card (qb_bank_transfers) |

run_pull() reads records changed since `last_pull_at` and, per record:
- not in ERPNext yet: creates the submitted document, with the party,
  items, accounts and tax rows it needs;
- in ERPNext, new SyncToken: memo-only change → remarks updated; financial
  change → cancel + amend + submit, or a Comment when it has payments;
- deleted (CDC) or voided (invoices): cancels the ERPNext document. A
  document made in ERPNext follows the setting "When a document made in
  ERPNext is deleted or voided in QuickBooks" instead (qb_deleted).

Each record runs in its own savepoint, so one failure never stops the
others, and the cursor never moves past a failed record. While a pull runs,
frappe.flags.in_quickbooks_pull is set and every document gets
flags.from_quickbooks, so no push hook calls QuickBooks."""

import frappe
from frappe import _
from frappe.utils import add_days, add_to_date, get_datetime, now_datetime

from quickbooks_connector.tax import masters as qb_tax_masters
from quickbooks_connector.masters import employee_pull
from quickbooks_connector.pull import context as pull_context
from quickbooks_connector.pull import documents as pull_docs
from quickbooks_connector.pull import fetch as pull_fetch
from quickbooks_connector.pull import specs as pull_specs
from quickbooks_connector.core.constants import MINOR_VERSION


@frappe.whitelist()
def pull_invoices():
	"""Button ("Pull from QuickBooks"): documents, then payments."""
	frappe.only_for(("System Manager", "Accounts Manager"))
	return run_pull()


def run_pull():
	"""One pull at a time: the 5-minute job and the button must not create
	the same document twice."""
	lock = frappe.cache().lock("quickbooks_invoice_pull", timeout=900, blocking_timeout=0)
	if not lock.acquire(blocking=False):
		return {"created": 0, "updated": 0, "skipped": 0, "failed": 0, "busy": True,
			"skipped_list": [{"reason": _("Another pull is already running; try again in a minute")}]}
	try:
		return _run_pull()
	finally:
		try:
			lock.release()
		except Exception:
			pass


def _run_pull():
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings
	from quickbooks_connector.core.sync_log import log_action

	settings = get_settings()
	if not settings.is_connected:
		frappe.throw(_("Not connected to QuickBooks"))

	started = now_datetime()
	since = get_datetime(settings.get("last_pull_at") or settings.get("sync_start_date") or add_days(started, -30))
	since = add_to_date(since, minutes=-pull_specs.OVERLAP_MINUTES)
	ctx = pull_context.PullContext(QuickBooksAPI(), settings)

	frappe.flags.in_quickbooks_pull = True
	try:
		try:
			from quickbooks_connector.core import currency as qb_currency

			qb_currency.pull_currencies(ctx)
			frappe.db.commit()
		except Exception as e:
			frappe.db.rollback()
			log_action("QuickBooks currency pull failed", {"error": str(e)}, status="Failed")
		qb_tax_masters.pull_with_pull(ctx)  # at most once an hour; never stops the pull
		for entity, fn in pull_specs.MASTER_PULL:  # master edits made in QuickBooks (a failure opens a Sync Issue)
			for record in pull_fetch.query_changed(ctx.api, entity, since):
				pull_master(entity, record, fn)
		employee_pull.pull_changed(ctx.api, since)  # #104: own step, never stops the pull
		for entity in pull_specs.PULL_ORDER:
			for record in pull_fetch.fetch_changed(ctx, entity, since):
				ctx.process(entity, record)
		pull_deleted_and_voided(ctx, max(since, add_days(started, -pull_specs.CDC_MAX_DAYS)))
	finally:
		frappe.flags.in_quickbooks_pull = False

	frappe.db.set_value("Quickbooks Setting", settings.name, "last_pull_at", ctx.next_cursor(started))
	frappe.db.commit()
	summary = ctx.summary()
	log_action("QuickBooks Pull", summary, status="Failed" if summary["failed"] else "Success",
		entity_type="Transactions")
	frappe.db.commit()
	return summary


def pull_master(entity, record, fn_name):
	"""One QuickBooks Customer / Vendor / Item, in its own savepoint; a
	failure opens a Sync Issue (retried like any pull issue)."""
	from quickbooks_connector.core import issues as qb_issues
	from quickbooks_connector.masters import item_pull, party_pull

	frappe.db.savepoint("qb_pull_master")
	try:
		if "." in fn_name:  # a dotted path (masters.employee_pull, #104)
			outcome = frappe.get_attr(fn_name)(record)
		else:
			outcome = getattr(item_pull if fn_name == "create_or_update_item" else party_pull, fn_name)(record)
		if outcome == "error":
			frappe.throw(_("Could not create / update ERPNext record for QuickBooks {0} {1}: see Error Log").format(
				entity, record.get("Id")))
	except Exception as e:
		frappe.db.rollback(save_point="qb_pull_master")
		frappe.clear_messages()
		if qb_issues.ignored_issue("Pull", entity=entity, qbo_id=record.get("Id")):
			frappe.db.commit()
			return "skipped"
		qb_issues.record_failure("Pull", str(e)[:500], entity=entity, qbo_id=record.get("Id"),
			doc_number=record.get("DisplayName") or record.get("Name"), operation="Create / Update",
			details={"error": str(e), "traceback": frappe.get_traceback()})
		frappe.db.commit()
		return "failed"
	if outcome == "created":
		__snapshot_new_master(entity, record)
	qb_issues.resolve("Pull", entity=entity, qbo_id=record.get("Id"))
	frappe.db.commit()
	return outcome or "skipped"


def __snapshot_new_master(entity, record):
	"""
	Store the snapshots of a master the pull just created, so the next pull
	skips it until it changes.

	Parameters:
		entity (str, required): Customer, Vendor or Item.
		record (dict, required): The QuickBooks record.

	Returns:
		None
	"""
	from quickbooks_connector.masters import sync_pull as qb_master_pull
	from quickbooks_connector.masters import sync_push as qb_master_sync

	if entity not in qb_master_pull.DOCTYPES:  # an employee stores its own snapshots (masters.employee_pull)
		return
	name = qb_master_pull.linked(entity, record.get("Id"))
	if name:
		doc = frappe.get_doc(qb_master_pull.DOCTYPES[entity], name)
		qb_master_sync.set_snapshots(entity, record["Id"], qb_master_sync.erp_values(doc), record)


def scheduled_pull():
	"""Every 5 minutes (hooks.py cron): transactions, then customer payments
	and bill payments, when "Enable Auto Pull" is on. Errors are logged."""
	from quickbooks_connector.core.settings import get_settings
	from quickbooks_connector.core.sync_log import log_action

	settings = get_settings()
	if not settings.is_connected or not frappe.utils.cint(settings.get("enable_auto_pull")):
		return
	for step, fn in (("transactions and payments", run_pull),):
		try:
			fn()
		except Exception as e:
			frappe.db.rollback()
			log_action(f"Scheduled QuickBooks pull of {step} failed", {"error": str(e), "traceback": frappe.get_traceback()},
				status="Failed")
			frappe.db.commit()


def pull_deleted_and_voided(ctx, since):
	"""CDC returns deleted records (status "Deleted"), which the query can't.
	Voided invoices are handled here too in case the query missed them.
	A deleted or voided record owned by a document made in ERPNext goes to
	qb_deleted."""
	from quickbooks_connector.pull import deleted as qb_deleted

	response = ctx.api.make_request(
		"cdc", params={"entities": ",".join(pull_specs.PULL_ORDER), "changedSince": pull_fetch.qbo_datetime(since), "minorversion": MINOR_VERSION}
	)
	for cdc in response.get("CDCResponse", []):
		for block in cdc.get("QueryResponse", []):
			for entity in pull_specs.PULL_ORDER:
				for record in pull_fetch.records_of(block, entity):
					deleted = record.get("status") == "Deleted"
					if deleted and qb_deleted.handle(ctx, entity, record):  # a document made in ERPNext owns it
						continue
					if not deleted and qb_deleted.handle_void(ctx, entity, record):  # voided: same setting
						continue
					if entity in pull_specs.PAYMENT_ENTITIES:
						if deleted:
							_cancel_deleted_payment(ctx, entity, record)
						continue
					if entity == "Purchase":
						if deleted:
							from quickbooks_connector.purchases import expense_pull as qb_expenses

							ctx.run_in_savepoint(entity, record, lambda r=record: qb_expenses.cancel_deleted(ctx, r),
								operation="Delete")
						continue
					if entity in pull_specs.BANK_ENTITIES:
						if deleted:
							from quickbooks_connector.journals import bank_journals as qb_bank_journals

							ctx.run_in_savepoint(entity, record, lambda e=entity, r=record: qb_bank_journals.cancel_deleted(ctx, e, r),
								operation="Delete")
						continue
					if entity == "JournalEntry":
						if deleted:
							from quickbooks_connector.journals import pull as qb_journal_pull

							ctx.run_in_savepoint(entity, record, lambda r=record: qb_journal_pull.cancel_deleted(ctx, r),
								operation="Delete")
						continue
					if not (deleted or (entity in pull_specs.VOIDABLE_ENTITIES and pull_fetch.is_voided(record))):
						continue
					spec = pull_specs.SPECS[entity]
					linked = pull_docs.linked_doc(spec, str(record.get("Id")))
					if not linked or linked.docstatus != 1:
						continue
					ctx.run_in_savepoint(entity, record, lambda s=spec, r=record, n=linked.name, d=deleted:
						ctx.cancel_linked(s, n, r, "Deleted" if d else "Voided"), operation="Delete" if deleted else "Void")


def _cancel_deleted_payment(ctx, entity, record):
	from quickbooks_connector.payments import pull as qb_payments

	from quickbooks_connector.payments import credits as qb_credits

	from quickbooks_connector.core import push_registry as qb_push_registry

	pay_spec = qb_payments.PAY_SPECS[entity]
	pushed = qb_push_registry.deleted_by_push(entity, record.get("Id"))
	if pushed:  # a push replaced it (supplier payment now an advance journal), maybe not committed yet
		ctx.note("skipped", entity, record, "deleted by the push of {0} {1}".format(*pushed))
		return
	name = qb_payments.linked_payment(pay_spec, record.get("Id"), ctx.company)
	if name or qb_credits.entries_of_payment(record.get("Id")):  # a credit-only payment has no Payment Entry
		ctx.run_in_savepoint(entity, record, lambda: qb_payments.cancel_payment(ctx, pay_spec, name, record, "Deleted"),
			operation="Delete")
	else:
		from quickbooks_connector.journals import links as qb_journal_links

		if qb_journal_links.linked_journal(entity, record.get("Id")):  # a $0 payment that linked journals (G4)
			ctx.run_in_savepoint(entity, record, lambda: qb_journal_links.deleted(entity, record), operation="Delete")


def pull_one(entity, record):
	"""Pull one QuickBooks record (used by the older Sync Payments buttons).
	Returns created / updated / skipped / error."""
	from quickbooks_connector.core.client import QuickBooksAPI
	from quickbooks_connector.core.settings import get_settings

	ctx = pull_context.PullContext(QuickBooksAPI(), get_settings())
	frappe.flags.in_quickbooks_pull = True
	try:
		ctx.process(entity, record)
	finally:
		frappe.flags.in_quickbooks_pull = False
	for bucket in ("failed", "created", "updated", "skipped"):
		if getattr(ctx, bucket):
			return "error" if bucket == "failed" else bucket
	return "skipped"
