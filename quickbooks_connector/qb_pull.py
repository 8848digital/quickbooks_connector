"""QuickBooks → ERPNext pull of invoices (demo scope).

pull_invoices() reads QuickBooks invoices changed since `last_pull_at` and
creates submitted Sales Invoices for the ones ERPNext doesn't have, with
their customer, items and per-jurisdiction tax rows. Each invoice runs in
its own savepoint: one failure never stops the others.

While it runs, frappe.flags.in_quickbooks_pull is set and every document
gets flags.from_quickbooks, so no push hook calls QuickBooks.
"""

from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import add_days, flt, get_datetime, get_system_timezone, getdate, now_datetime

from quickbooks_connector.qb_constants import MINOR_VERSION

PAGE_SIZE = 100
OVERLAP_MINUTES = 5


# ------------------------------------------------------------------ entry


@frappe.whitelist()
def pull_invoices():
	"""Button and scheduler entry point. Returns a summary."""
	frappe.only_for(("System Manager", "Accounts Manager"))
	return run_pull()


def run_pull():
	"""One pull at a time: the 5-minute job and the button must not create
	the same invoice twice."""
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
	since = get_datetime(settings.get("last_pull_at")) if settings.get("last_pull_at") else add_days(started, -30)
	since = frappe.utils.add_to_date(since, minutes=-OVERLAP_MINUTES)
	ctx = PullContext(QuickBooksAPI(), settings)

	frappe.flags.in_quickbooks_pull = True
	try:
		for qbo_invoice in query_changed_invoices(ctx.api, since):
			ctx.process(qbo_invoice)
		for hook in AFTER_QUERY_STEPS:
			hook(ctx, since)
	finally:
		frappe.flags.in_quickbooks_pull = False

	frappe.db.set_value("Quickbooks Setting", settings.name, "last_pull_at", started)
	frappe.db.commit()
	summary = ctx.summary()
	log_action("QuickBooks Invoice Pull", summary, status="Failed" if summary["failed"] else "Success",
		entity_type="Invoice")
	frappe.db.commit()
	return summary


def scheduled_pull():
	"""Every 5 minutes (hooks.py cron): invoices, then payments, when
	"Enable Auto Pull" is on. Errors are logged, never raised."""
	from quickbooks_connector.api import get_settings, log_action, sync_payments

	settings = get_settings()
	if not settings.is_connected or not frappe.utils.cint(settings.get("enable_auto_pull")):
		return
	for step, fn in (("invoices", run_pull), ("payments", sync_payments)):
		try:
			fn()
		except Exception as e:
			frappe.db.rollback()
			log_action(f"Scheduled QuickBooks pull of {step} failed", {"error": str(e), "traceback": frappe.get_traceback()},
				status="Failed")
			frappe.db.commit()


# Extra steps run after the invoice query (void/delete via CDC, ...).
AFTER_QUERY_STEPS = []


def pull_deleted_and_voided(ctx, since):
	"""CDC returns deleted invoices (status "Deleted"), which the query
	can't. Voided ones are handled here too in case the query missed them."""
	response = ctx.api.make_request(
		"cdc", params={"entities": "Invoice", "changedSince": qbo_datetime(since), "minorversion": MINOR_VERSION}
	)
	for cdc in response.get("CDCResponse", []):
		for block in cdc.get("QueryResponse", []):
			for qbo_invoice in block.get("Invoice", []):
				deleted = qbo_invoice.get("status") == "Deleted"
				if not (deleted or is_voided(qbo_invoice)):
					continue
				linked = linked_sales_invoice(str(qbo_invoice.get("Id")))
				if not linked or linked.docstatus != 1:
					continue
				ctx.run_in_savepoint(qbo_invoice, lambda inv=qbo_invoice, name=linked.name, d=deleted:
					ctx.cancel_linked(name, inv, "Deleted" if d else "Voided"))


AFTER_QUERY_STEPS.append(pull_deleted_and_voided)


# ---------------------------------------------------------------- QuickBooks


def qbo_datetime(value):
	"""ERPNext (system timezone) datetime → ISO string with offset for QBO queries."""
	dt = get_datetime(value)
	if dt.tzinfo is None:
		dt = dt.replace(tzinfo=ZoneInfo(get_system_timezone()))
	return dt.isoformat(timespec="seconds")


def query_changed_invoices(api, since):
	start = 1
	while True:
		sql = (
			f"SELECT * FROM Invoice WHERE MetaData.LastUpdatedTime > '{qbo_datetime(since)}' "
			f"ORDERBY MetaData.LastUpdatedTime STARTPOSITION {start} MAXRESULTS {PAGE_SIZE}"
		)
		rows = api.make_request("query", params={"query": sql, "minorversion": MINOR_VERSION}).get(
			"QueryResponse", {}
		).get("Invoice", [])
		yield from rows
		if len(rows) < PAGE_SIZE:
			return
		start += PAGE_SIZE


def is_voided(qbo_invoice):
	return flt(qbo_invoice.get("TotalAmt")) == 0 and "voided" in (qbo_invoice.get("PrivateNote") or "").lower()


# ------------------------------------------------------------------ context


class PullContext:
	def __init__(self, api, settings):
		self.api = api
		self.settings = settings
		self.company = settings.company
		self.created, self.skipped, self.failed, self.updated = [], [], [], []
		self._tax_rates = {}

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

	def note(self, bucket, qbo_invoice, reason, name=None):
		getattr(self, bucket).append({
			"qb_id": qbo_invoice.get("Id"),
			"doc_number": qbo_invoice.get("DocNumber"),
			"sales_invoice": name,
			"reason": reason,
		})

	# -- one invoice --------------------------------------------------------

	def process(self, qbo_invoice):
		return self.run_in_savepoint(qbo_invoice, lambda: self.apply(qbo_invoice))

	def run_in_savepoint(self, qbo_invoice, fn):
		from quickbooks_connector.api import log_action

		savepoint = "qb_pull_invoice"
		frappe.db.savepoint(savepoint)
		try:
			outcome = fn()
		except Exception as e:
			frappe.db.rollback(save_point=savepoint)
			frappe.clear_messages()
			reason = str(e)[:500]
			self.note("failed", qbo_invoice, reason)
			log_action(
				"QuickBooks Invoice Pull Failed",
				{"qb_id": qbo_invoice.get("Id"), "doc_number": qbo_invoice.get("DocNumber"), "error": reason,
				 "traceback": frappe.get_traceback()},
				status="Failed", entity_type="Invoice", entity_id=qbo_invoice.get("Id"),
			)
			frappe.db.commit()
			return
		frappe.db.commit()
		return outcome

	def apply(self, qbo_invoice):
		qb_id = str(qbo_invoice["Id"])
		linked = linked_sales_invoice(qb_id)
		if linked:
			return self.on_linked(qbo_invoice, linked)
		if is_voided(qbo_invoice):
			self.note("skipped", qbo_invoice, "voided in QuickBooks, not in ERPNext")
			return
		doc_number = qbo_invoice.get("DocNumber")
		if doc_number and frappe.db.exists("Sales Invoice", doc_number):
			self.note("skipped", qbo_invoice, f"DocNumber {doc_number} is an ERPNext invoice", doc_number)
			return
		si = self.build_sales_invoice(qbo_invoice)
		si.insert(ignore_permissions=True)
		si.submit()
		self.after_create(si, qbo_invoice)
		self.note("created", qbo_invoice, "created", si.name)

	def on_linked(self, qbo_invoice, linked):
		"""Invoice already in ERPNext (pulled earlier or pushed by us)."""
		if linked.docstatus == 1 and is_voided(qbo_invoice):
			return self.cancel_linked(linked.name, qbo_invoice, "Voided")
		token = str(qbo_invoice.get("SyncToken"))
		if linked.docstatus != 1 or frappe.db.get_value("Sales Invoice", linked.name, "quickbooks_sync_token") == token:
			self.note("skipped", qbo_invoice, "already in ERPNext", linked.name)
			return
		return self.on_edit(linked.name, qbo_invoice, token)

	def on_edit(self, si_name, qbo_invoice, token):
		"""The QuickBooks invoice changed since our last push / pull."""
		si = frappe.get_doc("Sales Invoice", si_name)
		changes = financial_changes(si, qbo_invoice)
		memo = (qbo_invoice.get("CustomerMemo") or {}).get("value") or qbo_invoice.get("PrivateNote")
		if not changes:
			values = {"quickbooks_sync_token": token, "quickbooks_last_sync": now_datetime()}
			if memo and memo != si.remarks:
				values["remarks"] = memo
			si.db_set(values)
			self.note("updated", qbo_invoice, "edited in QuickBooks (not financial): remarks/token updated", si_name)
			return
		if has_payments(si):
			si.db_set("quickbooks_sync_token", token)
			si.add_comment("Comment", _("Edited in QuickBooks, needs manual amend ({0}). The invoice has payments, "
				"so it was not amended automatically.").format(", ".join(changes)))
			self.note("skipped", qbo_invoice, f"edited in QuickBooks but has payments: needs manual amend ({', '.join(changes)})", si_name)
			return
		self.amend_from_qbo(si, qbo_invoice, changes)

	def amend_from_qbo(self, si, qbo_invoice, changes):
		from quickbooks_connector.api import log_action

		si.flags.from_quickbooks = True
		si.flags.ignore_permissions = True
		si.cancel()
		new = self.build_sales_invoice(qbo_invoice, amended_from=si.name)
		new.insert(ignore_permissions=True)
		new.submit()
		new.add_comment("Comment", _("Amended from {0} because the invoice was edited in QuickBooks ({1}).").format(
			si.name, ", ".join(changes)))
		check_tax_total(new, qbo_invoice)
		log_action("QuickBooks Invoice edited -> ERPNext Sales Invoice amended",
			{"qb_id": qbo_invoice.get("Id"), "cancelled": si.name, "amended": new.name, "changes": changes},
			status="Success", entity_type="Invoice", entity_id=qbo_invoice.get("Id"))
		self.note("updated", qbo_invoice, f"edited in QuickBooks: amended ({', '.join(changes)})", new.name)

	def cancel_linked(self, si_name, qbo_invoice, how):
		"""QuickBooks voided / deleted the invoice: cancel the Sales Invoice
		without pushing anything back (from_quickbooks + pull flag)."""
		from quickbooks_connector.api import log_action

		si = frappe.get_doc("Sales Invoice", si_name)
		si.flags.from_quickbooks = True
		si.flags.ignore_permissions = True
		si.cancel()
		si.db_set({"quickbooks_sync_status": how, "quickbooks_last_sync": now_datetime()})
		si.add_comment("Comment", _("Cancelled because the invoice was {0} in QuickBooks (Id {1}).").format(
			how.lower(), qbo_invoice.get("Id")))
		log_action(f"QuickBooks Invoice {how} -> ERPNext Sales Invoice Cancelled",
			{"qb_id": qbo_invoice.get("Id"), "sales_invoice": si_name}, status="Success",
			entity_type="Invoice", entity_id=qbo_invoice.get("Id"))
		self.note("updated", qbo_invoice, f"{how.lower()} in QuickBooks: cancelled", si_name)

	def after_create(self, si, qbo_invoice):
		from quickbooks_connector.api import log_action

		check_tax_total(si, qbo_invoice)
		log_action(
			"QuickBooks Invoice -> ERPNext Sales Invoice Created",
			{"qb_id": qbo_invoice.get("Id"), "doc_number": qbo_invoice.get("DocNumber"), "sales_invoice": si.name,
			 "grand_total": si.grand_total, "qb_total": qbo_invoice.get("TotalAmt")},
			status="Success", entity_type="Invoice", entity_id=qbo_invoice.get("Id"),
		)

	# -- building the Sales Invoice -------------------------------------------

	def build_sales_invoice(self, qbo_invoice, amended_from=None):
		customer = self.ensure_customer(qbo_invoice["CustomerRef"])
		currency = (qbo_invoice.get("CurrencyRef") or {}).get("value") or frappe.get_cached_value(
			"Company", self.company, "default_currency"
		)
		posting_date = getdate(qbo_invoice.get("TxnDate"))
		due_date = getdate(qbo_invoice.get("DueDate") or qbo_invoice.get("TxnDate"))

		si = frappe.new_doc("Sales Invoice")
		si.flags.from_quickbooks = True
		si.flags.ignore_permissions = True
		si.update({
			"company": self.company,
			"customer": customer,
			"posting_date": posting_date,
			"set_posting_time": 1,
			"due_date": max(due_date, posting_date),
			"currency": currency,
			"conversion_rate": flt(qbo_invoice.get("ExchangeRate")) or 1,
			"selling_price_list": selling_price_list(currency),
			"ignore_pricing_rule": 1,
			"update_stock": 0,
			"disable_rounded_total": 1,
			"remarks": qbo_invoice.get("CustomerMemo", {}).get("value") or qbo_invoice.get("PrivateNote") or None,
			"quickbooks_id": str(qbo_invoice["Id"]),
			"quickbooks_entity": "Invoice",
			"quickbooks_doc_number": qbo_invoice.get("DocNumber"),
			"quickbooks_sync_status": "Synced",
			"quickbooks_last_sync": now_datetime(),
		})
		if si.meta.has_field("quickbooks_sync_token"):
			si.quickbooks_sync_token = str(qbo_invoice.get("SyncToken"))
		if amended_from:
			si.amended_from = amended_from

		income_account = self.settings.get("default_income_account") or frappe.get_cached_value(
			"Company", self.company, "default_income_account"
		)
		for line in qbo_invoice.get("Line", []):
			kind = line.get("DetailType")
			if kind == "SalesItemLineDetail":
				detail = line["SalesItemLineDetail"]
				qty = flt(detail.get("Qty")) or 1
				rate = flt(detail.get("UnitPrice")) if detail.get("UnitPrice") is not None else flt(line.get("Amount")) / qty
				si.append("items", {
					"item_code": self.ensure_item(detail["ItemRef"]),
					"description": line.get("Description") or detail["ItemRef"].get("name"),
					"qty": qty,
					"rate": rate,
					"income_account": income_account,
				})
			elif kind == "DiscountLineDetail":
				si.apply_discount_on = "Net Total"
				si.discount_amount = flt(si.discount_amount) + flt(line.get("Amount"))
		if not si.items:
			frappe.throw(_("QuickBooks invoice {0} has no item lines").format(qbo_invoice.get("Id")))

		for tax_line in (qbo_invoice.get("TxnTaxDetail") or {}).get("TaxLine", []):
			amount = flt(tax_line.get("Amount"))
			if not amount:
				continue
			detail = tax_line.get("TaxLineDetail") or {}
			rate_name, percent = self.tax_rate(detail)
			si.append("taxes", {
				"charge_type": "Actual",
				"account_head": self.ensure_tax_account(rate_name, percent, qbo_invoice),
				"description": f"{rate_name} ({flt(percent)}%)",
				"tax_amount": amount,
			})
		return si

	# -- masters ---------------------------------------------------------------

	def ensure_customer(self, ref):
		from quickbooks_connector.api import create_or_update_customer

		name = frappe.db.get_value("Customer", {"quickbooks_id": ref["value"]})
		if name:
			return name
		name = frappe.db.get_value("Customer", {"customer_name": ref.get("name"), "quickbooks_id": ["is", "not set"]})
		if name:
			frappe.db.set_value("Customer", name, "quickbooks_id", ref["value"], update_modified=False)
			return name
		qbo_customer = self.api.make_request(f"customer/{ref['value']}", params={"minorversion": MINOR_VERSION})["Customer"]
		if create_or_update_customer(qbo_customer) == "error":
			frappe.throw(_("Could not create customer {0} (see Error Log: Customer Processing Error)").format(ref.get("name")))
		name = frappe.db.get_value("Customer", {"quickbooks_id": ref["value"]})
		if not name:
			frappe.throw(_("Customer {0} was not created").format(ref.get("name")))
		return name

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

	# -- tax ---------------------------------------------------------------

	def tax_rate(self, detail):
		ref = detail.get("TaxRateRef") or {}
		rate_id = ref.get("value")
		if rate_id and rate_id not in self._tax_rates:
			rate = self.api.make_request(f"taxrate/{rate_id}", params={"minorversion": MINOR_VERSION}).get("TaxRate", {})
			self._tax_rates[rate_id] = (rate.get("Name") or ref.get("name") or f"Tax rate {rate_id}", rate.get("RateValue"))
		name, value = self._tax_rates.get(rate_id, (ref.get("name") or "Sales tax", None))
		return name, detail.get("TaxPercent") if detail.get("TaxPercent") is not None else value

	def ensure_tax_account(self, rate_name, percent, qbo_invoice):
		state = ((qbo_invoice.get("ShipAddr") or qbo_invoice.get("BillAddr") or {}).get("CountrySubDivisionCode") or "").strip()
		account_name = f"{state} - {rate_name}" if state and not rate_name.upper().startswith(state.upper()) else rate_name
		account_name = account_name[:120]
		existing = frappe.db.get_value("Account", {"company": self.company, "account_name": account_name, "is_group": 0})
		if existing:
			return existing
		parent = self.settings.get("tax_parent_account") or frappe.db.get_value(
			"Account", {"company": self.company, "is_group": 1, "account_name": "Duties and Taxes"}
		)
		if not parent:
			frappe.throw(_("Set 'Parent Group for Pulled Tax Accounts' in Quickbooks Setting"))
		account = frappe.get_doc({
			"doctype": "Account",
			"account_name": account_name,
			"parent_account": parent,
			"company": self.company,
			"account_type": "Tax",
			"tax_rate": flt(percent),
		})
		account.flags.ignore_permissions = True
		account.insert()
		return account.name


# ------------------------------------------------------------------ helpers


def linked_sales_invoice(qb_id):
	"""Submitted (else cancelled) Sales Invoice already linked to this QBO Invoice."""
	for docstatus in (1, 2):
		row = frappe.db.get_value(
			"Sales Invoice",
			# QuickBooks transaction ids share one sequence, so is_return = 0
			# is enough to tell an Invoice id from a CreditMemo id.
			{"quickbooks_id": qb_id, "is_return": 0, "docstatus": docstatus},
			["name", "docstatus"],
			as_dict=True,
			order_by="creation desc",
		)
		if row:
			return row
	return None


def _money(value):
	return round(flt(value), 2)


def financial_changes(si, qbo_invoice):
	"""Names of the financial differences between a Sales Invoice and the
	QuickBooks invoice; empty when only memo / notes / email changed."""
	changes = []
	qbo_lines = sorted(
		(str(l["SalesItemLineDetail"]["ItemRef"]["value"]), _money(l["SalesItemLineDetail"].get("Qty") or 1),
		 _money(l.get("Amount")))
		for l in qbo_invoice.get("Line", []) if l.get("DetailType") == "SalesItemLineDetail"
	)
	item_ids = {r.item_code: frappe.db.get_value("Item", r.item_code, "quickbooks_id") for r in si.items}
	erp_lines = sorted((str(item_ids[r.item_code]), _money(r.qty), _money(r.amount)) for r in si.items)
	if qbo_lines != erp_lines:
		changes.append("lines")
	if abs(_money((qbo_invoice.get("TxnTaxDetail") or {}).get("TotalTax")) - _money(si.total_taxes_and_charges)) > 0.01:
		changes.append("tax")
	if abs(_money(qbo_invoice.get("TotalAmt")) - _money(si.grand_total)) > 0.01:
		changes.append("total")
	currency = (qbo_invoice.get("CurrencyRef") or {}).get("value")
	if currency and currency != si.currency:
		changes.append("currency")
	if qbo_invoice.get("TxnDate") and getdate(qbo_invoice["TxnDate"]) != getdate(si.posting_date):
		changes.append("date")
	if str((qbo_invoice.get("CustomerRef") or {}).get("value")) != str(frappe.db.get_value("Customer", si.customer, "quickbooks_id")):
		changes.append("customer")
	return changes


def has_payments(si):
	if frappe.db.exists("Payment Entry Reference",
		{"reference_doctype": "Sales Invoice", "reference_name": si.name, "docstatus": 1}):
		return True
	return abs(flt(si.outstanding_amount) - flt(si.grand_total)) > 0.01


def selling_price_list(currency):
	name = frappe.db.get_value("Price List", {"selling": 1, "enabled": 1, "currency": currency})
	if name:
		return name
	pl = frappe.get_doc({
		"doctype": "Price List",
		"price_list_name": f"QuickBooks Selling {currency}",
		"currency": currency,
		"selling": 1,
		"enabled": 1,
	})
	pl.insert(ignore_permissions=True)
	return pl.name


def check_tax_total(si, qbo_invoice):
	"""Tax rows must add up to QuickBooks' TotalTax (± 0.01)."""
	qb_total_tax = flt((qbo_invoice.get("TxnTaxDetail") or {}).get("TotalTax"))
	erp_total_tax = flt(si.total_taxes_and_charges)
	if abs(flt(qb_total_tax - erp_total_tax, 2)) > 0.01:
		si.add_comment(
			"Comment",
			_("Tax check: QuickBooks TotalTax is {0} but the tax rows add up to {1}.").format(qb_total_tax, erp_total_tax),
		)
	if abs(flt(flt(qbo_invoice.get("TotalAmt")) - flt(si.grand_total), 2)) > 0.01:
		si.add_comment(
			"Comment",
			_("Total check: QuickBooks total is {0} but ERPNext grand total is {1}.").format(
				qbo_invoice.get("TotalAmt"), si.grand_total),
		)
