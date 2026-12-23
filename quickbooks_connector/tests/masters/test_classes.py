# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""QuickBooks classes and locations (qb_classes). QuickBooks is a fake;
cost centers, locations and Entity Map rows are written to the test company
"US Test Co" and rolled back after each test."""

import copy
import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.masters import classes as qc
from quickbooks_connector.core import entity_map as qb_entity_map
from quickbooks_connector.tests.fixtures import TEST_ABBR, TEST_COMPANY

PER_LINE = {"ClassTrackingPerTxnLine": True, "ClassTrackingPerTxn": False, "TrackDepartments": True}
PER_TXN = {"ClassTrackingPerTxnLine": False, "ClassTrackingPerTxn": True, "TrackDepartments": True}
NO_TRACKING = {"ClassTrackingPerTxnLine": False, "ClassTrackingPerTxn": False, "TrackDepartments": False}
ON = frappe._dict(sync_classes=1, sync_locations=1, company=TEST_COMPANY)
OFF_SETTINGS = frappe._dict(sync_classes=0, sync_locations=0, company=TEST_COMPANY)


class FakeApi:
	"""Preferences, Class / Department queries, reads and creates."""

	def __init__(self, prefs=PER_LINE, classes=(), departments=()):
		self.prefs = dict(prefs)
		self.rows = {"Class": [dict(r) for r in classes], "Department": [dict(r) for r in departments]}
		self.calls = []
		self.next_id = 500

	def make_request(self, endpoint, method="GET", data=None, params=None, **kwargs):
		"""Answer like QuickBooks for the endpoints qb_classes uses."""
		self.calls.append((method, endpoint, copy.deepcopy(data)))
		if endpoint == "preferences":
			return {"Preferences": {"AccountingInfoPrefs": self.prefs}}
		if endpoint == "query":
			query = params["query"]
			entity = query.split(" FROM ")[1].split()[0]
			name = query.split("Name = '")[1].rstrip("'")
			return {"QueryResponse": {entity: [r for r in self.rows[entity] if r["Name"] == name]}}
		entity = {"class": "Class", "department": "Department"}[endpoint.split("/")[0]]
		if method == "POST":
			self.next_id += 1
			record = {"Id": str(self.next_id), "SyncToken": "0", **data}
			self.rows[entity].append(record)
			return {entity: record}
		qbo_id = endpoint.split("/")[1]
		return {entity: next(r for r in self.rows[entity] if r["Id"] == qbo_id)}

	def posts(self):
		"""(endpoint, body) of every POST."""
		return [(e, d) for m, e, d in self.calls if m == "POST"]


def cc(name):
	"""Cost center name with the test company's abbreviation."""
	return f"{name} - {TEST_ABBR}"


def make_cost_center(name, is_group=0):
	"""A cost center under the test company's root."""
	root = frappe.db.get_value("Cost Center", {"company": TEST_COMPANY, "is_group": 1}, order_by="lft asc")
	doc = frappe.get_doc({"doctype": "Cost Center", "cost_center_name": name, "parent_cost_center": root,
		"company": TEST_COMPANY, "is_group": is_group})
	doc.insert(ignore_permissions=True)
	return doc.name


def make_location(name, qbo_id=None):
	"""A QuickBooks Location."""
	doc = frappe.get_doc({"doctype": qc.LOCATION_DOCTYPE, "location_name": name, "quickbooks_id": qbo_id})
	doc.insert(ignore_permissions=True)
	return doc.name


def row(**values):
	"""An ERPNext child row with .get."""
	return frappe._dict(values)


def sales_line(amount=100):
	"""A pushed Invoice line."""
	return {"DetailType": "SalesItemLineDetail", "Amount": amount, "SalesItemLineDetail": {"ItemRef": {"value": "4"}}}


def expense_line(amount=50):
	"""A pushed Bill line."""
	return {"DetailType": "AccountBasedExpenseLineDetail", "Amount": amount,
		"AccountBasedExpenseLineDetail": {"AccountRef": {"value": "7"}}}


def journal_line(amount=10):
	"""A pushed JournalEntry line."""
	return {"DetailType": "JournalEntryLineDetail", "Amount": amount,
		"JournalEntryLineDetail": {"PostingType": "Debit", "AccountRef": {"value": "7"}}}


class ClassesBase(unittest.TestCase):
	def setUp(self):
		frappe.cache().delete_value(qc.PREFS_CACHE_KEY)
		self.addCleanup(frappe.cache().delete_value, qc.PREFS_CACHE_KEY)

	def tearDown(self):
		frappe.db.rollback()

	def st(self, api, settings=ON):
		"""state() against a fake QuickBooks."""
		return qc.state(settings, api)


class TestSettingOff(ClassesBase):
	"""Both settings off: nothing changes and QuickBooks is not asked."""

	def test_state_is_off_without_asking_quickbooks(self):
		api = FakeApi()
		self.assertEqual(qc.state(OFF_SETTINGS, api), qc.OFF)
		self.assertEqual(api.calls, [])

	def test_payload_and_lines_are_untouched(self):
		api = FakeApi()
		st = qc.state(OFF_SETTINGS, api)
		east = make_cost_center("QBT East")
		lines = [sales_line(), expense_line(), journal_line()]
		before = copy.deepcopy(lines)
		for line in lines:
			qc.add_line_class(line, row(cost_center=east, quickbooks_location="X"), api, st)
		payload = {"Line": lines}
		qc.apply_header(payload, frappe._dict(cost_center=east, quickbooks_location="X"), "Invoice", api, st)
		self.assertEqual(payload, {"Line": before})
		self.assertEqual(api.calls, [])

	def test_pull_is_untouched(self):
		ctx = SimpleNamespace(settings=OFF_SETTINGS, api=FakeApi(), company=TEST_COMPANY)
		doc = mock.Mock()
		record = {"ClassRef": {"value": "77"}, "DepartmentRef": {"value": "9"}, "Line": [sales_line()]}
		self.assertIs(qc.apply_to_pulled(doc, record, ctx), doc)
		doc.set.assert_not_called()
		self.assertEqual(qc.apply_to_journal_row({"account": "A"}, {"ClassRef": {"value": "77"}}, ctx), {"account": "A"})
		self.assertEqual(qc.changes(doc, record, ctx), [])
		self.assertIsNone(qc.header_location(record, ctx))
		self.assertEqual(ctx.api.calls, [])

	def test_test_doubles_count_as_off(self):
		self.assertEqual(qc.wanted(mock.MagicMock()), (False, False))
		self.assertEqual(qc.wanted(SimpleNamespace()), (False, False))
		self.assertEqual(qc.ctx_state(SimpleNamespace(company="C")), qc.OFF)


class TestState(ClassesBase):
	def test_class_per_line(self):
		st = self.st(FakeApi(PER_LINE))
		self.assertTrue(st.classes and st.class_per_line and st.locations)
		self.assertFalse(st.class_per_txn)

	def test_class_per_transaction(self):
		st = self.st(FakeApi(PER_TXN))
		self.assertTrue(st.classes and st.class_per_txn)
		self.assertFalse(st.class_per_line)

	def test_tracking_turned_off_later_skips_silently(self):
		st = self.st(FakeApi(NO_TRACKING))
		self.assertEqual((st.classes, st.locations), (False, False))

	def test_only_the_settings_that_are_on(self):
		st = self.st(FakeApi(PER_LINE), frappe._dict(sync_classes=1, sync_locations=0))
		self.assertTrue(st.classes)
		self.assertFalse(st.locations)

	def test_preferences_are_cached(self):
		api = FakeApi(PER_LINE)
		self.st(api)
		self.st(api)
		self.assertEqual([c[1] for c in api.calls], ["preferences"])


class SettingsDoc(frappe._dict):
	"""Quickbooks Setting being saved, with its values before the save."""

	def __init__(self, before=None, **values):
		super().__init__(values)
		self["_before"] = before

	def get_doc_before_save(self):
		"""The values before the save."""
		return self["_before"]


class TestValidateSettings(ClassesBase):
	def validate(self, prefs, before=None, **values):
		"""validate_settings with QuickBooks answering prefs."""
		with mock.patch.object(qc, "_api", return_value=FakeApi(prefs)):
			qc.validate_settings(SettingsDoc(before, is_connected=1, **values))

	def test_class_tracking_off_is_refused(self):
		with self.assertRaises(frappe.ValidationError) as caught:
			self.validate(NO_TRACKING, sync_classes=1)
		self.assertIn("Class tracking is off in QuickBooks", str(caught.exception))

	def test_location_tracking_off_is_refused(self):
		with self.assertRaises(frappe.ValidationError) as caught:
			self.validate(PER_LINE | {"TrackDepartments": False}, sync_locations=1)
		self.assertIn("Location tracking is off in QuickBooks", str(caught.exception))

	def test_tracking_on_is_accepted(self):
		self.validate(PER_TXN, sync_classes=1, sync_locations=1)

	def test_not_connected_is_refused(self):
		with self.assertRaises(frappe.ValidationError) as caught:
			qc.validate_settings(SettingsDoc(None, is_connected=0, sync_classes=1))
		self.assertIn("Connect to QuickBooks", str(caught.exception))

	def test_saving_again_does_not_ask_quickbooks(self):
		with mock.patch.object(qc, "accounting_prefs") as prefs:
			qc.validate_settings(SettingsDoc(frappe._dict(sync_classes=1), is_connected=1, sync_classes=1))
		prefs.assert_not_called()

	def test_dimension_only_with_locations(self):
		with mock.patch.object(qc, "ensure_dimension") as ensure:
			qc.on_settings_update(frappe._dict(sync_classes=1, sync_locations=0))
			ensure.assert_not_called()
			qc.on_settings_update(frappe._dict(sync_classes=0, sync_locations=1))
			ensure.assert_called_once()


class TestPush(ClassesBase):
	def test_default_and_group_cost_centers_send_no_class(self):
		api = FakeApi()
		group = make_cost_center("QBT Group", is_group=1)
		self.assertIsNone(qc.class_ref(cc("Main"), api))
		self.assertIsNone(qc.class_ref(group, api))
		self.assertIsNone(qc.class_ref(None, api))
		self.assertEqual(api.calls, [])

	def test_missing_class_is_created_and_linked(self):
		api = FakeApi()
		east = make_cost_center("QBT East")
		self.assertEqual(qc.class_ref(east, api), {"value": "501"})
		self.assertEqual(api.posts(), [("class", {"Name": "QBT East"})])
		row_ = qb_entity_map.get("Class", "501")
		self.assertEqual((row_.reference_doctype, row_.reference_name, row_.origin), ("Cost Center", east, "ERPNext"))
		self.assertEqual(qc.class_ref(east, api), {"value": "501"})
		self.assertEqual(len(api.posts()), 1)

	def test_same_named_class_is_linked_not_created(self):
		api = FakeApi(classes=[{"Id": "77", "Name": "QBT East"}])
		east = make_cost_center("QBT East")
		self.assertEqual(qc.class_ref(east, api), {"value": "77"})
		self.assertEqual(api.posts(), [])
		self.assertEqual(qb_entity_map.get("Class", "77").origin, "QuickBooks")

	def test_missing_department_is_created(self):
		api = FakeApi()
		boston = make_location("QBT Boston")
		self.assertEqual(qc.department_ref(boston, api), {"value": "501"})
		self.assertEqual(api.posts(), [("department", {"Name": "QBT Boston"})])
		self.assertEqual(frappe.db.get_value(qc.LOCATION_DOCTYPE, boston, "quickbooks_id"), "501")

	def test_linked_department_needs_no_call(self):
		api = FakeApi()
		self.assertEqual(qc.department_ref(make_location("QBT Boston", "9"), api), {"value": "9"})
		self.assertEqual(api.calls, [])

	def test_class_per_line_goes_on_sales_lines(self):
		api = FakeApi(PER_LINE, classes=[{"Id": "77", "Name": "QBT East"}])
		east = make_cost_center("QBT East")
		st = self.st(api)
		line = qc.add_line_class(sales_line(), row(cost_center=east), api, st)
		self.assertEqual(line["SalesItemLineDetail"]["ClassRef"], {"value": "77"})
		payload = qc.apply_header({}, frappe._dict(cost_center=east), "Invoice", api, st)
		self.assertNotIn("ClassRef", payload)

	def test_class_per_transaction_goes_on_the_sales_header(self):
		api = FakeApi(PER_TXN, classes=[{"Id": "77", "Name": "QBT East"}])
		east = make_cost_center("QBT East")
		st = self.st(api)
		line = qc.add_line_class(sales_line(), row(cost_center=east), api, st)
		self.assertNotIn("ClassRef", line["SalesItemLineDetail"])
		doc = frappe._dict(cost_center=None, items=[row(cost_center=east)])
		self.assertEqual(qc.apply_header({}, doc, "Invoice", api, st)["ClassRef"], {"value": "77"})

	def test_expense_and_journal_lines_take_a_class_in_both_modes(self):
		for prefs in (PER_LINE, PER_TXN):
			frappe.cache().delete_value(qc.PREFS_CACHE_KEY)
			api = FakeApi(prefs, classes=[{"Id": "77", "Name": "QBT East"}])
			east = make_cost_center("QBT East")
			st = self.st(api)
			self.assertEqual(qc.add_line_class(expense_line(), row(cost_center=east), api, st)
				["AccountBasedExpenseLineDetail"]["ClassRef"], {"value": "77"})
			self.assertEqual(qc.add_line_class(journal_line(), row(cost_center=east), api, st)
				["JournalEntryLineDetail"]["ClassRef"], {"value": "77"})
			frappe.db.rollback()

	def test_location_on_header_and_journal_lines(self):
		api = FakeApi(PER_LINE)
		boston = make_location("QBT Boston", "9")
		st = self.st(api)
		self.assertEqual(qc.apply_header({}, frappe._dict(quickbooks_location=boston), "Bill", api, st)["DepartmentRef"],
			{"value": "9"})
		self.assertNotIn("DepartmentRef", qc.apply_header({}, frappe._dict(quickbooks_location=boston), "JournalEntry",
			api, st))
		line = qc.add_line_class(journal_line(), row(quickbooks_location=boston), api, st)
		self.assertEqual(line["JournalEntryLineDetail"]["DepartmentRef"], {"value": "9"})


class TestPull(ClassesBase):
	CLASSES = [{"Id": "77", "Name": "Boston", "FullyQualifiedName": "QBT East:Boston"},
		{"Id": "78", "Name": "QBT West", "FullyQualifiedName": "QBT West"}]

	def ctx(self, prefs=PER_LINE):
		"""A pull context with sync on."""
		return SimpleNamespace(settings=ON, api=FakeApi(prefs, classes=self.CLASSES,
			departments=[{"Id": "9", "Name": "QBT Boston"}]), company=TEST_COMPANY)

	def test_missing_cost_center_is_created_under_the_root(self):
		ctx = self.ctx()
		name = qc.cost_center_for({"value": "77"}, TEST_COMPANY, ctx.api)
		self.assertEqual(name, cc("QBT East - Boston"))
		self.assertEqual(frappe.db.get_value("Cost Center", name, "is_group"), 0)
		self.assertEqual(qb_entity_map.get("Class", "77").reference_name, name)
		ctx.api.calls.clear()
		self.assertEqual(qc.cost_center_for({"value": "77"}, TEST_COMPANY, ctx.api), name)
		self.assertEqual(ctx.api.calls, [])

	def test_same_named_cost_center_is_linked(self):
		ctx = self.ctx()
		west = make_cost_center("QBT West")
		self.assertEqual(qc.cost_center_for({"value": "78"}, TEST_COMPANY, ctx.api), west)
		self.assertEqual(frappe.db.count("Cost Center", {"cost_center_name": "QBT West"}), 1)

	def test_missing_location_is_created(self):
		ctx = self.ctx()
		self.assertEqual(qc.location_for({"value": "9"}, ctx.api), "QBT Boston")
		self.assertEqual(frappe.db.get_value(qc.LOCATION_DOCTYPE, "QBT Boston", "quickbooks_id"), "9")

	def test_line_classes_and_header_class_on_items(self):
		ctx = self.ctx()
		doc = frappe.new_doc("Sales Invoice")
		doc.append("items", {"item_code": "A"})
		doc.append("items", {"item_code": "B"})
		record = {"ClassRef": {"value": "78"}, "Line": [
			{"DetailType": "SalesItemLineDetail", "SalesItemLineDetail": {"ClassRef": {"value": "77"}}},
			{"DetailType": "DiscountLineDetail", "DiscountLineDetail": {}},
			{"DetailType": "SalesItemLineDetail", "SalesItemLineDetail": {}},
		]}
		qc.apply_to_pulled(doc, record, ctx)
		self.assertEqual(doc.cost_center, cc("QBT West"))
		self.assertEqual([r.cost_center for r in doc.items], [cc("QBT East - Boston"), cc("QBT West")])

	def test_location_on_document_and_rows(self):
		ctx = self.ctx()
		doc = frappe.new_doc("Sales Invoice")
		doc.append("items", {"item_code": "A"})
		with mock.patch.object(qc, "set_location") as set_location:
			qc.apply_to_pulled(doc, {"DepartmentRef": {"value": "9"}, "Line": []}, ctx)
		set_location.assert_called_once_with(doc, "QBT Boston")

	def test_journal_row_gets_class_and_location(self):
		ctx = self.ctx()
		with mock.patch.object(qc, "_has_location_field", return_value=True):
			got = qc.apply_to_journal_row({"account": "A"}, {"ClassRef": {"value": "78"}, "DepartmentRef": {"value": "9"}},
				ctx)
			header = qc.apply_to_journal_row({"account": "B"}, {}, ctx, header_location="QBT Boston")
		self.assertEqual(got, {"account": "A", "cost_center": cc("QBT West"), "quickbooks_location": "QBT Boston"})
		self.assertEqual(header, {"account": "B", "quickbooks_location": "QBT Boston"})


class TestEditDetection(ClassesBase):
	def setUp(self):
		super().setUp()
		self.ctx = SimpleNamespace(settings=ON, api=FakeApi(PER_LINE), company=TEST_COMPANY)
		self.east = make_cost_center("QBT East")
		qb_entity_map.record("Cost Center", self.east, "Class", "77", "Pull")
		self.boston = make_location("QBT Boston", "9")

	def doc(self, cost_center, location=None):
		"""A Sales Invoice with one item."""
		doc = frappe.new_doc("Sales Invoice")
		doc.append("items", {"item_code": "A", "cost_center": cost_center})
		doc.quickbooks_location = location
		return doc

	def record(self, class_id=None, department=None):
		"""A QuickBooks invoice with one line."""
		detail = {"ClassRef": {"value": class_id}} if class_id else {}
		record = {"Line": [{"DetailType": "SalesItemLineDetail", "SalesItemLineDetail": detail}]}
		if department:
			record["DepartmentRef"] = {"value": department}
		return record

	def test_same_class_and_location_is_no_change(self):
		self.assertEqual(qc.changes(self.doc(self.east, self.boston), self.record("77", "9"), self.ctx), [])

	def test_default_cost_center_matches_no_class(self):
		self.assertEqual(qc.changes(self.doc(cc("Main")), self.record(), self.ctx), [])

	def test_class_changed_in_quickbooks(self):
		self.assertEqual(qc.changes(self.doc(self.east), self.record("78"), self.ctx), ["class"])

	def test_expense_location_on_every_journal_row_is_no_change(self):
		je = frappe.new_doc("Journal Entry")
		for account in ("Advertising - UTC", "Checking - UTC"):
			je.append("accounts", {"account": account, "quickbooks_location": self.boston})
		record = {"DepartmentRef": {"value": "9"}, "Line": [{"DetailType": "AccountBasedExpenseLineDetail",
			"AccountBasedExpenseLineDetail": {}}]}
		self.assertEqual(qc.changes(je, record, self.ctx), [])

	def test_location_changed_in_quickbooks(self):
		self.assertEqual(qc.changes(self.doc(self.east, self.boston), self.record("77", "10"), self.ctx), ["location"])


def charge_line(amount, class_id=None):
	"""A pushed "ERPNext charge" Invoice line (freight)."""
	detail = {"ItemRef": {"value": "90", "name": "ERPNext charge - Freight and Forwarding Charges"}}
	if class_id:
		detail["ClassRef"] = {"value": class_id}
	return {"DetailType": "SalesItemLineDetail", "Amount": amount, "SalesItemLineDetail": detail}


def item_line(amount, class_id=None):
	"""A QuickBooks Invoice item line."""
	detail = {"ItemRef": {"value": "4", "name": "Widget"}}
	if class_id:
		detail["ClassRef"] = {"value": class_id}
	return {"DetailType": "SalesItemLineDetail", "Amount": amount, "SalesItemLineDetail": detail}


class TestPullChargeLines(ClassesBase):
	"""#93: a charge line is a taxes-table row, not an item row."""

	def setUp(self):
		super().setUp()
		self.east, self.west = make_cost_center("QBT East"), make_cost_center("QBT West")
		qb_entity_map.record("Cost Center", self.east, "Class", "77", "Pull")
		qb_entity_map.record("Cost Center", self.west, "Class", "78", "Pull")
		self.ctx = SimpleNamespace(settings=ON, api=FakeApi(PER_LINE), company=TEST_COMPANY)
		patcher = mock.patch("quickbooks_connector.tax.totals.charge_rows", side_effect=lambda doc: list(doc.taxes))
		patcher.start()
		self.addCleanup(patcher.stop)

	def doc(self, *items, charges=()):
		"""An unsaved Sales Invoice with item rows and charge rows."""
		doc = frappe.new_doc("Sales Invoice")
		doc.company = TEST_COMPANY
		for cost_center in items:
			doc.append("items", {"item_code": "A", "cost_center": cost_center})
		for amount, cost_center in charges:
			doc.append("taxes", {"charge_type": "Actual", "account_head": "Freight", "tax_amount": amount,
				"cost_center": cost_center})
		return doc

	def test_item_after_a_charge_line_takes_its_own_class(self):
		doc = self.doc(None, None, charges=[(15, None)])
		record = {"Line": [item_line(100, "77"), charge_line(15), item_line(600, "78")]}
		qc.apply_to_pulled(doc, record, self.ctx)
		self.assertEqual([r.cost_center for r in doc.items], [self.east, self.west])

	def test_charge_row_takes_the_class_of_its_line(self):
		doc = self.doc(None, charges=[(15, cc("Main"))])
		qc.apply_to_pulled(doc, {"Line": [item_line(100), charge_line(15, "78")]}, self.ctx)
		self.assertEqual(doc.taxes[0].cost_center, self.west)

	def test_class_removed_in_quickbooks_gives_the_default(self):
		doc = self.doc(None, charges=[(15, self.west)])
		qc.apply_to_pulled(doc, {"Line": [item_line(100), charge_line(15)]}, self.ctx)
		self.assertEqual(doc.taxes[0].cost_center, cc("Main"))

	def test_charge_line_without_a_row_of_its_amount_is_skipped(self):
		doc = self.doc(None, charges=[(15, None)])
		qc.apply_to_pulled(doc, {"Line": [item_line(100), charge_line(0.26, "78"), charge_line(15, "77")]}, self.ctx)
		self.assertEqual(doc.taxes[0].cost_center, self.east)

	def test_is_charge_line(self):
		self.assertTrue(qc.is_charge_line(charge_line(15)))
		self.assertFalse(qc.is_charge_line(item_line(15)))
		self.assertFalse(qc.is_charge_line(expense_line()))


class TestEditDetectionLines(ClassesBase):
	"""#93: both sides count the same lines."""

	US = frappe._dict(sync_classes=1, sync_locations=0, company=TEST_COMPANY, qb_region="US")

	def setUp(self):
		super().setUp()
		self.east, self.west = make_cost_center("QBT East"), make_cost_center("QBT West")
		qb_entity_map.record("Cost Center", self.east, "Class", "77", "Pull")
		qb_entity_map.record("Cost Center", self.west, "Class", "78", "Pull")
		patcher = mock.patch("quickbooks_connector.tax.totals.charge_rows", side_effect=lambda doc: list(doc.taxes))
		patcher.start()
		self.addCleanup(patcher.stop)

	def ctx(self, prefs=PER_LINE, settings=None):
		"""A pull context."""
		return SimpleNamespace(settings=settings or self.US, api=FakeApi(prefs), company=TEST_COMPANY)

	def doc(self, items, charge_cost_center=None, header=None):
		"""A Sales Invoice with item rows and one freight row of 15."""
		doc = frappe.new_doc("Sales Invoice")
		doc.company, doc.cost_center = TEST_COMPANY, header
		for cost_center in items:
			doc.append("items", {"item_code": "A", "cost_center": cost_center})
		doc.append("taxes", {"charge_type": "Actual", "account_head": "Freight", "tax_amount": 15,
			"cost_center": charge_cost_center or cc("Main")})
		return doc

	def test_charge_row_class_is_counted_on_both_sides(self):
		record = {"Line": [item_line(100, "77"), charge_line(15, "78")]}
		self.assertEqual(qc.changes(self.doc([self.east], self.west), record, self.ctx()), [])

	def test_charge_row_class_changed_in_quickbooks(self):
		record = {"Line": [item_line(100, "77"), charge_line(15, "77")]}
		self.assertEqual(qc.changes(self.doc([self.east], self.west), record, self.ctx()), ["class"])

	def test_charge_rows_are_left_out_outside_the_us(self):
		record = {"Line": [item_line(100, "77"), charge_line(15)]}
		self.assertEqual(qc.changes(self.doc([self.east], self.west), record, self.ctx(settings=ON)), [])

	def test_class_per_transaction_compares_the_header(self):
		record = {"ClassRef": {"value": "78"}, "Line": [item_line(100), item_line(50), charge_line(15)]}
		doc = self.doc([self.west, cc("Main")], header=self.west)
		self.assertEqual(qc.changes(doc, record, self.ctx(PER_TXN)), [])

	def test_class_per_transaction_header_changed(self):
		record = {"ClassRef": {"value": "77"}, "Line": [item_line(100)]}
		self.assertEqual(qc.changes(self.doc([self.west], header=self.west), record, self.ctx(PER_TXN)), ["class"])

	def test_purchase_tax_row_class_is_counted(self):
		bill = frappe.new_doc("Purchase Invoice")
		bill.company = TEST_COMPANY
		bill.append("items", {"item_code": "A", "cost_center": self.east})
		bill.append("taxes", {"charge_type": "Actual", "account_head": "ST", "tax_amount": 6, "cost_center": self.west,
			"category": "Total"})
		record = {"Line": [expense_line(100), expense_line(6)]}
		record["Line"][0]["AccountBasedExpenseLineDetail"]["ClassRef"] = {"value": "77"}
		record["Line"][1]["AccountBasedExpenseLineDetail"]["ClassRef"] = {"value": "78"}
		with mock.patch("quickbooks_connector.tax.totals.charge_rows", return_value=[]), \
				mock.patch("quickbooks_connector.tax.payloads.us_tax_rows", side_effect=lambda doc: list(doc.taxes)):
			self.assertEqual(qc.changes(bill, record, self.ctx()), [])


class TestJournalAmendKeepsClass(ClassesBase):
	"""#93: a Journal Entry amendment keeps the QuickBooks class."""

	def setUp(self):
		super().setUp()
		self.west = make_cost_center("QBT West")
		self.on = SimpleNamespace(settings=ON, api=FakeApi(PER_LINE), company=TEST_COMPANY)
		self.off = SimpleNamespace(settings=OFF_SETTINGS, api=FakeApi(PER_LINE), company=TEST_COMPANY)

	def test_classes_off_keeps_the_old_cost_center(self):
		self.assertTrue(qc.keeps_cost_center(self.west, {}, self.off))

	def test_class_on_the_line_wins(self):
		self.assertFalse(qc.keeps_cost_center(cc("Main"), {"ClassRef": {"value": "78"}}, self.on))

	def test_class_removed_in_quickbooks_is_not_put_back(self):
		self.assertFalse(qc.keeps_cost_center(self.west, {}, self.on))

	def test_default_cost_center_is_kept(self):
		self.assertTrue(qc.keeps_cost_center(cc("Main"), {}, self.on))

	def test_amendment_rows(self):
		from quickbooks_connector.journals import pull as jp

		old = frappe.new_doc("Journal Entry")
		old.append("accounts", {"account": "A", "debit_in_account_currency": 10, "cost_center": self.west})
		old.append("accounts", {"account": "B", "credit_in_account_currency": 10, "cost_center": self.west})
		new = frappe.new_doc("Journal Entry")
		new.append("accounts", {"account": "A", "cost_center": cc("Main")})
		new.append("accounts", {"account": "B", "cost_center": None})
		east = {"value": "77"}
		record = {"Line": [
			{"DetailType": "JournalEntryLineDetail", "Amount": 10, "JournalEntryLineDetail": {"PostingType": "Debit",
				"AccountRef": {"value": "A"}, "ClassRef": east}},
			{"DetailType": "JournalEntryLineDetail", "Amount": 10, "JournalEntryLineDetail": {"PostingType": "Credit",
				"AccountRef": {"value": "B"}}}]}
		new.accounts[0].cost_center = "East from QuickBooks"
		with mock.patch.object(jp, "__qbo_account_id", side_effect=lambda ctx, account: account), \
				mock.patch.object(jp, "__party_id", return_value=""):
			getattr(jp, "__keep_erpnext_values")(self.on, old, new, record)
		self.assertEqual(new.accounts[0].cost_center, "East from QuickBooks")
		self.assertIsNone(new.accounts[1].cost_center)
