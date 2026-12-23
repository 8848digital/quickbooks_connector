# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Employees, the shared values and the push (masters.employee,
masters.employee_push, #104). QuickBooks is a fake; the Entity Map and
Sync Issues are mocked, nothing is written."""

import json
import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.masters import employee as em
from quickbooks_connector.masters import employee_push as ep
from quickbooks_connector.masters.sync_push import normalize

P = "quickbooks_connector.masters.employee_push"


def employee_doc(**overrides):
	"""
	An Employee stand-in.

	Returns:
		frappe._dict
	"""
	doc = frappe._dict(doctype="Employee", name="HR-EMP-00007", first_name="Ann", middle_name="", last_name="Lee",
		employee_name="Ann Lee", prefered_email="ann@work.test", company_email="ann@work.test", personal_email="",
		cell_number="555-0101", current_address="1 Main St\nAustin, TX 78701", status="Active", relieving_date=None,
		employee_number="E-7", gender="Female", date_of_birth="1990-04-01", date_of_joining="2024-01-15",
		flags=frappe._dict())
	doc.update(overrides)
	return doc


def qbo_employee(**overrides):
	"""
	A QuickBooks Employee.

	Returns:
		dict
	"""
	record = {"Id": "71", "SyncToken": "2", "GivenName": "Ann", "FamilyName": "Lee", "DisplayName": "Ann Lee",
		"PrimaryEmailAddr": {"Address": "ann@work.test"}, "PrimaryPhone": {"FreeFormNumber": "555-0101"},
		"PrimaryAddr": {"Line1": "1 Main St", "City": "Austin", "CountrySubDivisionCode": "TX", "PostalCode": "78701"},
		"Active": True, "EmployeeNumber": "E-7"}
	record.update(overrides)
	return record


def snap(values):
	"""
	A stored snapshot.

	Returns:
		str
	"""
	return json.dumps(normalize(values), sort_keys=True)


class FakeAPI:
	"""Records POSTs; GET and query return the given record."""

	def __init__(self, record=None, found=None):
		self.record, self.found, self.posts = record, found, []

	def make_request(self, path, method="GET", data=None, params=None, **kwargs):
		if method == "POST":
			self.posts.append((path, data))
			base = self.record or {"Id": "90", "SyncToken": "-1"}
			return {"Employee": {**base, **data, "SyncToken": str(int(base["SyncToken"]) + 1)}}
		if path == "query":
			return {"QueryResponse": {"Employee": [self.found]} if self.found else {}}
		return {"Employee": self.record}


class TestValues(unittest.TestCase):
	def test_erpnext_and_quickbooks_values_match(self):
		self.assertEqual(em.erp_values(employee_doc()), em.qbo_values(qbo_employee()))

	def test_employee_id_when_no_employee_number(self):
		self.assertEqual(em.erp_values(employee_doc(employee_number=""))["number"], "HR-EMP-00007")

	def test_status(self):
		self.assertFalse(em.erp_values(employee_doc(status="Inactive"))["active"])
		left = em.erp_values(employee_doc(status="Left", relieving_date="2026-11-30"))
		self.assertEqual((left["active"], left["released"]), (False, "2026-11-30"))
		self.assertEqual(em.erp_values(employee_doc(relieving_date="2026-11-30"))["released"], "")

	def test_phone_falls_back_to_mobile(self):
		record = qbo_employee(PrimaryPhone=None, Mobile={"FreeFormNumber": "555-0199"})
		self.assertEqual(em.qbo_values(record)["phone"], "555-0199")

	def test_address_text_and_payload(self):
		self.assertEqual(em.address_text({"Line1": "1 Main St", "Line2": "Suite 4", "City": "Austin",
			"CountrySubDivisionCode": "TX", "PostalCode": "78701", "Country": "USA"}), "1 Main St\nSuite 4\nAustin, TX 78701\nUSA")
		self.assertEqual(em.address_text(None), "")
		self.assertEqual(em.address_payload(" 1 Main St \n\nAustin "), {"Line1": "1 Main St", "Line2": "Austin"})
		many = em.address_payload("\n".join(f"L{i}" for i in range(1, 8)))
		self.assertEqual((many["Line4"], many["Line5"]), ("L4", "L5, L6, L7"))
		self.assertEqual(em.address_payload("")["Line1"], "")

	def test_sparse_payload_only_changed_keys(self):
		values = em.erp_values(employee_doc(cell_number="555-0202"))
		self.assertEqual(em.payload(values, ["phone"]), {"PrimaryPhone": {"FreeFormNumber": "555-0202"}})
		full = em.payload(em.erp_values(employee_doc(status="Left", relieving_date="2026-11-30")))
		self.assertEqual((full["Active"], full["ReleasedDate"], full["DisplayName"]), (False, "2026-11-30", "Ann Lee"))

	def test_create_payload_has_dates_and_no_empty_fields(self):
		data = em.create_payload(employee_doc(cell_number="", current_address=""))
		self.assertEqual((data["HiredDate"], data["BirthDate"], data["Gender"]), ("2024-01-15", "1990-04-01", "Female"))
		self.assertNotIn("PrimaryPhone", data)
		self.assertNotIn("PrimaryAddr", data)
		self.assertNotIn("MiddleName", data)


class PushBase(unittest.TestCase):
	def setUp(self):
		self.issues = mock.patch("quickbooks_connector.core.issues.record_failure").start()
		self.resolve = mock.patch("quickbooks_connector.core.issues.resolve").start()
		mock.patch("quickbooks_connector.core.settings.get_settings", return_value=SimpleNamespace(is_connected=1)).start()
		self.record = mock.patch("quickbooks_connector.core.entity_map.record").start()
		mock.patch("quickbooks_connector.core.push_lock.hold").start()
		self.snapshots = mock.patch(f"{P}.set_snapshots").start()

	def tearDown(self):
		mock.patch.stopall()

	def push(self, doc, record, row, linked="71", force=False):
		api = FakeAPI(record)
		with mock.patch(f"{P}.linked_id", return_value=linked), \
			mock.patch("quickbooks_connector.core.entity_map.get", return_value=row), \
			mock.patch("quickbooks_connector.core.client.QuickBooksAPI", return_value=api), \
			mock.patch("frappe.enqueue") as later:
			outcome = ep.push(doc, force=force)
		return outcome, api, later


class TestPush(PushBase):
	def test_not_linked_is_skipped(self):
		outcome, api, _later = self.push(employee_doc(), qbo_employee(), None, linked=None)
		self.assertEqual((outcome, api.posts), ("skipped", []))

	def test_unchanged_sends_nothing(self):
		doc = employee_doc()
		row = frappe._dict(erp_snapshot=snap(em.erp_values(doc)), qbo_snapshot=None, origin="ERPNext")
		outcome, api, _later = self.push(doc, qbo_employee(), row)
		self.assertEqual((outcome, api.posts), ("unchanged", []))

	def test_changed_phone_is_a_sparse_update(self):
		doc, record = employee_doc(), qbo_employee()
		row = frappe._dict(erp_snapshot=snap(em.erp_values(doc)), qbo_snapshot=snap(em.qbo_values(record)), origin="ERPNext")
		doc.cell_number = "555-0202"
		outcome, api, _later = self.push(doc, record, row)
		self.assertEqual(outcome, "sent")
		self.assertEqual(api.posts, [("employee", {"Id": "71", "SyncToken": "2", "sparse": True,
			"PrimaryPhone": {"FreeFormNumber": "555-0202"}})])
		self.snapshots.assert_called_once()
		self.resolve.assert_called_once()

	def test_conflict_won_by_quickbooks_pulls_instead(self):
		doc, record = employee_doc(), qbo_employee()
		row = frappe._dict(erp_snapshot=snap(em.erp_values(doc)), qbo_snapshot=snap(em.qbo_values(record)),
			origin="QuickBooks")
		doc.cell_number = "555-0202"
		outcome, api, later = self.push(doc, qbo_employee(EmployeeNumber="E-8"), row)
		self.assertEqual((outcome, api.posts), ("conflict", []))
		self.assertEqual(self.issues.call_args.kwargs["error_type"], "Conflict")
		self.assertEqual(later.call_args.kwargs["qbo_id"], "71")

	def test_conflict_won_by_erpnext_sends_everything(self):
		doc, record = employee_doc(), qbo_employee()
		row = frappe._dict(erp_snapshot=snap(em.erp_values(doc)), qbo_snapshot=snap(em.qbo_values(record)),
			origin="ERPNext")
		doc.cell_number = "555-0202"
		outcome, api, _later = self.push(doc, qbo_employee(EmployeeNumber="E-8"), row)
		self.assertEqual(outcome, "sent")
		self.assertEqual(api.posts[0][1]["EmployeeNumber"], "E-7")
		self.assertEqual(api.posts[0][1]["PrimaryPhone"], {"FreeFormNumber": "555-0202"})

	def test_failure_opens_a_sync_issue(self):
		row = frappe._dict(erp_snapshot=None, qbo_snapshot=None, origin="ERPNext")
		with mock.patch.object(FakeAPI, "make_request", side_effect=frappe.ValidationError("boom")):
			outcome, _api, _later = self.push(employee_doc(), qbo_employee(), row)
		self.assertEqual(outcome, "failed")
		self.assertEqual(self.issues.call_args.kwargs["reference_doctype"], "Employee")

	def test_hook_skips_pulled_saves(self):
		doc = employee_doc()
		doc.flags.from_quickbooks = True
		doc.is_new = lambda: False
		with mock.patch(f"{P}.push") as push:
			ep.on_update(doc)
		push.assert_not_called()


class TestEnsure(PushBase):
	def ensure(self, linked=None, found=None, other=None):
		api = FakeAPI(found=found)
		with mock.patch(f"{P}.linked_id", return_value=linked), mock.patch(f"{P}.linked_name", return_value=other), \
			mock.patch("frappe.get_doc", return_value=employee_doc()):
			return ep.ensure("HR-EMP-00007", api), api

	def test_linked_returns_its_id(self):
		qbo_id, api = self.ensure(linked="71")
		self.assertEqual((qbo_id, api.posts), ("71", []))

	def test_same_name_in_quickbooks_is_linked(self):
		qbo_id, api = self.ensure(found=qbo_employee())
		self.assertEqual((qbo_id, api.posts), ("71", []))
		self.assertEqual(self.record.call_args.kwargs["origin"], "QuickBooks")

	def test_same_name_linked_to_another_employee_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self.ensure(found=qbo_employee(), other="HR-EMP-00001")

	def test_missing_is_created(self):
		qbo_id, api = self.ensure()
		self.assertEqual(qbo_id, "90")
		self.assertEqual(api.posts[0][1]["DisplayName"], "Ann Lee")
		self.assertEqual(self.record.call_args.kwargs["origin"], "ERPNext")

	def test_duplicate_name_gives_the_fix(self):
		with mock.patch.object(FakeAPI, "make_request", side_effect=[{"QueryResponse": {}},
				frappe.ValidationError("Duplicate Name Exists Error 6240")]):
			with self.assertRaisesRegex(frappe.ValidationError, "already used"):
				self.ensure()


class TestHookNeverStopsTheSave(unittest.TestCase):
	def test_error_is_logged(self):
		doc = employee_doc()
		doc.is_new = lambda: False
		with mock.patch(f"{P}.push", side_effect=Exception("no settings")), mock.patch("frappe.log_error") as log:
			ep.on_update(doc)
		log.assert_called_once()
