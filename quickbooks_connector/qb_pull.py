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
flags.from_quickbooks, so no push hook calls QuickBooks.
"""

from dataclasses import dataclass
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import add_days, add_to_date, flt, get_datetime, get_system_timezone, getdate, now_datetime

from quickbooks_connector import qb_classes, qb_refund_receipts, qb_sales_receipts, qb_tax_masters
from quickbooks_connector.qb_constants import MINOR_VERSION
from quickbooks_connector.qb_totals import CHARGE_ITEM_PREFIX

PAGE_SIZE = 100
OVERLAP_MINUTES = 5
CDC_MAX_DAYS = 30  # QuickBooks CDC answers at most 30 days back
GENERIC_EXPENSE_ITEM = "QuickBooks Expense"


@dataclass(frozen=True)
class Spec:
	entity: str
	doctype: str
	is_return: int
	party_type: str
	party_ref: str
	label: str

	@property
	def selling(self):
		return self.doctype == "Sales Invoice"


SPECS = {
	"Invoice": Spec("Invoice", "Sales Invoice", 0, "Customer", "CustomerRef", "invoice"),
	"CreditMemo": Spec("CreditMemo", "Sales Invoice", 1, "Customer", "CustomerRef", "credit memo"),
	"Bill": Spec("Bill", "Purchase Invoice", 0, "Supplier", "VendorRef", "bill"),
	"VendorCredit": Spec("VendorCredit", "Purchase Invoice", 1, "Supplier", "VendorRef", "vendor credit"),
	"Purchase": Spec("Purchase", "Purchase Invoice", 0, "Supplier", "EntityRef", "expense"),
	"JournalEntry": Spec("JournalEntry", "Journal Entry", 0, "", "", "journal entry"),
	"Payment": Spec("Payment", "Payment Entry", 0, "Customer", "CustomerRef", "payment"),
	"BillPayment": Spec("BillPayment", "Payment Entry", 0, "Supplier", "VendorRef", "bill payment"),
	"SalesReceipt": Spec("SalesReceipt", "Sales Invoice", 0, "Customer", "CustomerRef", "sales receipt"),
	"RefundReceipt": Spec("RefundReceipt", "Sales Invoice", 1, "Customer", "CustomerRef", "refund receipt"),
}
# documents first, payments last (they allocate to the documents)
PULL_ORDER = ("Invoice", "CreditMemo", "Bill", "VendorCredit", "Purchase", "SalesReceipt", "RefundReceipt", "JournalEntry",
	"Payment", "BillPayment", "Deposit", "Transfer", "CreditCardPayment")
# entities QuickBooks can void (TotalAmt 0, note "Voided"): a void of a document made in QuickBooks
# cancels like a delete (one made in ERPNext: qb_deleted.handle_void, any entity)
VOIDABLE_ENTITIES = ("Invoice", "SalesReceipt", "RefundReceipt")
# QuickBooks bank records -> the function that pulls them (qb_bank_journals.apply):
# deletes cancel through qb_bank_journals.cancel_deleted
BANK_ENTITIES = {
	"Deposit": "quickbooks_connector.qb_bank_journals.apply_deposit",
	"Transfer": "quickbooks_connector.qb_bank_transfers.apply_transfer",
	"CreditCardPayment": "quickbooks_connector.qb_bank_transfers.apply_card_payment",
}
# entity name in the endpoint / query / CDC -> key QuickBooks puts its records under
# (sandbox, 16 Dec: CreditCardPayment records come back as "CreditCardPaymentTxn")
RESPONSE_KEYS = {"CreditCardPayment": "CreditCardPaymentTxn"}
DOCUMENT_ENTITIES = ("Invoice", "CreditMemo", "Bill", "VendorCredit")
PAYMENT_ENTITIES = ("Payment", "BillPayment")
# LinkedTxn.TxnType on an Invoice / Bill / credit -> payment entity
LINKED_PAYMENT_TYPES = {"Payment": "Payment", "BillPayment": "BillPayment",
	"BillPaymentCheck": "BillPayment", "BillPaymentCreditCard": "BillPayment"}
# QuickBooks master entity -> api function that creates / updates it in ERPNext
MASTER_PULL = (("Customer", "create_or_update_customer"), ("Vendor", "create_or_update_supplier"),
	("Item", "create_or_update_item"))


# ------------------------------------------------------------------ entry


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
	from quickbooks_connector.api import QuickBooksAPI, get_settings, log_action

	settings = get_settings()
	if not settings.is_connected:
		frappe.throw(_("Not connected to QuickBooks"))

	started = now_datetime()
	since = get_datetime(settings.get("last_pull_at") or settings.get("sync_start_date") or add_days(started, -30))
	since = add_to_date(since, minutes=-OVERLAP_MINUTES)
	ctx = PullContext(QuickBooksAPI(), settings)

	frappe.flags.in_quickbooks_pull = True
	try:
		try:
			from quickbooks_connector import qb_currency

			qb_currency.pull_currencies(ctx)
			frappe.db.commit()
		except Exception as e:
			frappe.db.rollback()
			log_action("QuickBooks currency pull failed", {"error": str(e)}, status="Failed")
		qb_tax_masters.pull_with_pull(ctx)  # at most once an hour; never stops the pull
		for entity, fn in MASTER_PULL:  # master edits made in QuickBooks (a failure opens a Sync Issue)
			for record in query_changed(ctx.api, entity, since):
				pull_master(entity, record, fn)
		for entity in PULL_ORDER:
			for record in fetch_changed(ctx, entity, since):
				ctx.process(entity, record)
		pull_deleted_and_voided(ctx, max(since, add_days(started, -CDC_MAX_DAYS)))
	finally:
		frappe.flags.in_quickbooks_pull = False

	frappe.db.set_value("Quickbooks Setting", settings.name, "last_pull_at", ctx.next_cursor(started))
	frappe.db.commit()
	summary = ctx.summary()
	log_action("QuickBooks Pull", summary, status="Failed" if summary["failed"] else "Success",
		entity_type="Transactions")
	frappe.db.commit()
	return summary


@frappe.whitelist()
def start_import():
	"""Button "Import from QuickBooks since <Sync Start Date>": a background
	job on the long queue (it can take a while on a real company)."""
	from quickbooks_connector.api import get_settings

	frappe.only_for(("System Manager", "Accounts Manager"))
	settings = get_settings()
	if not settings.get("sync_start_date"):
		frappe.throw(_("Set the Sync Start Date first"))
	if not settings.is_connected:
		frappe.throw(_("Not connected to QuickBooks"))
	frappe.enqueue("quickbooks_connector.qb_pull.run_import", queue="long", timeout=4 * 3600,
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
	from quickbooks_connector import qb_currency
	from quickbooks_connector.api import QuickBooksAPI, get_settings, log_action

	lock = frappe.cache().lock("quickbooks_invoice_pull", timeout=4 * 3600, blocking_timeout=900)
	if not lock.acquire(blocking=True):
		frappe.throw(_("A QuickBooks pull is still running; try the import again later"))
	try:
		settings = get_settings()
		since = get_datetime(since or settings.get("sync_start_date"))
		ctx = PullContext(QuickBooksAPI(), settings)
		masters = {}
		frappe.flags.in_quickbooks_pull = True
		try:
			qb_currency.pull_currencies(ctx)
			frappe.db.commit()
			frappe.cache().delete_value(qb_tax_masters.THROTTLE_KEY)
			qb_tax_masters.pull_with_pull(ctx)
			for entity, fn in MASTER_PULL:
				counts = masters.setdefault(entity, {})
				for record in query_changed(ctx.api, entity, since):
					outcome = pull_master(entity, record, fn)
					counts[outcome] = counts.get(outcome, 0) + 1
			for entity in PULL_ORDER:
				for record in fetch_changed(ctx, entity, since):
					ctx.process(entity, record)
			pull_deleted_and_voided(ctx, max(since, add_days(now_datetime(), -CDC_MAX_DAYS)))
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


def pull_master(entity, record, fn_name):
	"""One QuickBooks Customer / Vendor / Item, in its own savepoint; a
	failure opens a Sync Issue (retried like any pull issue)."""
	from quickbooks_connector import api, qb_issues

	frappe.db.savepoint("qb_pull_master")
	try:
		outcome = getattr(api, fn_name)(record)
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
	from quickbooks_connector import qb_master_pull, qb_master_sync

	name = qb_master_pull.linked(entity, record.get("Id"))
	if name:
		doc = frappe.get_doc(qb_master_pull.DOCTYPES[entity], name)
		qb_master_sync.set_snapshots(entity, record["Id"], qb_master_sync.erp_values(doc), record)


def scheduled_pull():
	"""Every 5 minutes (hooks.py cron): transactions, then customer payments
	and bill payments, when "Enable Auto Pull" is on. Errors are logged."""
	from quickbooks_connector.api import get_settings, log_action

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
	from quickbooks_connector import qb_deleted

	response = ctx.api.make_request(
		"cdc", params={"entities": ",".join(PULL_ORDER), "changedSince": qbo_datetime(since), "minorversion": MINOR_VERSION}
	)
	for cdc in response.get("CDCResponse", []):
		for block in cdc.get("QueryResponse", []):
			for entity in PULL_ORDER:
				for record in records_of(block, entity):
					deleted = record.get("status") == "Deleted"
					if deleted and qb_deleted.handle(ctx, entity, record):  # a document made in ERPNext owns it
						continue
					if not deleted and qb_deleted.handle_void(ctx, entity, record):  # voided: same setting
						continue
					if entity in PAYMENT_ENTITIES:
						if deleted:
							_cancel_deleted_payment(ctx, entity, record)
						continue
					if entity == "Purchase":
						if deleted:
							from quickbooks_connector import qb_expenses

							ctx.run_in_savepoint(entity, record, lambda r=record: qb_expenses.cancel_deleted(ctx, r),
								operation="Delete")
						continue
					if entity in BANK_ENTITIES:
						if deleted:
							from quickbooks_connector import qb_bank_journals

							ctx.run_in_savepoint(entity, record, lambda e=entity, r=record: qb_bank_journals.cancel_deleted(ctx, e, r),
								operation="Delete")
						continue
					if entity == "JournalEntry":
						if deleted:
							from quickbooks_connector import qb_journal_pull

							ctx.run_in_savepoint(entity, record, lambda r=record: qb_journal_pull.cancel_deleted(ctx, r),
								operation="Delete")
						continue
					if not (deleted or (entity in VOIDABLE_ENTITIES and is_voided(record))):
						continue
					spec = SPECS[entity]
					linked = linked_doc(spec, str(record.get("Id")))
					if not linked or linked.docstatus != 1:
						continue
					ctx.run_in_savepoint(entity, record, lambda s=spec, r=record, n=linked.name, d=deleted:
						ctx.cancel_linked(s, n, r, "Deleted" if d else "Voided"), operation="Delete" if deleted else "Void")


def _cancel_deleted_payment(ctx, entity, record):
	from quickbooks_connector import qb_payments

	from quickbooks_connector import qb_credits

	from quickbooks_connector import qb_push_registry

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
		from quickbooks_connector import qb_journal_links

		if qb_journal_links.linked_journal(entity, record.get("Id")):  # a $0 payment that linked journals (G4)
			ctx.run_in_savepoint(entity, record, lambda: qb_journal_links.deleted(entity, record), operation="Delete")


def import_entities(entities, since, dry_run=1):
	"""
	Pull the given QuickBooks entity types changed since a date, through the
	normal pull: for records older than the pull cursor, for example after
	an update adds a new entity type (Deposit, Transfer, ...).

	    bench --site <site> execute quickbooks_connector.qb_pull.import_entities \
	        --kwargs "{'entities': ['Deposit'], 'since': '2026-01-01'}"

	Parameters:
		entities (list, required): QuickBooks entity names.
		since (str, required): Date or datetime.
		dry_run (int, optional): 1 (default) lists the records not in ERPNext yet and changes nothing.

	Returns:
		dict: The plan (dry run) or the pull summary.
	"""
	from quickbooks_connector import qb_entity_map
	from quickbooks_connector.api import QuickBooksAPI, get_settings, log_action

	if isinstance(entities, str):
		entities = frappe.parse_json(entities) if entities.startswith("[") else [entities]
	ctx = PullContext(QuickBooksAPI(), get_settings())
	since = get_datetime(since)
	if int(dry_run):
		plan = []
		for entity in entities:
			for record in fetch_changed(ctx, entity, since):
				row = qb_entity_map.get(entity, record["Id"])
				plan.append({"entity": entity, "qb_id": record["Id"], "date": record.get("TxnDate"),
					"amount": record.get("TotalAmt", record.get("Amount")),
					"in_erpnext": f"{row.reference_doctype} {row.reference_name}" if row else None})
		print(frappe.as_json({"dry_run": 1, "records": plan}))
		return {"dry_run": 1, "records": plan}
	frappe.flags.in_quickbooks_pull = True
	try:
		for entity in entities:
			for record in fetch_changed(ctx, entity, since):
				ctx.process(entity, record)
	finally:
		frappe.flags.in_quickbooks_pull = False
	frappe.db.commit()
	summary = ctx.summary()
	log_action("QuickBooks Import (entities)", {"entities": entities, "since": str(since), **summary},
		status="Failed" if summary["failed"] else "Success", entity_type="Transactions")
	frappe.db.commit()
	return summary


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
		from quickbooks_connector import qb_bank_transfers

		seen = {str(r["Id"]) for r in rows}
		try:
			rows += [r for r in qb_bank_transfers.sales_tax_payments(ctx.api, since) if str(r["Id"]) not in seen]
		except Exception as e:  # the report is extra: the rest of the pull goes on, the next pull tries again
			frappe.clear_messages()
			from quickbooks_connector.api import log_action

			log_action("QuickBooks sales tax payments not read", {"error": str(e)[:500], "since": str(since)},
				status="Failed", entity_type="Transfer")
	return rows


def pull_one(entity, record):
	"""Pull one QuickBooks record (used by the older Sync Payments buttons).
	Returns created / updated / skipped / error."""
	from quickbooks_connector.api import QuickBooksAPI, get_settings

	ctx = PullContext(QuickBooksAPI(), get_settings())
	frappe.flags.in_quickbooks_pull = True
	try:
		ctx.process(entity, record)
	finally:
		frappe.flags.in_quickbooks_pull = False
	for bucket in ("failed", "created", "updated", "skipped"):
		if getattr(ctx, bucket):
			return "error" if bucket == "failed" else bucket
	return "skipped"


# ---------------------------------------------------------------- QuickBooks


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
			f"ORDERBY MetaData.LastUpdatedTime STARTPOSITION {start} MAXRESULTS {PAGE_SIZE}"
		)
		rows = api.make_request("query", params={"query": sql, "minorversion": MINOR_VERSION}).get(
			"QueryResponse", {}
		)
		rows = records_of(rows, entity)
		yield from rows
		if len(rows) < PAGE_SIZE:
			return
		start += PAGE_SIZE


def records_of(response, entity):
	"""
	The records of an entity in a query or CDC response block.

	Parameters:
		response (dict, required): QueryResponse block.
		entity (str, required): Entity name as sent (e.g. "CreditCardPayment").

	Returns:
		list
	"""
	return response.get(entity) or response.get(RESPONSE_KEYS.get(entity, entity)) or []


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
	return response.get(entity) or response.get(RESPONSE_KEYS.get(entity, entity))


def query_changed_invoices(api, since):
	return query_changed(api, "Invoice", since)


def is_voided(record):
	return flt(record.get("TotalAmt")) == 0 and "voided" in (record.get("PrivateNote") or "").lower()


# ------------------------------------------------------------------ context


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


class PullContext:
	def __init__(self, api, settings):
		self.api = api
		self.settings = settings
		self.company = settings.company
		self.created, self.skipped, self.failed, self.updated = [], [], [], []
		self._tax_rates = {}
		self._qbo_accounts = {}
		self._partial = set()

	def summary(self):
		return {
			"created": len(self.created),
			"updated": len(self.updated),
			"skipped": len(self.skipped),
			"failed": len(self.failed),
			"created_list": self.created,
			"updated_list": self.updated,
			"skipped_list": self.skipped,
			"failed_list": self.failed,
		}

	def note(self, bucket, entity, record, reason, name=None, doctype=None):
		from quickbooks_connector.qb_entity_map import ENTITY_DOCTYPE

		spec = SPECS.get(entity) or frappe._dict(doctype=doctype or ENTITY_DOCTYPE.get(entity))
		getattr(self, bucket).append({
			"entity": entity,
			"doctype": doctype or spec.doctype,
			"qb_id": record.get("Id"),
			"doc_number": record.get("DocNumber"),
			"document": name,
			"sales_invoice": name if spec.doctype == "Sales Invoice" else None,
			"reason": reason,
			"last_updated": (record.get("MetaData") or {}).get("LastUpdatedTime"),
		})

	def next_cursor(self, started):
		"""Where the next pull starts: now, unless a record failed. Then just
		before the earliest failed change, so it is tried again."""
		times = []
		for row in self.failed:
			if row.get("last_updated"):
				try:
					times.append(from_qbo_datetime(row["last_updated"]))
				except ValueError:
					pass
		if not times:
			return started
		return min(started, add_to_date(min(times), seconds=-1))

	# -- one record --------------------------------------------------------

	def process(self, entity, record):
		outcome = self.run_in_savepoint(entity, record, lambda: self.apply(entity, record))
		if entity in DOCUMENT_ENTITIES:
			self.pull_linked_payments(record)
		return outcome

	def pull_linked_payments(self, record):
		"""Payments / bill payments QuickBooks links to this document, whatever
		their date: a payment older than the pull window (or recorded before
		the document reached ERPNext) would otherwise never arrive. One that
		is already right in ERPNext is skipped as unchanged."""
		seen = set()
		for txn in record.get("LinkedTxn") or []:
			entity = LINKED_PAYMENT_TYPES.get(txn.get("TxnType"))
			qb_id = str(txn.get("TxnId") or "")
			if not entity or not qb_id or (entity, qb_id) in seen:
				continue
			seen.add((entity, qb_id))
			self.run_in_savepoint(entity, {"Id": qb_id}, lambda e=entity, i=qb_id: self._apply_linked_payment(e, i))

	def _apply_linked_payment(self, entity, qb_id):
		payment = self.api.make_request(f"{entity.lower()}/{qb_id}", params={"minorversion": MINOR_VERSION},
			missing_ok=True).get(entity)
		if payment:
			return self.apply(entity, payment)

	def run_in_savepoint(self, entity, record, fn, operation=None):
		from quickbooks_connector import qb_issues
		from quickbooks_connector.api import log_action

		from quickbooks_connector import qb_push_lock

		qb_id = str(record.get("Id"))
		try:
			qb_push_lock.hold_pull(entity, qb_id)
		except qb_push_lock.PushBusy as e:
			self.note("failed", entity, record, str(e))  # the cursor stays: the next pull reads it again
			return
		savepoint = "qb_pull_record"
		frappe.db.savepoint(savepoint)
		self._partial.discard((entity, qb_id))
		skipped_before = len(self.skipped)
		try:
			outcome = fn()
		except Exception as e:
			frappe.db.rollback(save_point=savepoint)
			frappe.clear_messages()
			reason = str(e)[:500]
			ignored = qb_issues.ignored_issue("Pull", entity=entity, qbo_id=qb_id)
			if ignored:
				# Ignored by a person: no new issue, and the cursor moves on.
				self.note("skipped", entity, record, f"skipped (ignored, {ignored}): {reason}")
				frappe.db.commit()
				return
			self.note("failed", entity, record, reason)
			traceback = frappe.get_traceback()
			log_action(
				f"QuickBooks {entity} Pull Failed",
				{"qb_id": record.get("Id"), "doc_number": record.get("DocNumber"), "error": reason, "traceback": traceback},
				status="Failed", entity_type=entity, entity_id=record.get("Id"),
			)
			qb_issues.record_failure("Pull", reason, entity=entity, qbo_id=qb_id, doc_number=record.get("DocNumber"),
				operation=operation or "Create / Update", details={"error": reason, "traceback": traceback})
			frappe.db.commit()
			return
		if (entity, qb_id) not in self._partial:
			# A plain skip ("already in ERPNext") didn't sync anything, so it
			# must not close a Partial issue that is waiting for a person.
			only_skipped = len(self.skipped) > skipped_before
			qb_issues.resolve("Pull", entity=entity, qbo_id=qb_id, keep_partial=only_skipped)
		frappe.db.commit()
		return outcome

	def partial(self, spec, record, doc_name, message, error_type):
		"""The record synced, but someone should look at it (Partial issue)."""
		from quickbooks_connector import qb_issues

		self._partial.add((spec.entity, str(record.get("Id"))))
		qb_issues.record_failure("Pull", message, entity=spec.entity, qbo_id=record.get("Id"),
			doc_number=record.get("DocNumber"), reference_doctype=spec.doctype, reference_name=doc_name,
			operation="Update", status="Partial", error_type=error_type)

	def apply(self, entity, record):
		from quickbooks_connector import qb_deleted

		# a document made in ERPNext and voided in QuickBooks follows the "deleted or voided" setting
		if qb_deleted.handle_void(self, entity, record, savepoint=False):
			return
		if entity in BANK_ENTITIES:
			return frappe.get_attr(BANK_ENTITIES[entity])(self, record)
		if entity == "Purchase":
			from quickbooks_connector import qb_expenses

			return qb_expenses.apply_purchase(self, record)
		if entity == "JournalEntry":
			from quickbooks_connector import qb_journal_pull

			return qb_journal_pull.apply_journal(self, record)
		if entity in PAYMENT_ENTITIES:
			from quickbooks_connector import qb_payments

			return qb_payments.apply_payment(self, entity, record)
		spec = SPECS[entity]
		linked = linked_doc(spec, str(record["Id"]))
		if linked:
			return self.on_linked(spec, record, linked)
		if entity in VOIDABLE_ENTITIES and is_voided(record):
			self.note("skipped", entity, record, "voided in QuickBooks, not in ERPNext")
			return
		doc_number = record.get("DocNumber")
		if doc_number and frappe.db.exists(spec.doctype, doc_number) and not number_reused(spec, doc_number, record):
			self.note("skipped", entity, record, f"number {doc_number} is an ERPNext document", doc_number)
			return
		doc = self.build(spec, record)
		doc.insert(ignore_permissions=True)
		doc.submit()
		self.after_create(spec, doc, record)
		self.note("created", entity, record, "created", doc.name)

	def on_linked(self, spec, record, linked):
		"""Record already in ERPNext (pulled earlier or pushed by us)."""
		if spec.entity in VOIDABLE_ENTITIES and linked.docstatus == 1 and is_voided(record):
			return self.cancel_linked(spec, linked.name, record, "Voided")
		token = str(record.get("SyncToken"))
		stored = frappe.db.get_value(spec.doctype, linked.name, "quickbooks_sync_token")
		if linked.docstatus == 1 and stored == token and awaiting_manual_amend(spec.doctype, linked.name):
			# An earlier version stored this edit's SyncToken but only asked
			# for a manual amend (the document has payments); handle it now.
			return self.on_edit(spec, linked.name, record, token)
		if linked.docstatus != 1 or stored == token:
			self.note("skipped", spec.entity, record, "already in ERPNext", linked.name)
			return
		if not stored:
			# Synced before SyncTokens were stored: take today's version as
			# the baseline instead of comparing (pushed bills use account
			# lines that never match ERPNext's item rows).
			frappe.db.set_value(spec.doctype, linked.name, "quickbooks_sync_token", token, update_modified=False)
			self.note("skipped", spec.entity, record, "already in ERPNext (SyncToken recorded)", linked.name)
			return
		return self.on_edit(spec, linked.name, record, token)

	def on_edit(self, spec, name, record, token):
		"""The QuickBooks record changed since our last push / pull."""
		doc = frappe.get_doc(spec.doctype, name)
		changes = financial_changes(doc, record, spec) + qb_classes.changes(doc, record, self)
		memo = (record.get("CustomerMemo") or {}).get("value") or record.get("PrivateNote") or record.get("Memo")
		if not changes:
			values = {"quickbooks_sync_token": token, "quickbooks_last_sync": now_datetime()}
			if memo and memo != doc.get("remarks"):
				values["remarks"] = memo
			doc.db_set(values)
			from quickbooks_connector import qb_entity_map

			qb_entity_map.record(spec.doctype, name, spec.entity, record, "Pull")
			self.note("updated", spec.entity, record, "edited in QuickBooks (not financial): remarks/token updated", name)
			return
		if spec.entity in qb_sales_receipts.POS_ENTITIES:  # paid in the invoice itself: no Payment Entry to move
			return self.amend_from_qbo(spec, doc, record, changes)
		if spec.entity in qb_refund_receipts.REFUND_ENTITIES:  # its refund payment is made again, not moved
			return qb_refund_receipts.amend(self, spec, doc, record, changes)
		if has_payments(doc) and self._only_paid_by_payment_entries(doc):
			return self.amend_with_payments(spec, doc, record, changes)
		if has_payments(doc):
			doc.db_set("quickbooks_sync_token", token)
			if not awaiting_manual_amend(spec.doctype, name):
				doc.add_comment("Comment", _("Edited in QuickBooks, needs manual amend ({0}). It has payments, "
					"so it was not amended automatically.").format(", ".join(changes)))
			self.note("skipped", spec.entity, record,
				f"edited in QuickBooks but has payments: needs manual amend ({', '.join(changes)})", name)
			self.partial(spec, record, name, _("Edited in QuickBooks ({0}) but it has payments: amend it manually.").format(
				", ".join(changes)), "Has Payments")
			return
		self.amend_from_qbo(spec, doc, record, changes)

	@staticmethod
	def _only_paid_by_payment_entries(doc):
		"""True when Payment Entries explain everything paid on the document
		(no credit note or journal entry allocated): those can be moved."""
		from quickbooks_connector import qb_payments

		names = qb_payments.payments_of(doc.doctype, doc.name)
		if not names:
			return False
		allocated = flt(frappe.db.sql(
			"""select sum(allocated_amount) from `tabPayment Entry Reference`
			where reference_doctype=%s and reference_name=%s and docstatus=1""", (doc.doctype, doc.name))[0][0])
		return abs(flt(doc.grand_total) - flt(doc.outstanding_amount) - allocated) < 0.01

	def amend_with_payments(self, spec, doc, record, changes):
		"""Edit of a paid document: cancel its payments, cancel it, amend and
		submit it from QuickBooks, then amend the payments against the new
		document. One savepoint: if any step fails, all of it is rolled back
		and a Sync Issue is opened. Nothing is sent to QuickBooks."""
		from quickbooks_connector import qb_entity_map, qb_payments
		from quickbooks_connector.api import log_action

		cancelled = qb_payments.cancel_payments(qb_payments.payments_of(doc.doctype, doc.name))
		doc.reload()  # cancelling the payments updated its outstanding amount
		doc.flags.from_quickbooks = True
		doc.flags.ignore_permissions = True
		doc.cancel()
		new = self.build(spec, record, amended_from=doc.name)
		new.insert(ignore_permissions=True)
		new.submit()
		qb_entity_map.record(spec.doctype, new.name, spec.entity, record, "Pull")
		moved = qb_payments.reissue_payments(cancelled, {doc.name: new.name})
		new.add_comment("Comment", _("Amended from {0} because the {1} was edited in QuickBooks ({2}). "
			"Payments moved: {3}.").format(doc.name, spec.label, ", ".join(changes),
			", ".join(f"{p.amended_from} → {p.name}" for p in moved)))
		mismatch = check_totals(new, record)
		if mismatch:
			self.partial(spec, record, new.name, mismatch, "Total Mismatch")
		log_action(f"QuickBooks {spec.entity} edited -> ERPNext {spec.doctype} amended with payments",
			{"qb_id": record.get("Id"), "cancelled": doc.name, "amended": new.name, "changes": changes,
			 "payments": [(p.amended_from, p.name, [(r.reference_name, r.allocated_amount) for r in p.references]) for p in moved]},
			status="Success", entity_type=spec.entity, entity_id=record.get("Id"))
		self.note("updated", spec.entity, record,
			f"edited in QuickBooks: amended with {len(moved)} payment(s) moved ({', '.join(changes)})", new.name)

	def amend_from_qbo(self, spec, doc, record, changes):
		from quickbooks_connector.api import log_action

		doc.flags.from_quickbooks = True
		doc.flags.ignore_permissions = True
		doc.cancel()
		new = self.build(spec, record, amended_from=doc.name)
		new.insert(ignore_permissions=True)
		new.submit()
		from quickbooks_connector import qb_entity_map

		qb_entity_map.record(spec.doctype, new.name, spec.entity, record, "Pull")
		new.add_comment("Comment", _("Amended from {0} because the {1} was edited in QuickBooks ({2}).").format(
			doc.name, spec.label, ", ".join(changes)))
		mismatch = check_totals(new, record)
		if mismatch:
			self.partial(spec, record, new.name, mismatch, "Total Mismatch")
		log_action(f"QuickBooks {spec.entity} edited -> ERPNext {spec.doctype} amended",
			{"qb_id": record.get("Id"), "cancelled": doc.name, "amended": new.name, "changes": changes},
			status="Success", entity_type=spec.entity, entity_id=record.get("Id"))
		self.note("updated", spec.entity, record, f"edited in QuickBooks: amended ({', '.join(changes)})", new.name)

	def cancel_linked(self, spec, name, record, how):
		"""QuickBooks voided / deleted the record: cancel the ERPNext document
		without pushing anything back (from_quickbooks + pull flag)."""
		from quickbooks_connector.api import log_action

		from quickbooks_connector import qb_payments

		if spec.entity in qb_refund_receipts.REFUND_ENTITIES:
			qb_refund_receipts.cancel_refunds(name)  # cancelled with it, not kept as an advance
		doc = frappe.get_doc(spec.doctype, name)  # after the refunds: they change its outstanding amount
		cancelled = qb_payments.cancel_payments(qb_payments.payments_of(spec.doctype, name))
		if cancelled:
			doc.reload()  # cancelling the payments updated its outstanding amount
		doc.flags.from_quickbooks = True
		doc.flags.ignore_permissions = True
		doc.cancel()
		advances = qb_payments.reissue_payments(cancelled, {name: None})
		if advances:
			doc.add_comment("Comment", _("Its payments are kept as unallocated advances: {0}. They are applied "
				"again when QuickBooks links them to an invoice.").format(", ".join(p.name for p in advances)))
		doc.db_set({"quickbooks_sync_status": how, "quickbooks_last_sync": now_datetime()})
		from quickbooks_connector import qb_entity_map

		qb_entity_map.record(spec.doctype, name, spec.entity, record, "Pull",
			status="Deleted in QuickBooks" if how == "Deleted" else "Cancelled")
		doc.add_comment("Comment", _("Cancelled because the {0} was {1} in QuickBooks (Id {2}).").format(
			spec.label, how.lower(), record.get("Id")))
		log_action(f"QuickBooks {spec.entity} {how} -> ERPNext {spec.doctype} Cancelled",
			{"qb_id": record.get("Id"), "document": name}, status="Success",
			entity_type=spec.entity, entity_id=record.get("Id"))
		self.note("updated", spec.entity, record, f"{how.lower()} in QuickBooks: cancelled", name)

	def after_create(self, spec, doc, record):
		from quickbooks_connector import qb_entity_map
		from quickbooks_connector.api import log_action

		qb_entity_map.record(spec.doctype, doc.name, spec.entity, record, "Pull", origin="QuickBooks")
		if spec.entity in qb_refund_receipts.REFUND_ENTITIES:
			qb_refund_receipts.make_refund_payment(self, doc, record)
		mismatch = check_totals(doc, record)
		if mismatch:
			self.partial(spec, record, doc.name, mismatch, "Total Mismatch")
		log_action(
			f"QuickBooks {spec.entity} -> ERPNext {spec.doctype} Created",
			{"qb_id": record.get("Id"), "doc_number": record.get("DocNumber"), "document": doc.name,
			 "grand_total": doc.grand_total, "qb_total": record.get("TotalAmt")},
			status="Success", entity_type=spec.entity, entity_id=record.get("Id"),
		)

	# -- building the document ---------------------------------------------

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
			from quickbooks_connector import qb_currency

			party_account = qb_currency.party_account(spec.party_type, party, self.company, currency)
			doc.plc_conversion_rate = doc.conversion_rate  # price list is in the document currency
		if spec.selling:
			doc.customer = party
			doc.selling_price_list = price_list(currency, selling=True)
			if party_account:
				doc.debit_to = party_account
		else:
			doc.supplier = party
			doc.buying_price_list = price_list(currency, selling=False)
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
					allow_fractions(item_code)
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
					"item_code": generic_expense_item(),
					"item_name": account_ref.get("name") or GENERIC_EXPENSE_ITEM,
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
			keep_erpnext_taxes(doc, original, record)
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
			rows = template_rows_for_lines(name, lines, sign, self.company) if name else None
			if rows is not None:
				return name, rows
		if kept:
			rows = split_over_template(original, sum(flt(line.get("Amount")) for line in lines), sign)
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
		label = charge_label(line)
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
		return self.build(SPECS["Invoice"], record, amended_from)

	# -- masters ---------------------------------------------------------------

	def ensure_party(self, spec, ref):
		from quickbooks_connector.api import create_or_update_customer, create_or_update_supplier

		doctype = spec.party_type
		name_field = "customer_name" if doctype == "Customer" else "supplier_name"
		name = frappe.db.get_value(doctype, {"quickbooks_id": ref["value"]})
		if name:
			return name
		name = frappe.db.get_value(doctype, {name_field: ref.get("name"), "quickbooks_id": ["is", "not set"]})
		if name:
			frappe.db.set_value(doctype, name, "quickbooks_id", ref["value"], update_modified=False)
			return name
		if doctype == "Customer":
			qbo = self.api.make_request(f"customer/{ref['value']}", params={"minorversion": MINOR_VERSION})["Customer"]
			result = create_or_update_customer(qbo)
		else:
			qbo = self.api.make_request(f"vendor/{ref['value']}", params={"minorversion": MINOR_VERSION})["Vendor"]
			result = create_or_update_supplier(qbo)
		if result == "error":
			frappe.throw(_("Could not create {0} {1} (see Error Log)").format(_(doctype), ref.get("name")))
		name = frappe.db.get_value(doctype, {"quickbooks_id": ref["value"]})
		if not name:
			frappe.throw(_("{0} {1} was not created").format(_(doctype), ref.get("name")))
		currency = (qbo.get("CurrencyRef") or {}).get("value")
		if currency and currency != frappe.get_cached_value("Company", self.company, "default_currency"):
			from quickbooks_connector import qb_currency

			qb_currency.party_account(doctype, name, self.company, currency)
		return name

	def ensure_customer(self, ref):
		return self.ensure_party(SPECS["Invoice"], ref)

	def ensure_item(self, ref):
		from quickbooks_connector.api import create_or_update_item

		name = frappe.db.get_value("Item", {"quickbooks_id": ref["value"]})
		if name:
			return name
		qbo_item = self.api.make_request(f"item/{ref['value']}", params={"minorversion": MINOR_VERSION})["Item"]
		if qbo_item.get("Type") == "Category":
			frappe.throw(_("Line item {0} is a QuickBooks category").format(ref.get("name")))
		if create_or_update_item(qbo_item) == "error":
			frappe.throw(_("Could not create item {0} (see Error Log: Item Processing Error)").format(ref.get("name")))
		name = frappe.db.get_value("Item", {"quickbooks_id": ref["value"]})
		if not name:
			frappe.throw(_("Item {0} was not created").format(ref.get("name")))
		return name

	def ensure_expense_account(self, ref):
		"""ERPNext account for a QuickBooks account on a bill / expense line:
		same name in the company, else created under the group for its
		QuickBooks account type (qb_accounts)."""
		from quickbooks_connector import qb_accounts

		return qb_accounts.ensure_account(self, ref)

	# -- tax ---------------------------------------------------------------

	def tax_rate(self, detail):
		ref = detail.get("TaxRateRef") or {}
		rate_id = ref.get("value")
		if rate_id and rate_id not in self._tax_rates:
			rate = self.api.make_request(f"taxrate/{rate_id}", params={"minorversion": MINOR_VERSION}).get("TaxRate", {})
			self._tax_rates[rate_id] = (rate.get("Name") or ref.get("name") or f"Tax rate {rate_id}", rate.get("RateValue"))
		name, value = self._tax_rates.get(rate_id, (ref.get("name") or "Sales tax", None))
		return name, detail.get("TaxPercent") if detail.get("TaxPercent") is not None else value

	def ensure_tax_account(self, rate_name, percent, record, rate_id=None):
		"""
		Tax account of a tax line: "<state> - <rate>" (the state of the ship-to
		or bill-to address) when it exists, else the account the Entity Map
		links to the TaxRate (qb_tax_masters), else a new account, linked to
		the TaxRate so the next state does not make a second one.

		Parameters:
			rate_name (str, required): QuickBooks TaxRate name.
			percent (float, optional): The rate.
			record (dict, required): The QuickBooks transaction.
			rate_id (str, optional): QuickBooks TaxRate id.

		Returns:
			str: The account name.
		"""
		state = ((record.get("ShipAddr") or record.get("BillAddr") or {}).get("CountrySubDivisionCode") or "").strip()
		account_name = f"{state} - {rate_name}" if state and not rate_name.upper().startswith(state.upper()) else rate_name
		account_name = account_name[:120]
		existing = frappe.db.get_value("Account", {"company": self.company, "account_name": account_name, "is_group": 0})
		if existing:
			return existing
		mapped = qb_tax_masters.mapped_account(rate_id, self.company)
		if mapped:
			return mapped
		account = qb_tax_masters.create_tax_account(self.company, account_name, percent,
			qb_tax_masters.tax_parent(self.settings, self.company))
		qb_tax_masters.link_rate(rate_id, account)
		return account


# ------------------------------------------------------------------ helpers


def linked_doc(spec, qb_id):
	"""Submitted (else cancelled) ERPNext document linked to this QBO record.
	QuickBooks transaction ids share one sequence, so the doctype and
	is_return tell an Invoice id from a CreditMemo id (Bill / VendorCredit)."""
	for docstatus in (1, 2):
		row = frappe.db.get_value(
			spec.doctype,
			{"quickbooks_id": qb_id, "is_return": spec.is_return, "docstatus": docstatus},
			["name", "docstatus"],
			as_dict=True,
			order_by="creation desc",
		)
		if row:
			return row
	return None


def linked_sales_invoice(qb_id):
	return linked_doc(SPECS["Invoice"], qb_id)


def generic_expense_item():
	"""Non-stock item used for QuickBooks bill lines that post to an
	account instead of an item; the row's expense account carries the meaning."""
	if frappe.db.exists("Item", GENERIC_EXPENSE_ITEM):
		return GENERIC_EXPENSE_ITEM
	item = frappe.get_doc({
		"doctype": "Item",
		"item_code": GENERIC_EXPENSE_ITEM,
		"item_name": GENERIC_EXPENSE_ITEM,
		"item_group": frappe.db.get_value("Item Group", {"is_group": 0}) or "All Item Groups",
		"stock_uom": "Nos",
		"is_stock_item": 0,
		"is_sales_item": 0,
		"is_purchase_item": 1,
		"description": "Bill / vendor credit lines pulled from QuickBooks that post to an expense account",
	})
	item.flags.ignore_permissions = True
	item.insert()
	return item.name


def _money(value):
	return round(abs(flt(value)), 2)


def _line_key(row_item_code):
	qb_id = frappe.db.get_value("Item", row_item_code, "quickbooks_id")
	return str(qb_id) if qb_id else "account"


def financial_changes(doc, record, spec=None):
	"""Names of the financial differences between an ERPNext document and the
	QuickBooks record; empty when only memo / notes / email changed.
	Amounts are compared without sign (returns are negative in ERPNext).

	The lines the push adds below the items (#70, qb_totals) are not item
	rows in ERPNext: on a sales document the "ERPNext charge - <account>"
	lines are compared with the charge rows and the rounding; on a bill the
	account lines with the item rows (after the discount), the charge rows,
	the rounding and the write-off, by amount. The tax leaves out the charge
	rows, and the total is the one the push sends (rounded, less the
	write-off)."""
	spec = spec or SPECS["Invoice"]
	changes = []
	qbo_lines, qbo_charges = [], []
	qbo_tax = _money((record.get("TxnTaxDetail") or {}).get("TotalTax"))
	tax_lines = _us_purchase_tax_lines(doc, record, spec, qbo_tax)
	if tax_lines:
		qbo_tax = _money(sum(flt(line.get("Amount")) for line in tax_lines))
	for line in record.get("Line", []):
		if any(line is tax_line for tax_line in tax_lines):
			continue
		kind = line.get("DetailType")
		if spec.selling and charge_label(line):
			qbo_charges.append(_money(line.get("Amount")))
		elif kind in ("SalesItemLineDetail", "ItemBasedExpenseLineDetail"):
			detail = line[kind]
			qbo_lines.append((str(detail["ItemRef"]["value"]), _money(detail.get("Qty") or 1), _money(line.get("Amount"))))
		elif kind == "AccountBasedExpenseLineDetail":
			qbo_lines.append(("account", 1.0, _money(line.get("Amount"))))
	rows = [r for r in doc.items if not str(r.item_code or "").startswith(CHARGE_ITEM_PREFIX)]
	charges = _erp_charges(doc, spec)
	if spec.selling:
		erp_lines = [(_line_key(r.item_code), _money(r.qty), _money(r.amount)) for r in rows]
		lines_changed = sorted(qbo_lines) != sorted(erp_lines) or sorted(qbo_charges) != sorted(charges)
	else:
		erp_amounts = [_money(_purchase_row_amount(r, doc)) for r in rows] + charges
		lines_changed = sorted(line[2] for line in qbo_lines) != sorted(erp_amounts)
	if lines_changed:
		changes.append("lines")
	if abs(qbo_tax - erp_tax(doc)) > 0.01:
		changes.append("tax")
	if abs(_money(record.get("TotalAmt")) - erp_total(doc, spec)) > 0.01:
		changes.append("total")
	currency = (record.get("CurrencyRef") or {}).get("value")
	if currency and currency != doc.currency:
		changes.append("currency")
	if record.get("TxnDate") and getdate(record["TxnDate"]) != getdate(doc.posting_date):
		changes.append("date")
	party_field = "customer" if spec.selling else "supplier"
	party_qb_id = frappe.db.get_value(spec.party_type, getattr(doc, party_field), "quickbooks_id")
	if str((record.get(spec.party_ref) or {}).get("value")) != str(party_qb_id):
		changes.append("customer" if spec.selling else "vendor")
	if spec.entity in qb_sales_receipts.POS_ENTITIES and qb_sales_receipts.deposit_changed(doc, record):
		changes.append("deposit account")
	if spec.entity in qb_refund_receipts.REFUND_ENTITIES and qb_refund_receipts.refund_account_changed(doc, record):
		changes.append("refund account")
	return changes


def charge_label(line):
	"""
	The account label of a QuickBooks sales line on an "ERPNext charge -
	<account>" item (qb_totals.charge_item), or None.

	Parameters:
		line (dict, required): A QuickBooks line.

	Returns:
		str | None: For example "Freight and Forwarding Charges".
	"""
	if line.get("DetailType") != "SalesItemLineDetail":
		return None
	name = (((line.get("SalesItemLineDetail") or {}).get("ItemRef") or {}).get("name") or "")
	return name[len(CHARGE_ITEM_PREFIX):].strip() or None if name.startswith(CHARGE_ITEM_PREFIX) else None


def _erp_charges(doc, spec):
	"""
	The amounts the push sends below the item rows, positive: charge rows of
	the taxes table, the rounding, a bill's write-off, and item rows on an
	"ERPNext charge" item (made by an older pull).

	Parameters:
		doc (Document, required): The ERPNext document.
		spec (Spec, required): The pull spec.

	Returns:
		list: The amounts.
	"""
	from quickbooks_connector import qb_totals

	amounts = [_money(r.amount) for r in doc.items if str(r.item_code or "").startswith(CHARGE_ITEM_PREFIX)]
	if not getattr(doc, "taxes", None) and not flt(getattr(doc, "rounding_adjustment", 0)) \
			and not flt(getattr(doc, "write_off_amount", 0)):
		return amounts
	if not extras_pushed():
		return amounts
	amounts += [_money(qb_totals.charge_amount(row, doc)) for row in qb_totals.charge_rows(doc)]
	if flt(getattr(doc, "rounding_adjustment", 0)) and not flt(getattr(doc, "disable_rounded_total", 0)):
		amounts.append(_money(doc.rounding_adjustment))
	if not spec.selling and flt(getattr(doc, "write_off_amount", 0)):
		amounts.append(_money(doc.write_off_amount))
	return amounts


def _purchase_row_amount(row, doc):
	"""
	The amount of a bill line pushed for a Purchase Invoice row: after the
	Additional Discount when there is one (qb_totals.purchase_amount).

	Parameters:
		row (Document, required): The Purchase Invoice Item.
		doc (Document, required): The Purchase Invoice.

	Returns:
		float: The amount.
	"""
	if flt(getattr(doc, "discount_amount", 0)) and getattr(row, "net_amount", None) is not None:
		return flt(row.net_amount)
	return flt(row.amount)


def erp_tax(doc):
	"""
	The tax of an ERPNext document as QuickBooks shows it, positive: the
	taxes table without its charge rows (freight, handling), which the push
	sends as lines.

	Parameters:
		doc (Document, required): The ERPNext document.

	Returns:
		float: The tax.
	"""
	from quickbooks_connector import qb_totals

	if not getattr(doc, "taxes", None) or not extras_pushed():
		return _money(doc.total_taxes_and_charges)
	total = flt(doc.total_taxes_and_charges) * qb_totals.sign(doc)
	total -= sum(qb_totals.charge_amount(row, doc) for row in qb_totals.charge_rows(doc))
	return _money(total)


def erp_total(doc, spec=None):
	"""
	The total of an ERPNext document as the push sends it, positive: the
	rounded total when there is one, less a bill's write-off.

	Parameters:
		doc (Document, required): The ERPNext document.
		spec (Spec, optional): The pull spec; from the doctype when not given.

	Returns:
		float: The total.
	"""
	selling = spec.selling if spec else getattr(doc, "doctype", "Sales Invoice") != "Purchase Invoice"
	rounded = flt(getattr(doc, "rounded_total", 0)) if not flt(getattr(doc, "disable_rounded_total", 0)) else 0
	write_off = 0 if selling else flt(getattr(doc, "write_off_amount", 0))
	if not (rounded or write_off) or not extras_pushed():
		return _money(doc.grand_total)
	return _money(abs(rounded or flt(doc.grand_total)) - abs(write_off))


def extras_pushed():
	"""
	Whether the push sends the lines below the items (charges, rounding,
	write-off) and the rounded total: US region only (qb_totals.applies).

	Returns:
		bool: True for the US region.
	"""
	from quickbooks_connector import qb_totals
	from quickbooks_connector.api import get_settings

	return qb_totals.applies(get_settings())


def keep_erpnext_taxes(doc, original, record):
	"""
	An amendment from QuickBooks keeps the Sales Taxes and Charges Template,
	the taxes table and the discount of the cancelled invoice when QuickBooks
	has the same tax, charges and discount, and ERPNext works out the same
	total from them. Otherwise the rows the pull made from QuickBooks stay
	(template_tax_rows; charges as Actual rows).

	Example: ACC-SINV-2026-00330 (four California rows, freight 15, discount
	20 on the grand total) edited in QuickBooks: the amendment has the same
	template, rows and discount.

	Parameters:
		doc (Document, required): The amendment built from QuickBooks; changed in place.
		original (Document, required): The cancelled invoice.
		record (dict, required): The QuickBooks record.

	Returns:
		bool: True when the ERPNext taxes were kept.
	"""
	from quickbooks_connector import qb_totals

	if not original.get("taxes"):
		return False
	qbo_tax = _money((record.get("TxnTaxDetail") or {}).get("TotalTax"))
	qbo_charges = sorted(_money(line.get("Amount")) for line in record.get("Line", []) if charge_label(line))
	qbo_discount = _money(sum(flt(line.get("Amount")) for line in record.get("Line", [])
		if line.get("DetailType") == "DiscountLineDetail"))
	if abs(qbo_tax - erp_tax(original)) > 0.01 or qbo_charges != sorted(_erp_charges(original, SPECS["Invoice"])) \
			or abs(qbo_discount - _money(qb_totals.sales_discount(original))) > 0.01:
		return False
	pulled = ([r.as_dict() for r in doc.taxes], doc.get("apply_discount_on"), doc.get("discount_amount"),
		doc.get("taxes_and_charges"))
	doc.set("taxes", [])
	for row in original.taxes:
		doc.append("taxes", {field: row.get(field) for field in KEPT_TAX_FIELDS if row.get(field) is not None})
	for field in ("taxes_and_charges", "tax_category", "apply_discount_on", "additional_discount_percentage",
			"discount_amount", "additional_discount_account", "disable_rounded_total"):
		doc.set(field, original.get(field))
	try:
		doc.calculate_taxes_and_totals()
		kept = abs(erp_total(doc) - _money(record.get("TotalAmt"))) <= 0.01
	except Exception:
		frappe.clear_messages()
		kept = False
	if not kept:
		doc.set("taxes", [])
		for row in pulled[0]:
			doc.append("taxes", {k: v for k, v in row.items() if k in KEPT_TAX_FIELDS and v is not None})
		doc.update({"taxes_and_charges": pulled[3], "additional_discount_percentage": 0, "disable_rounded_total": 1,
			"apply_discount_on": pulled[1], "discount_amount": pulled[2]})
	return kept


def template_rows_for_lines(template, lines, sign, company):
	"""
	Tax rows on a template's accounts for QuickBooks tax lines: each line
	goes on the template row whose account the Entity Map links to the
	line's tax rate (qb_tax_masters), with the QuickBooks amount; rows in the
	template's order. None when a line's rate has no row in the template.

	Parameters:
		template (str, required): Sales Taxes and Charges Template.
		lines (list, required): QuickBooks TaxLine entries with an amount.
		sign (int, required): -1 for a return, else 1.
		company (str, required): The company.

	Returns:
		list | None: The rows.
	"""
	rows = frappe.get_all("Sales Taxes and Charges", filters={"parent": template,
		"parenttype": "Sales Taxes and Charges Template"}, fields=["account_head", "description", "cost_center"],
		order_by="idx")
	amounts = {}
	for line in lines:
		rate_id = ((line.get("TaxLineDetail") or {}).get("TaxRateRef") or {}).get("value")
		account = qb_tax_masters.mapped_account(rate_id, company) if rate_id else None
		if not account or account not in {row.account_head for row in rows}:
			return None
		amounts[account] = amounts.get(account, 0) + flt(line.get("Amount"))
	return [{"charge_type": "Actual", "account_head": row.account_head, "description": row.description,
		"cost_center": row.cost_center, "tax_amount": sign * flt(amounts[row.account_head], 2)}
		for row in rows if row.account_head in amounts]


def split_over_template(original, total, sign):
	"""
	The QuickBooks tax total split over the tax rows of the template an
	invoice had, by their rates (the last row takes the rounding cent), as
	Actual rows on the template's accounts.

	Example: 18.49 over 6.25 + 1 + 3 + 0.5 %: 10.75, 1.72, 5.16, 0.86.

	Parameters:
		original (Document, required): The invoice being amended.
		total (float, required): QuickBooks TotalTax (positive).
		sign (int, required): -1 for a return, else 1.

	Returns:
		list: The rows; empty when the template has no rates.
	"""
	rows = frappe.get_all("Sales Taxes and Charges", filters={"parent": original.taxes_and_charges,
		"parenttype": "Sales Taxes and Charges Template"}, fields=["account_head", "description", "cost_center", "rate"],
		order_by="idx")
	rows = [row for row in rows if flt(row.rate)]
	rates = sum(flt(row.rate) for row in rows)
	if not rates:
		return []
	result, left = [], flt(total, 2)
	for i, row in enumerate(rows):
		amount = left if i == len(rows) - 1 else flt(total * flt(row.rate) / rates, 2)
		left = flt(left - amount, 2)
		result.append({"charge_type": "Actual", "account_head": row.account_head, "description": row.description,
			"cost_center": row.cost_center, "tax_amount": sign * amount})
	return result


def _us_purchase_tax_lines(doc, record, spec, qbo_tax):
	"""
	The "Sales tax" expense lines a US bill / vendor credit pushed from
	ERPNext carries for the document's tax rows (qb_tax.apply_purchase_tax:
	QuickBooks bills have no sales tax; one line per tax row since #87). The
	edit check counts them as the tax, not as lines: otherwise any later
	change of the bill's SyncToken (a payment applied to it) looked like an
	edit of lines and tax.

	Parameters:
		doc (Document, required): The ERPNext Purchase Invoice.
		record (dict, required): The QuickBooks Bill / VendorCredit.
		spec (Spec, required): The pull spec.
		qbo_tax (float, required): QuickBooks TotalTax.

	Returns:
		list: The QuickBooks lines (empty when none).
	"""
	from quickbooks_connector.qb_tax import PURCHASE_TAX_LINE

	if spec.selling or qbo_tax or not _money(doc.total_taxes_and_charges):
		return []
	return [line for line in record.get("Line", []) if line.get("DetailType") == "AccountBasedExpenseLineDetail"
		and (line.get("Description") or "").strip() == PURCHASE_TAX_LINE]


# taxes-table fields an amendment copies from the cancelled invoice (keep_erpnext_taxes)
KEPT_TAX_FIELDS = ("charge_type", "row_id", "account_head", "description", "rate", "tax_amount", "cost_center",
	"included_in_print_rate", "included_in_paid_amount", "dont_recompute_tax", "category", "add_deduct_tax")

FRACTION_UOM = "QuickBooks Unit"


def allow_fractions(item_code):
	"""QuickBooks quantities can be fractional (3.5 hours of design) on any
	item; ERPNext refuses them when the item's UOM must be a whole number
	("Nos"). Move the item to a UOM that allows fractions, which ERPNext
	permits while the item has no stock transactions; otherwise stop with
	a reason a person can act on."""
	stock_uom = frappe.db.get_value("Item", item_code, "stock_uom")
	if not frappe.db.get_value("UOM", stock_uom, "must_be_whole_number"):
		return
	if frappe.db.exists("Stock Ledger Entry", {"item_code": item_code, "is_cancelled": 0}):
		frappe.throw(_("QuickBooks has a fractional quantity of {0}, whose UOM {1} must be a whole number and which "
			"has stock transactions: allow fractions on UOM {1} or use another item").format(item_code, stock_uom))
	if not frappe.db.exists("UOM", FRACTION_UOM):
		uom = frappe.get_doc({"doctype": "UOM", "uom_name": FRACTION_UOM, "must_be_whole_number": 0})
		uom.flags.ignore_permissions = True
		uom.insert()
	# ERPNext rebuilds the unit table when the stock unit changes and refuses
	# to drop a unit an Item Price uses: move the item's prices to the new
	# unit first (1:1, so the price itself is unchanged)
	for price in frappe.get_all("Item Price", filters={"item_code": item_code, "uom": stock_uom}, pluck="name"):
		frappe.db.set_value("Item Price", price, "uom", FRACTION_UOM)
	item = frappe.get_doc("Item", item_code)
	for row in item.get("uoms") or []:
		if row.uom == stock_uom:
			row.uom = FRACTION_UOM
	item.stock_uom = FRACTION_UOM
	item.flags.from_quickbooks = True
	item.flags.ignore_permissions = True
	item.save()
	item.add_comment("Comment", _("Unit changed from {0} to {1}: QuickBooks sells it in fractional quantities.").format(
		stock_uom, FRACTION_UOM))


MANUAL_AMEND_COMMENT = "Edited in QuickBooks, needs manual amend"


def awaiting_manual_amend(doctype, name):
	"""The pull asked for a manual amend of this document (comment)."""
	return bool(frappe.db.exists("Comment", {"reference_doctype": doctype, "reference_name": name,
		"comment_type": "Comment", "content": ["like", f"{MANUAL_AMEND_COMMENT}%"]}))


def has_payments(doc):
	if frappe.db.exists("Payment Entry Reference",
		{"reference_doctype": doc.doctype, "reference_name": doc.name, "docstatus": 1}):
		return True
	return abs(flt(doc.outstanding_amount) - flt(doc.grand_total)) > 0.01


def price_list(currency, selling):
	field = "selling" if selling else "buying"
	name = frappe.db.get_value("Price List", {field: 1, "enabled": 1, "currency": currency})
	if name:
		return name
	pl = frappe.get_doc({
		"doctype": "Price List",
		"price_list_name": f"QuickBooks {'Selling' if selling else 'Buying'} {currency}",
		"currency": currency,
		field: 1,
		"enabled": 1,
	})
	pl.insert(ignore_permissions=True)
	return pl.name


def selling_price_list(currency):
	return price_list(currency, selling=True)


def check_totals(doc, record):
	"""Tax rows and total must match QuickBooks (± 0.01), sign ignored.
	Adds a Comment per difference and returns the messages (empty: match)."""
	messages = []
	qb_total_tax = _money((record.get("TxnTaxDetail") or {}).get("TotalTax"))
	erp_total_tax = erp_tax(doc)  # without the charge rows (freight), which are lines in QuickBooks
	if abs(qb_total_tax - erp_total_tax) > 0.01:
		messages.append(_("Tax check: QuickBooks TotalTax is {0} but the tax rows add up to {1}.").format(
			qb_total_tax, erp_total_tax))
	if abs(_money(record.get("TotalAmt")) - _money(doc.grand_total)) > 0.01:
		messages.append(_("Total check: QuickBooks total is {0} but ERPNext grand total is {1}.").format(
			record.get("TotalAmt"), doc.grand_total))
	for message in messages:
		doc.add_comment("Comment", message)
	return " ".join(messages)


check_tax_total = check_totals
