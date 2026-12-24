# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""PullContext: one pull run. It applies each record in its own savepoint:
create, skip, amend after an edit, or cancel. Building the ERPNext
document is in pull.builder, the masters it needs in pull.lookups."""

import frappe
from frappe import _
from frappe.utils import add_to_date, flt, now_datetime

from quickbooks_connector.sales import refund_receipts as qb_refund_receipts
from quickbooks_connector.sales import sales_receipt_pull as qb_sales_receipts
from quickbooks_connector.masters import classes as qb_classes
from quickbooks_connector.pull import builder as pull_builder
from quickbooks_connector.pull import documents as pull_docs
from quickbooks_connector.pull import edits as pull_edits
from quickbooks_connector.pull import fetch as pull_fetch
from quickbooks_connector.pull import lookups as pull_lookups
from quickbooks_connector.pull import specs as pull_specs
from quickbooks_connector.core.constants import MINOR_VERSION


class PullContext(pull_builder.PullBuilder, pull_lookups.PullLookups):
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
		from quickbooks_connector.core.entity_map import ENTITY_DOCTYPE

		spec = pull_specs.SPECS.get(entity) or frappe._dict(doctype=doctype or ENTITY_DOCTYPE.get(entity))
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
					times.append(pull_fetch.from_qbo_datetime(row["last_updated"]))
				except ValueError:
					pass
		if not times:
			return started
		return min(started, add_to_date(min(times), seconds=-1))

	def process(self, entity, record):
		outcome = self.run_in_savepoint(entity, record, lambda: self.apply(entity, record))
		if entity in pull_specs.DOCUMENT_ENTITIES:
			self.pull_linked_payments(record)
		return outcome

	def pull_linked_payments(self, record):
		"""Payments / bill payments QuickBooks links to this document, whatever
		their date: a payment older than the pull window (or recorded before
		the document reached ERPNext) would otherwise never arrive. One that
		is already right in ERPNext is skipped as unchanged."""
		seen = set()
		for txn in record.get("LinkedTxn") or []:
			entity = pull_specs.LINKED_PAYMENT_TYPES.get(txn.get("TxnType"))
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
		from quickbooks_connector.core import issues as qb_issues
		from quickbooks_connector.core.sync_log import log_action

		from quickbooks_connector.core import push_lock as qb_push_lock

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
		from quickbooks_connector.core import issues as qb_issues

		self._partial.add((spec.entity, str(record.get("Id"))))
		qb_issues.record_failure("Pull", message, entity=spec.entity, qbo_id=record.get("Id"),
			doc_number=record.get("DocNumber"), reference_doctype=spec.doctype, reference_name=doc_name,
			operation="Update", status="Partial", error_type=error_type)

	def apply(self, entity, record):
		from quickbooks_connector.pull import deleted as qb_deleted

		# a document made in ERPNext and voided in QuickBooks follows the "deleted or voided" setting
		if qb_deleted.handle_void(self, entity, record, savepoint=False):
			return
		if entity in pull_specs.BANK_ENTITIES:
			return frappe.get_attr(pull_specs.BANK_ENTITIES[entity])(self, record)
		if entity == "Purchase":
			from quickbooks_connector.purchases import expense_pull as qb_expenses

			return qb_expenses.apply_purchase(self, record)
		if entity == "JournalEntry":
			from quickbooks_connector.journals import pull as qb_journal_pull

			return qb_journal_pull.apply_journal(self, record)
		if entity in pull_specs.PAYMENT_ENTITIES:
			from quickbooks_connector.payments import pull as qb_payments

			return qb_payments.apply_payment(self, entity, record)
		spec = pull_specs.SPECS[entity]
		linked = pull_docs.linked_doc(spec, str(record["Id"]))
		if linked:
			return self.on_linked(spec, record, linked)
		if entity in pull_specs.VOIDABLE_ENTITIES and pull_fetch.is_voided(record):
			self.note("skipped", entity, record, "voided in QuickBooks, not in ERPNext")
			return
		doc_number = record.get("DocNumber")
		if doc_number and frappe.db.exists(spec.doctype, doc_number) and not pull_fetch.number_reused(spec, doc_number, record):
			self.note("skipped", entity, record, f"number {doc_number} is an ERPNext document", doc_number)
			return
		doc = self.build(spec, record)
		doc.insert(ignore_permissions=True)
		doc.submit()
		self.after_create(spec, doc, record)
		self.note("created", entity, record, "created", doc.name)

	def on_linked(self, spec, record, linked):
		"""Record already in ERPNext (pulled earlier or pushed by us)."""
		if spec.entity in pull_specs.VOIDABLE_ENTITIES and linked.docstatus == 1 and pull_fetch.is_voided(record):
			return self.cancel_linked(spec, linked.name, record, "Voided")
		token = str(record.get("SyncToken"))
		stored = frappe.db.get_value(spec.doctype, linked.name, "quickbooks_sync_token")
		if linked.docstatus == 1 and stored == token and pull_docs.awaiting_manual_amend(spec.doctype, linked.name):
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
		changes = pull_edits.financial_changes(doc, record, spec) + qb_classes.changes(doc, record, self)
		memo = (record.get("CustomerMemo") or {}).get("value") or record.get("PrivateNote") or record.get("Memo")
		if not changes:
			values = {"quickbooks_sync_token": token, "quickbooks_last_sync": now_datetime()}
			if memo and memo != doc.get("remarks"):
				values["remarks"] = memo
			doc.db_set(values)
			from quickbooks_connector.core import entity_map as qb_entity_map

			qb_entity_map.record(spec.doctype, name, spec.entity, record, "Pull")
			self.note("updated", spec.entity, record, "edited in QuickBooks (not financial): remarks/token updated", name)
			return
		if spec.entity in qb_sales_receipts.POS_ENTITIES:  # paid in the invoice itself: no Payment Entry to move
			return self.amend_from_qbo(spec, doc, record, changes)
		if spec.entity in qb_refund_receipts.REFUND_ENTITIES:  # its refund payment is made again, not moved
			return qb_refund_receipts.amend(self, spec, doc, record, changes)
		if pull_docs.has_payments(doc) and self._only_paid_by_payment_entries(doc):
			return self.amend_with_payments(spec, doc, record, changes)
		if pull_docs.has_payments(doc):
			doc.db_set("quickbooks_sync_token", token)
			if not pull_docs.awaiting_manual_amend(spec.doctype, name):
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
		from quickbooks_connector.payments import pull as qb_payments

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
		from quickbooks_connector.core import entity_map as qb_entity_map
		from quickbooks_connector.payments import pull as qb_payments
		from quickbooks_connector.core.sync_log import log_action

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
		mismatch = pull_edits.check_totals(new, record)
		if mismatch:
			self.partial(spec, record, new.name, mismatch, "Total Mismatch")
		log_action(f"QuickBooks {spec.entity} edited -> ERPNext {spec.doctype} amended with payments",
			{"qb_id": record.get("Id"), "cancelled": doc.name, "amended": new.name, "changes": changes,
			 "payments": [(p.amended_from, p.name, [(r.reference_name, r.allocated_amount) for r in p.references]) for p in moved]},
			status="Success", entity_type=spec.entity, entity_id=record.get("Id"))
		self.note("updated", spec.entity, record,
			f"edited in QuickBooks: amended with {len(moved)} payment(s) moved ({', '.join(changes)})", new.name)

	def amend_from_qbo(self, spec, doc, record, changes):
		from quickbooks_connector.core.sync_log import log_action

		doc.flags.from_quickbooks = True
		doc.flags.ignore_permissions = True
		doc.cancel()
		new = self.build(spec, record, amended_from=doc.name)
		new.insert(ignore_permissions=True)
		new.submit()
		from quickbooks_connector.core import entity_map as qb_entity_map

		qb_entity_map.record(spec.doctype, new.name, spec.entity, record, "Pull")
		new.add_comment("Comment", _("Amended from {0} because the {1} was edited in QuickBooks ({2}).").format(
			doc.name, spec.label, ", ".join(changes)))
		mismatch = pull_edits.check_totals(new, record)
		if mismatch:
			self.partial(spec, record, new.name, mismatch, "Total Mismatch")
		log_action(f"QuickBooks {spec.entity} edited -> ERPNext {spec.doctype} amended",
			{"qb_id": record.get("Id"), "cancelled": doc.name, "amended": new.name, "changes": changes},
			status="Success", entity_type=spec.entity, entity_id=record.get("Id"))
		self.note("updated", spec.entity, record, f"edited in QuickBooks: amended ({', '.join(changes)})", new.name)

	def cancel_linked(self, spec, name, record, how):
		"""QuickBooks voided / deleted the record: cancel the ERPNext document
		without pushing anything back (from_quickbooks + pull flag)."""
		from quickbooks_connector.core.sync_log import log_action

		from quickbooks_connector.payments import pull as qb_payments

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
		from quickbooks_connector.core import entity_map as qb_entity_map

		qb_entity_map.record(spec.doctype, name, spec.entity, record, "Pull",
			status="Deleted in QuickBooks" if how == "Deleted" else "Cancelled")
		doc.add_comment("Comment", _("Cancelled because the {0} was {1} in QuickBooks (Id {2}).").format(
			spec.label, how.lower(), record.get("Id")))
		log_action(f"QuickBooks {spec.entity} {how} -> ERPNext {spec.doctype} Cancelled",
			{"qb_id": record.get("Id"), "document": name}, status="Success",
			entity_type=spec.entity, entity_id=record.get("Id"))
		self.note("updated", spec.entity, record, f"{how.lower()} in QuickBooks: cancelled", name)

	def after_create(self, spec, doc, record):
		from quickbooks_connector.core import entity_map as qb_entity_map
		from quickbooks_connector.core.sync_log import log_action

		qb_entity_map.record(spec.doctype, doc.name, spec.entity, record, "Pull", origin="QuickBooks")
		if spec.entity in qb_refund_receipts.REFUND_ENTITIES:
			qb_refund_receipts.make_refund_payment(self, doc, record)
		mismatch = pull_edits.check_totals(doc, record)
		if mismatch:
			self.partial(spec, record, doc.name, mismatch, "Total Mismatch")
		log_action(
			f"QuickBooks {spec.entity} -> ERPNext {spec.doctype} Created",
			{"qb_id": record.get("Id"), "doc_number": record.get("DocNumber"), "document": doc.name,
			 "grand_total": doc.grand_total, "qb_total": record.get("TotalAmt")},
			status="Success", entity_type=spec.entity, entity_id=record.get("Id"),
		)
