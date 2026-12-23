# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Employees, QuickBooks → ERPNext (masters.employee_pull, #104). The first
classes mock everything; TestCreateOnSite saves real Employees and rolls
them back."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.masters import employee as em
from quickbooks_connector.masters import employee_pull as epl
from quickbooks_connector.tests.masters.test_employee import employee_doc, qbo_employee, snap

PL = "quickbooks_connector.masters.employee_pull"


class TestNamesAndFill(unittest.TestCase):
	def test_names(self):
		self.assertEqual(epl.names(qbo_employee(MiddleName="J")), ("Ann", "J", "Lee"))
		self.assertEqual(epl.names({"DisplayName": "Bob van Dam"}), ("Bob", "", "van Dam"))
		self.assertEqual(epl.names({"FamilyName": "Lee", "DisplayName": "Lee"}), ("Lee", "", ""))

	def test_fill_changed_keys_only(self):
		doc = employee_doc()
		epl.fill(doc, qbo_employee(PrimaryPhone={"FreeFormNumber": "555-0303"}, EmployeeNumber="E-9"), ["phone"])
		self.assertEqual((doc.cell_number, doc.employee_number), ("555-0303", "E-7"))

	def test_email_goes_to_the_preferred_field(self):
		doc = employee_doc(prefered_contact_email="Personal Email")
		epl.fill(doc, qbo_employee(PrimaryEmailAddr={"Address": "ann@home.test"}), ["email"])
		self.assertEqual((doc.personal_email, doc.company_email), ("ann@home.test", "ann@work.test"))

	def test_status(self):
		doc = employee_doc()
		epl.fill(doc, qbo_employee(Active=False), ["active"])
		self.assertEqual(doc.status, "Inactive")
		epl.fill(doc, qbo_employee(Active=False, ReleasedDate="2026-11-30"), ["active", "released"])
		self.assertEqual((doc.status, doc.relieving_date), ("Left", "2026-11-30"))
		epl.fill(doc, qbo_employee(Active=True), ["active"])
		self.assertEqual((doc.status, doc.relieving_date), ("Active", None))


class PullBase(unittest.TestCase):
	def setUp(self):
		self.issues = mock.patch("quickbooks_connector.core.issues.record_failure").start()
		self.record = mock.patch("quickbooks_connector.core.entity_map.record").start()
		self.snapshots = mock.patch(f"{PL}.set_snapshots").start()
		self.save = mock.patch.object(epl, "__save", create=True).start()

	def tearDown(self):
		mock.patch.stopall()

	def update(self, doc, record, row, force=False):
		with mock.patch("quickbooks_connector.core.entity_map.get", return_value=row), \
			mock.patch("frappe.get_doc", return_value=doc), \
			mock.patch("quickbooks_connector.masters.employee_push.push") as push:
			return epl.update_existing(record, doc.name, force=force), push


class TestUpdate(PullBase):
	def test_unchanged_in_quickbooks_is_skipped(self):
		record = qbo_employee()
		row = frappe._dict(qbo_snapshot=snap(em.qbo_values(record)), erp_snapshot=None, origin="ERPNext")
		outcome, _push = self.update(employee_doc(), record, row)
		self.assertEqual(outcome, "skipped")
		self.save.assert_not_called()

	def test_changed_field_is_applied(self):
		doc, record = employee_doc(), qbo_employee()
		row = frappe._dict(qbo_snapshot=snap(em.qbo_values(record)), erp_snapshot=snap(em.erp_values(doc)), origin="ERPNext")
		outcome, _push = self.update(doc, qbo_employee(EmployeeNumber="E-9", SyncToken="3"), row)
		self.assertEqual((outcome, doc.employee_number), ("updated", "E-9"))
		self.save.assert_called_once()
		self.assertEqual(self.record.call_args.args[4], "Pull")

	def test_conflict_won_by_erpnext_pushes_back(self):
		doc, record = employee_doc(), qbo_employee()
		row = frappe._dict(qbo_snapshot=snap(em.qbo_values(record)), erp_snapshot=snap(em.erp_values(doc)), origin="ERPNext")
		doc.cell_number = "555-0909"
		outcome, push = self.update(doc, qbo_employee(EmployeeNumber="E-9"), row)
		self.assertEqual(outcome, "conflict")
		push.assert_called_once_with(doc, force=True)
		self.assertEqual(doc.employee_number, "E-7")

	def test_conflict_won_by_quickbooks_applies_everything(self):
		doc, record = employee_doc(), qbo_employee()
		row = frappe._dict(qbo_snapshot=snap(em.qbo_values(record)), erp_snapshot=snap(em.erp_values(doc)),
			origin="QuickBooks")
		doc.cell_number = "555-0909"
		outcome, push = self.update(doc, qbo_employee(EmployeeNumber="E-9"), row)
		self.assertEqual((outcome, doc.employee_number, doc.cell_number), ("updated", "E-9", "555-0101"))
		push.assert_not_called()


class TestCreateOrUpdate(PullBase):
	def run_it(self, record, linked=None, match=None, create_inactive=False):
		with mock.patch(f"{PL}.linked_name", return_value=linked), \
			mock.patch.object(epl, "__match", create=True, return_value=match), \
			mock.patch.object(epl, "__create", create=True) as create, \
			mock.patch(f"{PL}.update_existing", return_value="updated") as update:
			return epl.create_or_update(record, create_inactive), create, update

	def test_linked_is_updated(self):
		outcome, create, update = self.run_it(qbo_employee(), linked="HR-EMP-00007")
		self.assertEqual(outcome, "updated")
		create.assert_not_called()

	def test_same_name_is_linked_then_updated(self):
		outcome, create, update = self.run_it(qbo_employee(), match="HR-EMP-00007")
		self.assertEqual(outcome, "updated")
		self.assertEqual(self.record.call_args.kwargs["origin"], "QuickBooks")
		create.assert_not_called()

	def test_new_is_created_but_not_when_inactive(self):
		self.assertEqual(self.run_it(qbo_employee())[0], "created")
		outcome, create, _update = self.run_it(qbo_employee(Active=False))
		self.assertEqual(outcome, "skipped")
		create.assert_not_called()
		self.assertEqual(self.run_it(qbo_employee(Active=False), create_inactive=True)[0], "created")


class TestChangedQuery(unittest.TestCase):
	def test_inactive_included_and_paged(self):
		pages = [{"QueryResponse": {"Employee": [{"Id": str(i)} for i in range(epl.PAGE_SIZE)]}},
			{"QueryResponse": {"Employee": [{"Id": "x"}]}}]
		api = SimpleNamespace(make_request=mock.Mock(side_effect=pages))
		rows = list(epl.changed(api, frappe.utils.get_datetime("2026-12-01 00:00:00")))
		self.assertEqual(len(rows), epl.PAGE_SIZE + 1)
		self.assertIn("Active IN (true, false)", api.make_request.call_args_list[0].kwargs["params"]["query"])

	def test_failed_read_never_stops_the_pull(self):
		api = SimpleNamespace(make_request=mock.Mock(side_effect=frappe.ValidationError("no access")))
		with mock.patch("quickbooks_connector.core.sync_log.log_action") as log:
			self.assertEqual(epl.pull_changed(api, frappe.utils.now_datetime()), {})
		self.assertEqual(log.call_args.kwargs["status"], "Failed")


class TestCreateOnSite(unittest.TestCase):
	"""Real Employee saves, rolled back."""

	def setUp(self):
		from quickbooks_connector.tests.fixtures import TEST_COMPANY

		if not frappe.db.exists("Company", TEST_COMPANY):
			self.skipTest("needs the test company")
		frappe.db.savepoint("qbt_employee")
		mock.patch("quickbooks_connector.core.settings.get_settings", return_value=SimpleNamespace(company=TEST_COMPANY)).start()
		self.record = mock.patch("quickbooks_connector.core.entity_map.record").start()
		mock.patch(f"{PL}.set_snapshots").start()

	def tearDown(self):
		mock.patch.stopall()
		frappe.db.rollback(save_point="qbt_employee")

	def test_created_without_gender_and_birth_date(self):
		doc = getattr(epl, "__create")(qbo_employee(DisplayName="QBT Pulled Employee", GivenName="QBT",
			FamilyName="Pulled Employee", HiredDate="2025-03-01"))
		self.assertTrue(frappe.db.exists("Employee", doc.name))
		self.assertEqual((doc.employee_name, str(doc.date_of_joining), doc.cell_number), ("QBT Pulled Employee",
			"2025-03-01", "555-0101"))
		self.assertEqual(doc.current_address, "1 Main St\nAustin, TX 78701")
		self.assertEqual(self.record.call_args.kwargs["origin"], "QuickBooks")
		comment = frappe.get_all("Comment", filters={"reference_doctype": "Employee", "reference_name": doc.name},
			pluck="content")
		self.assertTrue(any("Gender" in (c or "") for c in comment))

	def test_inactive_with_released_date_is_left(self):
		doc = getattr(epl, "__create")(qbo_employee(DisplayName="QBT Left Employee", GivenName="QBT", FamilyName="Left",
			Active=False, ReleasedDate="2026-06-30"))
		self.assertEqual((doc.status, str(doc.relieving_date), str(doc.date_of_joining)), ("Left", "2026-06-30",
			"2026-06-30"))
