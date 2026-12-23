"""QuickBooks payment link changes -> ERPNext reconcile / unreconcile, no amend.

Real ERPNext documents (rolled back after each test); QuickBooks is never
called: any HTTP call fails the test.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.utils import flt, today

from quickbooks_connector.payments import pull as qb_payments

CO = "US Test Co"


def _customer():
	"""
	A throwaway customer.

	Returns:
		str: Customer name.
	"""
	return frappe.get_doc({
		"doctype": "Customer", "customer_name": f"Relink Test {frappe.generate_hash(length=6)}",
		"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
		"territory": frappe.db.get_value("Territory", {"is_group": 0}, "name") or "All Territories",
	}).insert(ignore_permissions=True).name


def _item():
	"""
	A non-stock service item.

	Returns:
		str: Item code.
	"""
	code = "RELINK-TEST-ITEM"
	if not frappe.db.exists("Item", code):
		frappe.get_doc({"doctype": "Item", "item_code": code, "item_name": code, "is_stock_item": 0, "stock_uom": "Nos",
			"item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name")}).insert(ignore_permissions=True)
	return code


def _invoice(customer, item, rate, qb_id):
	"""
	A submitted Sales Invoice with a QuickBooks id.

	Parameters:
		customer (str, required): Customer.
		item (str, required): Item code.
		rate (float, required): Amount.
		qb_id (str, required): QuickBooks Invoice id to set.

	Returns:
		Document: The Sales Invoice.
	"""
	si = frappe.new_doc("Sales Invoice")
	si.update({"company": CO, "customer": customer, "posting_date": today(), "due_date": today(), "set_posting_time": 1})
	si.append("items", {"item_code": item, "qty": 1, "rate": rate})
	si.set_missing_values()
	si.insert(ignore_permissions=True)
	si.submit()
	si.db_set("quickbooks_id", qb_id)
	return si


def _payment(customer, amount, refs, qb_id, deduction=0):
	"""
	A submitted Receive Payment Entry with a QuickBooks Payment id.

	Parameters:
		customer (str, required): Customer.
		amount (float, required): Paid amount.
		refs (list, required): (Sales Invoice, amount) pairs.
		qb_id (str, required): QuickBooks Payment id to set.
		deduction (float, optional): Write-off deduction amount.

	Returns:
		Document: The Payment Entry.
	"""
	from erpnext.accounts.party import get_party_account

	pe = frappe.new_doc("Payment Entry")
	pe.update({"company": CO, "payment_type": "Receive", "party_type": "Customer", "party": customer,
		"posting_date": today(), "reference_no": "RELINK", "reference_date": today(),
		"paid_from": get_party_account("Customer", customer, CO), "paid_to": "Checking - UTC",
		"paid_amount": amount, "received_amount": amount, "source_exchange_rate": 1, "target_exchange_rate": 1,
		"quickbooks_payment_id": qb_id})
	for name, alloc in refs:
		pe.append("references", {"reference_doctype": "Sales Invoice", "reference_name": name, "allocated_amount": alloc})
	if deduction:
		pe.append("deductions", {"account": "Write Off - UTC", "amount": deduction,
			"cost_center": frappe.get_cached_value("Company", CO, "cost_center")})
	pe.setup_party_account_field()
	pe.set_missing_values()
	pe.set_missing_ref_details()
	pe.set_amounts()
	pe.insert(ignore_permissions=True)
	pe.submit()
	return pe


def _record(qb_id, total, lines, journal=None):
	"""
	A QuickBooks Payment record.

	Parameters:
		qb_id (str, required): Payment id.
		total (float, required): TotalAmt.
		lines (list, required): (Invoice id, amount) pairs.
		journal (tuple, optional): (JournalEntry id, amount) credit line.

	Returns:
		dict: The record.
	"""
	rows = [{"Amount": a, "LinkedTxn": [{"TxnId": i, "TxnType": "Invoice"}]} for i, a in lines]
	if journal:
		rows.append({"Amount": journal[1], "LinkedTxn": [{"TxnId": journal[0], "TxnType": "JournalEntry"}]})
	return {"Id": qb_id, "SyncToken": "9", "TotalAmt": total, "TxnDate": today(), "CustomerRef": {"value": "1"}, "Line": rows,
		"PaymentRefNum": "RELINK", "DepositToAccountRef": {"value": "35", "name": "Checking"}}


class TestPaymentRelink(unittest.TestCase):
	def setUp(self):
		if not frappe.db.exists("Company", CO):
			self.skipTest(f"needs company {CO}")
		frappe.flags.in_quickbooks_pull = True
		self.qbo = mock.patch("quickbooks_connector.core.client.QuickBooksAPI.make_request",
			side_effect=AssertionError("QuickBooks called"))
		self.http = mock.patch("requests.request", side_effect=AssertionError("HTTP called"))
		self.log = mock.patch("quickbooks_connector.core.sync_log.log_action")
		self.qbo.start()
		self.http.start()
		self.log.start()
		self.customer, self.item = _customer(), _item()
		tag = frappe.generate_hash(length=8)
		self.ids = (f"r1{tag}", f"r2{tag}", f"p{tag}")
		self.si1 = _invoice(self.customer, self.item, 50, self.ids[0])
		self.si2 = _invoice(self.customer, self.item, 50, self.ids[1])
		links = [frappe._dict(erpnext_account="Checking - UTC", qbo_account_id="35"),
			frappe._dict(erpnext_account="Cash - UTC", qbo_account_id="4")]
		self.ctx = SimpleNamespace(company=CO, note=mock.Mock(), ensure_party=lambda spec, ref: self.customer,
			settings=frappe._dict(account_links=links, company=CO), api=mock.Mock())

	def tearDown(self):
		self.qbo.stop()
		self.http.stop()
		self.log.stop()
		frappe.flags.in_quickbooks_pull = False
		frappe.db.rollback()

	def _apply(self, total, lines, journal=None, **changes):
		record = {**_record(self.ids[2], total, lines, journal), **changes}
		with mock.patch("quickbooks_connector.core.entity_map.is_own_push", return_value=False):
			qb_payments.apply_payment(self.ctx, "Payment", record)

	def _amendment(self, pe):
		name = frappe.db.get_value("Payment Entry", {"amended_from": pe.name, "docstatus": 1})
		self.assertTrue(name, "no amendment")
		self.assertEqual(frappe.db.get_value("Payment Entry", pe.name, "docstatus"), 2)
		return frappe.get_doc("Payment Entry", name)

	def test_unchanged_payment_is_skipped(self):
		pe = _payment(self.customer, 50, [(self.si1.name, 50)], self.ids[2])
		self._apply(50, [(self.ids[0], 50)])
		self.assertEqual(frappe.db.get_value("Payment Entry", pe.name, "docstatus"), 1)
		self.assertEqual(self.ctx.note.call_args[0][0], "skipped")

	def test_deposit_account_change_amends(self):
		pe = _payment(self.customer, 50, [(self.si1.name, 50)], self.ids[2])
		self._apply(50, [(self.ids[0], 50)], DepositToAccountRef={"value": "4", "name": "Undeposited Funds"})
		new = self._amendment(pe)
		self.assertEqual((new.paid_to, new.paid_amount, self._refs(new.name)), ("Cash - UTC", 50, {self.si1.name: 50}))
		self.assertIn("paid_to", self.ctx.note.call_args[0][3])

	def test_date_and_reference_change_amends(self):
		from frappe.utils import add_days

		pe = _payment(self.customer, 50, [(self.si1.name, 50)], self.ids[2])
		day = add_days(today(), -1)
		self._apply(50, [(self.ids[0], 50)], TxnDate=day, PaymentRefNum="CHQ-77")
		new = self._amendment(pe)
		self.assertEqual((str(new.posting_date), new.reference_no, new.paid_to), (str(day), "CHQ-77", "Checking - UTC"))

	def test_amount_and_account_change_together(self):
		pe = _payment(self.customer, 50, [(self.si1.name, 50)], self.ids[2])
		self._apply(40, [(self.ids[0], 40)], DepositToAccountRef={"value": "4"})
		new = self._amendment(pe)
		self.assertEqual((new.paid_to, new.paid_amount, new.received_amount), ("Cash - UTC", 40, 40))

	def _refs(self, name):
		return {r.reference_name: flt(r.allocated_amount) for r in frappe.get_doc("Payment Entry", name).references}

	def test_link_moved_to_another_invoice_without_amend(self):
		pe = _payment(self.customer, 50, [(self.si1.name, 50)], self.ids[2])
		self._apply(50, [(self.ids[1], 50)])
		self.assertEqual(frappe.db.get_value("Payment Entry", pe.name, "docstatus"), 1)
		self.assertFalse(frappe.db.exists("Payment Entry", {"amended_from": pe.name}))
		self.assertEqual(self._refs(pe.name), {self.si2.name: 50})
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", self.si1.name, "outstanding_amount")), 50)
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", self.si2.name, "outstanding_amount")), 0)
		self.assertEqual(self.ctx.note.call_args.args[0], "updated")

	def test_link_added_from_unapplied_amount(self):
		pe = _payment(self.customer, 50, [(self.si1.name, 30)], self.ids[2])
		self._apply(50, [(self.ids[0], 30), (self.ids[1], 20)])
		self.assertFalse(frappe.db.exists("Payment Entry", {"amended_from": pe.name}))
		self.assertEqual(self._refs(pe.name), {self.si1.name: 30, self.si2.name: 20})
		self.assertEqual(flt(frappe.db.get_value("Payment Entry", pe.name, "unallocated_amount")), 0)

	def test_link_removed_leaves_payment_unapplied(self):
		pe = _payment(self.customer, 50, [(self.si1.name, 50)], self.ids[2])
		self._apply(50, [])
		self.assertFalse(frappe.db.exists("Payment Entry", {"amended_from": pe.name}))
		self.assertEqual(self._refs(pe.name), {})
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", self.si1.name, "outstanding_amount")), 50)

	def test_amount_change_still_amends(self):
		pe = _payment(self.customer, 50, [(self.si1.name, 50)], self.ids[2])
		self._apply(40, [(self.ids[0], 40)])
		self.assertEqual(frappe.db.get_value("Payment Entry", pe.name, "docstatus"), 2)
		self.assertTrue(frappe.db.exists("Payment Entry", {"amended_from": pe.name, "docstatus": 1}))

	def test_own_deduction_journal_line_counts_as_allocation(self):
		pe = _payment(self.customer, 95, [(self.si1.name, 50)], self.ids[2], deduction=5)
		jid = f"j{self.ids[2]}"
		frappe.get_doc({"doctype": "QuickBooks Entity Map", "reference_doctype": "Payment Entry", "reference_name": pe.name,
			"qbo_entity": "JournalEntry", "qbo_id": jid, "link_role": "Deduction", "status": "Linked", "origin": "ERPNext"}).insert(ignore_permissions=True)
		self._apply(95, [(self.ids[0], 50), (self.ids[1], 50)], journal=(jid, 5))
		self.assertFalse(frappe.db.exists("Payment Entry", {"amended_from": pe.name}))
		self.assertEqual(self._refs(pe.name), {self.si1.name: 50, self.si2.name: 50})
		self.assertEqual(flt(frappe.db.get_value("Payment Entry", pe.name, "unallocated_amount")), 0)

	def test_zero_payment_applying_deduction_journals_allocates_the_payment_entries(self):
		pe = _payment(self.customer, 45, [(self.si1.name, 45)], self.ids[2], deduction=5)
		jid = f"j{self.ids[2]}"
		frappe.get_doc({"doctype": "QuickBooks Entity Map", "reference_doctype": "Payment Entry", "reference_name": pe.name,
			"qbo_entity": "JournalEntry", "qbo_id": jid, "link_role": "Deduction", "status": "Linked", "origin": "ERPNext"}).insert(ignore_permissions=True)
		self.assertEqual(flt(frappe.db.get_value("Payment Entry", pe.name, "unallocated_amount")), 5)
		record = _record(f"z{self.ids[2]}", 0, [(self.ids[1], 5)], journal=(jid, 5))
		with mock.patch("quickbooks_connector.core.entity_map.is_own_push", return_value=False):
			qb_payments.apply_payment(self.ctx, "Payment", record)
			self.assertEqual(self._refs(pe.name), {self.si1.name: 45, self.si2.name: 5})
			self.assertEqual(flt(frappe.db.get_value("Sales Invoice", self.si2.name, "outstanding_amount")), 45)
			qb_payments.apply_payment(self.ctx, "Payment", record)  # pulled again: no second allocation
		self.assertEqual(self._refs(pe.name), {self.si1.name: 45, self.si2.name: 5})
		self.assertEqual(self.ctx.note.call_args.args[0], "skipped")

	def test_own_payment_pulled_again_keeps_the_journal_credit_allocation(self):
		pe = _payment(self.customer, 45, [(self.si1.name, 45)], self.ids[2], deduction=5)
		jid = f"j{self.ids[2]}"
		frappe.get_doc({"doctype": "QuickBooks Entity Map", "reference_doctype": "Payment Entry", "reference_name": pe.name,
			"qbo_entity": "JournalEntry", "qbo_id": jid, "link_role": "Deduction", "status": "Linked", "origin": "ERPNext"}).insert(ignore_permissions=True)
		with mock.patch("quickbooks_connector.core.entity_map.is_own_push", return_value=False):
			qb_payments.apply_payment(self.ctx, "Payment", _record(f"z{self.ids[2]}", 0, [(self.ids[1], 5)], journal=(jid, 5)))
			qb_payments.apply_payment(self.ctx, "Payment", _record(self.ids[2], 45, [(self.ids[0], 45)]))
		self.assertEqual(self._refs(pe.name), {self.si1.name: 45, self.si2.name: 5})
		self.assertEqual(self.ctx.note.call_args.args[0], "skipped")
