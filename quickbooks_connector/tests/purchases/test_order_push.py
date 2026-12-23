# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Purchase Order -> QuickBooks PurchaseOrder (issue #74). QuickBooks is mocked:
the tests check payloads, the status rule, cancel, the hooks and retry. The
database is mocked too; nothing is written."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.core import issues as qb_issues
from quickbooks_connector.purchases import order_hooks as hooks
from quickbooks_connector.purchases import order_push as pop
from quickbooks_connector.tax import totals as qb_totals

M = "quickbooks_connector.purchases.order_push"
H = "quickbooks_connector.purchases.order_hooks"


class FakeAPI:
	"""Records every call. GETs answer from `gets`; POSTs return the payload
	with an Id and SyncToken, or raise the error given for the operation."""

	def __init__(self, gets=None, fail=None):
		self.calls = []
		self.gets = gets or {}
		self.fail = fail or {}
		self.next_id = 1500

	def make_request(self, endpoint, method="GET", data=None, params=None, missing_ok=False, **kw):
		self.calls.append((method, endpoint, data, dict(params or {})))
		if method == "GET":
			found = self.gets.get(endpoint)
			return {"PurchaseOrder": found} if found else {}
		op = (params or {}).get("operation") or "save"
		if op in self.fail:
			raise frappe.ValidationError(self.fail[op])
		self.next_id += 1
		saved = {"POStatus": "Open", **(data or {}), "Id": (data or {}).get("Id") or str(self.next_id), "SyncToken": "3",
			"TotalAmt": 165.0}
		return {"PurchaseOrder": saved}

	def posts(self):
		return [c for c in self.calls if c[0] == "POST"]


class FakePO(frappe._dict):
	"""A Purchase Order stand-in that records comments."""

	@property
	def items(self):
		"""The item rows (a Document attribute, not dict.items)."""
		return self.get("items")

	def add_comment(self, *args, **kwargs):
		self.setdefault("_comments", []).append(args)

	def set(self, key, value):
		self[key] = value


def item(code, qty, rate, **extra):
	"""A Purchase Order Item row."""
	return frappe._dict(item_code=code, item_name=code, description=f"{code} desc", qty=qty, rate=rate,
		amount=qty * rate, net_amount=qty * rate, cost_center=None, **extra)


def make_po(**overrides):
	"""A submitted Purchase Order: 4 pumps at 10 and 1 fountain at 125 (165)."""
	values = dict(name="PUR-ORD-2026-00012", doctype="Purchase Order", docstatus=1, company="US Test Co",
		supplier="Tim Philip Masonry", transaction_date="2026-12-22", schedule_date="2026-12-31", status="To Receive and Bill",
		per_billed=0, per_received=0, currency="USD", conversion_rate=1, grand_total=165, rounded_total=0,
		rounding_adjustment=0, discount_amount=0, taxes=[], terms="<p>Deliver to the <b>back gate</b>.</p>",
		shipping_address=None, amended_from=None, quickbooks_id=None, quickbooks_po_status=None,
		items=[item("PUMP", 4, 10), item("FOUNTAIN", 1, 125)])
	values.update(overrides)
	return FakePO(values)


def map_row(qbo_id="1230", status="Linked"):
	"""An Entity Map row for a PurchaseOrder."""
	return frappe._dict(qbo_entity="PurchaseOrder", qbo_id=qbo_id, status=status, origin="ERPNext", link_role="Main")


class Base(unittest.TestCase):
	def setUp(self):
		"""Mock every ERPNext / QuickBooks dependency the push reaches."""
		self.settings = SimpleNamespace(company="US Test Co", is_connected=1, get=lambda key, default=None: default)
		self.map_rows = {}
		self.bills = []
		self.item_ids = {"PUMP": "11", "FOUNTAIN": None}  # FOUNTAIN can't be bought in QuickBooks: account line
		patches = {
			"settings": mock.patch("quickbooks_connector.core.settings.get_settings", return_value=self.settings),
			"hook_settings": mock.patch(f"{H}.get_settings", return_value=self.settings),
			"deletion": mock.patch("quickbooks_connector.core.cancel._record_qb_deletion"),
			"masters": mock.patch("quickbooks_connector.masters.ensure.ensure_purchase_masters"),
			"account": mock.patch("quickbooks_connector.purchases.bill_lines.get_qb_expense_account_id", return_value="7"),
			"item_id": mock.patch("quickbooks_connector.purchases.bill_lines._purchase_item_id",
				side_effect=lambda row: self.item_ids.get(row.item_code)),
			"classes": mock.patch("quickbooks_connector.masters.classes.state", return_value=frappe._dict(
				classes=False, class_per_line=False, class_per_txn=False, locations=False)),
			"is_us": mock.patch("quickbooks_connector.tax.payloads.is_us", return_value=True),
			"get_value": mock.patch.object(frappe.db, "get_value", side_effect=self.get_value),
			"set_value": mock.patch.object(frappe.db, "set_value"),
			"cached": mock.patch.object(frappe, "get_cached_value", return_value="USD"),
			"for_document": mock.patch("quickbooks_connector.core.entity_map.for_document",
				side_effect=lambda dt, name, role="Main": self.map_rows.get(name)),
			"record": mock.patch("quickbooks_connector.core.entity_map.record"),
			"set_status": mock.patch("quickbooks_connector.core.entity_map.set_status"),
			"bills_of": mock.patch(f"{M}.bills_of", side_effect=lambda name: self.bills),
			"hold": mock.patch("quickbooks_connector.core.push_lock.hold"),
			"log": mock.patch("quickbooks_connector.core.sync_log.log_action"),
			"resolve": mock.patch("quickbooks_connector.core.issues.resolve"),
			"record_failure": mock.patch("quickbooks_connector.core.issues.record_failure"),
			"push_failed": mock.patch("quickbooks_connector.core.issues._push_failed"),
			"registry": mock.patch("quickbooks_connector.core.push_registry.remember_deleted"),
			"remember_pending": mock.patch("quickbooks_connector.core.push_registry.remember_pending", return_value="k"),
			"remember_id": mock.patch("quickbooks_connector.core.push_registry.remember", return_value=True),
			"forget": mock.patch("quickbooks_connector.core.push_registry.forget"),
		}
		self.m = {key: p.start() for key, p in patches.items()}
		for p in patches.values():
			self.addCleanup(p.stop)
		qb_totals.forget_pushed()
		self.addCleanup(qb_totals.forget_pushed)

	def get_value(self, doctype, name=None, fieldname=None, *args, **kwargs):
		"""Supplier and Account lookups of the push."""
		if doctype == "Supplier":
			return "51"
		if doctype == "Account":
			return "Expense Account"
		return None


class TestPayload(Base):
	def test_lines_dates_memo_status_and_note(self):
		self.bills = [frappe._dict(name="ACC-PINV-2026-00301", quickbooks_entity="Bill", quickbooks_id="1240"),
			frappe._dict(name="ACC-PINV-2026-00302", quickbooks_entity=None, quickbooks_id=None)]
		payload = pop.build_payload(make_po(), FakeAPI(), self.settings)
		pump, fountain = payload["Line"]
		self.assertEqual((pump["DetailType"], pump["ItemBasedExpenseLineDetail"]["ItemRef"], pump["ItemBasedExpenseLineDetail"]["Qty"],
			pump["Amount"]), ("ItemBasedExpenseLineDetail", {"value": "11"}, 4, 40))
		self.assertEqual((fountain["DetailType"], fountain["AccountBasedExpenseLineDetail"]["AccountRef"], fountain["Amount"]),
			("AccountBasedExpenseLineDetail", {"value": "7"}, 125))
		self.assertEqual(payload["VendorRef"], {"value": "51"})
		self.assertEqual((payload["TxnDate"], payload["DueDate"], payload["DocNumber"]),
			("2026-12-22", "2026-12-31", "PUR-ORD-2026-00012"))
		self.assertEqual(payload["Memo"], "Deliver to the back gate.")
		self.assertEqual(payload["POStatus"], "Open")
		self.assertEqual(payload["PrivateNote"], "ERPNext PUR-ORD-2026-00012. Billed in ERPNext by ACC-PINV-2026-00301 "
			"(QuickBooks Bill 1240), ACC-PINV-2026-00302 (not in QuickBooks yet).")
		self.assertNotIn("CurrencyRef", payload)
		self.m["masters"].assert_called_once()

	def test_foreign_currency_and_ship_to(self):
		address = frappe._dict(address_line1="1 Broadway", city="Oakland", state="California", pincode="94607",
			country="United States")
		with mock.patch.object(frappe.db, "exists", return_value=True), mock.patch.object(frappe, "get_doc", return_value=address), \
				mock.patch("quickbooks_connector.core.address.subdivision_code", return_value="CA"):
			payload = pop.build_payload(make_po(currency="EUR", conversion_rate=1.1, shipping_address="Gate - Shipping"),
				FakeAPI(), self.settings)
		self.assertEqual((payload["CurrencyRef"], payload["ExchangeRate"]), ({"value": "EUR"}, 1.1))
		self.assertEqual(payload["ShipAddr"], {"Line1": "1 Broadway", "City": "Oakland", "PostalCode": "94607",
			"Country": "United States", "CountrySubDivisionCode": "CA"})

	def test_supplier_not_in_quickbooks_is_a_clear_error(self):
		self.m["get_value"].side_effect = lambda doctype, *a, **k: None
		with self.assertRaisesRegex(frappe.ValidationError, "Supplier Tim Philip Masonry is not in QuickBooks"):
			pop.build_payload(make_po(), FakeAPI(), self.settings)

	def test_lines_follow_the_row_expense_account(self):
		with mock.patch("quickbooks_connector.purchases.bill_lines._row_expense_account_id", return_value="90"), \
				mock.patch("quickbooks_connector.purchases.bill_lines._qbo_item_expense_account", return_value="80"):
			pump, fountain = pop.build_payload(make_po(), FakeAPI(), self.settings)["Line"]
		self.assertEqual((pump["DetailType"], pump["AccountBasedExpenseLineDetail"]["AccountRef"], pump["Description"]),
			("AccountBasedExpenseLineDetail", {"value": "90"}, "PUMP: PUMP desc (4 x 10.00)"))
		self.assertEqual(fountain["AccountBasedExpenseLineDetail"]["AccountRef"], {"value": "90"})

	def test_no_terms_no_memo(self):
		self.assertNotIn("Memo", pop.build_payload(make_po(terms=None), FakeAPI(), self.settings))


class TestStatusRule(unittest.TestCase):
	def test_open_until_fully_billed_or_closed(self):
		self.assertEqual(pop.wanted_status({"status": "To Receive and Bill", "per_billed": 40}), "Open")
		self.assertEqual(pop.wanted_status({"status": "To Receive", "per_billed": 100}), "Closed")
		self.assertEqual(pop.wanted_status({"status": "Completed", "per_billed": 100}), "Closed")
		self.assertEqual(pop.wanted_status({"status": "Closed", "per_billed": 0}), "Closed")
		self.assertEqual(pop.wanted_status({"status": "On Hold", "per_billed": 0}), "Open")


class TestPush(Base):
	def test_create_records_the_link_and_status(self):
		po = make_po()
		api = FakeAPI()
		result = pop.push(po, api=api)
		(_m, endpoint, payload, params), = api.posts()
		self.assertEqual(endpoint, "purchaseorder")
		self.assertNotIn("Id", payload)
		self.assertEqual(result["status"], "synced")
		self.assertEqual((po.quickbooks_id, po.quickbooks_entity, po.quickbooks_po_status, po.quickbooks_sync_status),
			("1501", "PurchaseOrder", "Open", "Synced"))
		self.m["record"].assert_called_once_with("Purchase Order", po.name, "PurchaseOrder", mock.ANY, "Push",
			origin="ERPNext", role="Main")

	def test_second_push_updates_the_same_purchase_order(self):
		self.map_rows["PUR-ORD-2026-00012"] = map_row("1230")
		api = FakeAPI(gets={"purchaseorder/1230": {"Id": "1230", "SyncToken": "2", "POStatus": "Open"}})
		pop.push(make_po(quickbooks_id="1230"), api=api)
		payload = api.posts()[0][2]
		self.assertEqual((payload["Id"], payload["SyncToken"]), ("1230", "2"))

	def test_amendment_updates_the_original_while_it_exists(self):
		self.map_rows["PUR-ORD-2026-00012"] = map_row("1230", status="Cancelled")  # closed on cancel
		api = FakeAPI(gets={"purchaseorder/1230": {"Id": "1230", "SyncToken": "4", "POStatus": "Closed"}})
		pop.push(make_po(name="PUR-ORD-2026-00012-1", amended_from="PUR-ORD-2026-00012"), api=api)
		payload = api.posts()[0][2]
		self.assertEqual((payload["Id"], payload["POStatus"]), ("1230", "Open"))  # re-opened with the new lines

	def test_amendment_creates_a_new_one_when_the_original_was_deleted(self):
		self.map_rows["PUR-ORD-2026-00012"] = map_row("1230", status="Deleted in QuickBooks")
		api = FakeAPI()
		pop.push(make_po(name="PUR-ORD-2026-00012-1", amended_from="PUR-ORD-2026-00012"), api=api)
		self.assertNotIn("Id", api.posts()[0][2])

	def test_other_company_is_skipped(self):
		api = FakeAPI()
		result = pop.push(make_po(company="UK Co"), api=api)
		self.assertEqual(result["status"], "skipped")
		self.assertEqual(api.posts(), [])

	def test_purchase_orders_off_in_quickbooks_gives_a_clear_error(self):
		po = make_po()
		api = FakeAPI(fail={"save": "QuickBooks error 6000: This feature is not available with your subscription (Purchase orders)"})
		with self.assertRaisesRegex(pop.PurchaseOrdersNotAvailable, "Plus or Advanced"):
			pop.push(po, api=api)
		self.assertEqual(po.quickbooks_sync_status, "Error")
		self.m["push_failed"].assert_called_once()

	def test_other_errors_are_kept_as_they_are(self):
		self.assertIsNone(pop.plan_hint("QuickBooks error 6000: Duplicate Document Number Error"))
		self.assertIsNone(pop.plan_hint("QuickBooks error 2020: Required param missing"))
		self.assertTrue(pop.plan_hint("Feature not enabled: PurchaseOrder"))

	def test_total_check_compares_the_purchase_order(self):
		po = make_po(grand_total=165)
		self.assertEqual(qb_totals.expected_total(po, "PurchaseOrder", {}), 165)
		self.assertIn("PurchaseOrder", qb_totals.CHECKED["Purchase Order"])


class TestStatusSync(Base):
	def setUp(self):
		super().setUp()
		self.map_rows["PUR-ORD-2026-00012"] = map_row("1230")

	def run_sync(self, po, current):
		api = FakeAPI(gets={"purchaseorder/1230": current})
		with mock.patch.object(frappe, "get_doc", return_value=po):
			return pop.sync_status(po.name, api=api), api

	def test_fully_billed_closes_it_and_names_the_bills(self):
		self.bills = [frappe._dict(name="ACC-PINV-2026-00301", quickbooks_entity="Bill", quickbooks_id="1240")]
		po = make_po(quickbooks_id="1230", status="To Receive", per_billed=100)
		result, api = self.run_sync(po, {"Id": "1230", "SyncToken": "2", "POStatus": "Open", "PrivateNote": "ERPNext x"})
		payload = api.posts()[0][2]
		self.assertEqual((payload["sparse"], payload["POStatus"], payload["Id"]), (True, "Closed", "1230"))
		self.assertNotIn("Line", payload)
		self.assertIn("ACC-PINV-2026-00301 (QuickBooks Bill 1240)", payload["PrivateNote"])
		self.assertEqual((result["status"], po.quickbooks_po_status), ("synced", "Closed"))

	def test_nothing_sent_when_quickbooks_already_matches(self):
		po = make_po(quickbooks_id="1230")
		result, api = self.run_sync(po, {"Id": "1230", "SyncToken": "2", "POStatus": "Open",
			"PrivateNote": "ERPNext PUR-ORD-2026-00012"})
		self.assertEqual((result["status"], api.posts()), ("unchanged", []))

	def test_reopen_in_erpnext_reopens_in_quickbooks(self):
		po = make_po(quickbooks_id="1230", status="To Receive and Bill", per_billed=0)
		_result, api = self.run_sync(po, {"Id": "1230", "SyncToken": "2", "POStatus": "Closed",
			"PrivateNote": "ERPNext PUR-ORD-2026-00012 Closed in ERPNext."})
		self.assertEqual(api.posts()[0][2]["POStatus"], "Open")


class TestCancel(Base):
	def setUp(self):
		super().setUp()
		self.map_rows["PUR-ORD-2026-00012"] = map_row("1230")
		self.current = {"Id": "1230", "SyncToken": "6", "POStatus": "Open", "TotalAmt": 165, "DocNumber": "PUR-ORD-2026-00012"}

	def test_no_bills_in_quickbooks_deletes_it(self):
		po = make_po(docstatus=2, quickbooks_id="1230", status="Cancelled")
		api = FakeAPI(gets={"purchaseorder/1230": self.current})
		self.assertEqual(pop.remove_from_quickbooks(po, api=api), "deleted")
		(_m, endpoint, data, params), = api.posts()
		self.assertEqual((endpoint, data, params["operation"]), ("purchaseorder", {"Id": "1230", "SyncToken": "6"}, "delete"))
		self.m["set_status"].assert_called_once_with("PurchaseOrder", "1230", "Deleted in QuickBooks")
		self.assertEqual(po.quickbooks_sync_status, "Deleted")

	def test_bills_still_in_quickbooks_close_it(self):
		self.bills = [frappe._dict(name="ACC-PINV-2026-00301", quickbooks_entity="Bill", quickbooks_id="1240")]
		po = make_po(docstatus=2, quickbooks_id="1230", status="Cancelled")
		api = FakeAPI(gets={"purchaseorder/1230": self.current})
		self.assertEqual(pop.remove_from_quickbooks(po, api=api), "closed")
		payload = api.posts()[0][2]
		self.assertEqual((payload["POStatus"], payload["sparse"]), ("Closed", True))
		self.assertTrue(payload["PrivateNote"].endswith("Cancelled in ERPNext."))
		self.m["set_status"].assert_called_once_with("PurchaseOrder", "1230", "Cancelled")

	def test_already_gone_in_quickbooks(self):
		po = make_po(docstatus=2, quickbooks_id="1230")
		self.assertEqual(pop.remove_from_quickbooks(po, api=FakeAPI()), "deleted")
		self.m["set_status"].assert_called_once_with("PurchaseOrder", "1230", "Deleted in QuickBooks")

	def test_failure_opens_a_sync_issue_and_never_raises(self):
		po = make_po(docstatus=2, quickbooks_id="1230")
		api = FakeAPI(gets={"purchaseorder/1230": self.current}, fail={"delete": "QuickBooks error 6000: in use"})
		self.assertIsNone(pop.remove_from_quickbooks(po, api=api))
		self.m["record_failure"].assert_called_once()
		self.assertEqual(self.m["record_failure"].call_args.kwargs["operation"], "Cancel")

	def test_not_in_quickbooks_does_nothing(self):
		self.map_rows.clear()
		api = FakeAPI()
		self.assertIsNone(pop.remove_from_quickbooks(make_po(docstatus=2), api=api))
		self.assertEqual(api.calls, [])


class TestHooks(Base):
	def setUp(self):
		super().setUp()
		for target, attr, value in (("quickbooks_connector.core.push_lock.queue", "queue", None),
				("quickbooks_connector.core.entity_map.rows_for_document", "rows", [])):
			patcher = mock.patch(target, return_value=value)
			setattr(self, attr, patcher.start())
			self.addCleanup(patcher.stop)

	def test_submit_queues_only_when_auto_push_is_on(self):
		hooks.on_purchase_order_submit(make_po())
		self.queue.assert_not_called()
		self.settings.get = lambda key, default=None: 1 if key == "auto_push_purchase_order" else default
		hooks.on_purchase_order_submit(make_po())
		self.queue.assert_called_once_with("Purchase Order", "PUR-ORD-2026-00012", hooks.PUSH_JOB,
			purchase_order="PUR-ORD-2026-00012")

	def test_amendment_of_a_pushed_order_always_goes(self):
		self.rows.return_value = [map_row("1230")]
		hooks.on_purchase_order_submit(make_po(name="PUR-ORD-2026-00012-1", amended_from="PUR-ORD-2026-00012"))
		self.queue.assert_called_once()

	def test_nothing_during_the_pull(self):
		self.settings.get = lambda key, default=None: 1
		with mock.patch.dict(frappe.flags, {"in_quickbooks_pull": True}):
			hooks.on_purchase_order_submit(make_po())
		self.queue.assert_not_called()

	def test_status_change_queues_only_when_quickbooks_should_change(self):
		hooks.on_purchase_order_change(make_po(quickbooks_id="1230", quickbooks_po_status="Open", per_billed=40))
		self.queue.assert_not_called()
		hooks.on_purchase_order_change(make_po(quickbooks_id="1230", quickbooks_po_status="Open", per_billed=100))
		hooks.on_purchase_order_change(make_po(quickbooks_id="1230", quickbooks_po_status="Closed", status="To Receive and Bill"))
		self.assertEqual(self.queue.call_count, 2)
		self.assertEqual(self.queue.call_args.args[:3], ("Purchase Order status", "PUR-ORD-2026-00012", hooks.STATUS_JOB))

	def test_not_in_quickbooks_or_not_submitted_queues_nothing(self):
		hooks.on_purchase_order_change(make_po(per_billed=100))
		hooks.on_purchase_order_change(make_po(docstatus=0, quickbooks_id="1230", per_billed=100))
		self.queue.assert_not_called()

	def test_invoice_pushed_queues_its_orders_in_quickbooks(self):
		pi = frappe._dict(name="ACC-PINV-2026-00301", items=[frappe._dict(purchase_order="PO-A"),
			frappe._dict(purchase_order="PO-B"), frappe._dict(purchase_order="PO-A"), frappe._dict(purchase_order=None)])
		self.m["get_value"].side_effect = lambda doctype, name, field, *a, **k: "1230" if name == "PO-A" else None
		hooks.after_invoice_change(pi)
		self.queue.assert_called_once_with("Purchase Order status", "PO-A", hooks.STATUS_JOB, purchase_order="PO-A")

	def test_bulk_names(self):
		self.assertEqual(hooks.parse_names('["PO-1", "PO-2", "PO-1"]'), ["PO-1", "PO-2"])
		self.assertEqual(hooks.parse_names("PO-1"), ["PO-1"])
		self.assertEqual(hooks.parse_names(None), [])


class TestRetry(Base):
	def test_status_issue_retries_the_status_and_resolves(self):
		issue = frappe._dict(reference_doctype="Purchase Order", reference_name="PUR-ORD-2026-00012", operation="status")
		with mock.patch.object(frappe, "get_doc", return_value=make_po(quickbooks_id="1230")), \
				mock.patch(f"{M}.sync_status") as sync, mock.patch(f"{M}.push") as push:
			qb_issues._retry_push(issue)
		sync.assert_called_once_with("PUR-ORD-2026-00012")
		push.assert_not_called()
		self.m["resolve"].assert_called_once_with("Push", reference_doctype="Purchase Order",
			reference_name="PUR-ORD-2026-00012")

	def test_push_issue_pushes_again(self):
		issue = frappe._dict(reference_doctype="Purchase Order", reference_name="PUR-ORD-2026-00012", operation="push")
		with mock.patch.object(frappe, "get_doc", return_value=make_po()), mock.patch(f"{M}.push") as push:
			qb_issues._retry_push(issue)
		push.assert_called_once_with("PUR-ORD-2026-00012")

	def test_cancelled_order_is_removed_again(self):
		issue = frappe._dict(reference_doctype="Purchase Order", reference_name="PUR-ORD-2026-00012", operation="Cancel")
		po = make_po(docstatus=2)
		with mock.patch.object(frappe, "get_doc", return_value=po), mock.patch(f"{M}.remove_from_quickbooks") as remove:
			qb_issues._retry_push(issue)
		remove.assert_called_once_with(po)
