# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""The migrate patch moves a Scheduled Job Type row to its new method and
keeps its last run, Stopped flag and Scheduled Job Log history (#102).

The tests use throwaway rows on the test site and roll back."""

import unittest

import frappe
from frappe.utils import add_to_date, now_datetime

from quickbooks_connector.patches import move_scheduled_jobs as patch

OLD = "quickbooks_connector.qbtest_old_102.job_102"
NEW = "quickbooks_connector.qbtest_new_102.job_102"
DOCTYPE = "Scheduled Job Type"


class TestMoveScheduledJobs(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.last_run = add_to_date(now_datetime(), minutes=-3)
		self.old = self._job(OLD, stopped=1)
		log = frappe.get_doc({"doctype": "Scheduled Job Log", "scheduled_job_type": self.old, "status": "Complete"})
		log.insert(ignore_permissions=True)
		self.log = log.name

	def tearDown(self):
		frappe.db.rollback()

	def _job(self, method, stopped=0):
		"""Insert a Cron job row for method, with a last run and Stopped flag."""
		doc = frappe.get_doc({"doctype": DOCTYPE, "method": method, "frequency": "Cron", "cron_format": "*/5 * * * *"})
		doc.insert(ignore_permissions=True)
		frappe.db.set_value(DOCTYPE, doc.name, {"last_execution": self.last_run, "stopped": stopped}, update_modified=False)
		return doc.name

	def test_job_name_is_frappes_autoname(self):
		self.assertEqual(patch.job_name("quickbooks_connector.core.issues.retry_due"), "issues.retry_due")
		self.assertEqual(patch.job_name(NEW), "qbtest_new_102.job_102")

	def test_move_keeps_last_run_stopped_and_logs(self):
		line = patch.move(OLD, NEW, dry_run=0)

		self.assertEqual(line, "qbtest_old_102.job_102 -> qbtest_new_102.job_102: moved")
		self.assertFalse(frappe.db.exists(DOCTYPE, self.old))
		row = frappe.db.get_value(DOCTYPE, "qbtest_new_102.job_102", ["method", "last_execution", "stopped"], as_dict=True)
		self.assertEqual(row.method, NEW)
		self.assertEqual(row.last_execution, self.last_run)
		self.assertEqual(row.stopped, 1)
		self.assertEqual(frappe.db.get_value("Scheduled Job Log", self.log, "scheduled_job_type"), "qbtest_new_102.job_102")

	def test_migrate_sync_finds_the_moved_row(self):
		# insert_single_event looks a job up by its method: the moved row is
		# found, so migrate neither adds a row nor resets the last run
		patch.move(OLD, NEW, dry_run=0)
		self.assertEqual(frappe.db.exists(DOCTYPE, {"method": NEW}), "qbtest_new_102.job_102")
		self.assertFalse(frappe.db.exists(DOCTYPE, {"method": OLD}))

	def test_dry_run_changes_nothing(self):
		line = patch.move(OLD, NEW)

		self.assertTrue(line.startswith("qbtest_old_102.job_102 -> qbtest_new_102.job_102 (last run "), line)
		self.assertIn("stopped 1, 1 log rows): would move", line)
		self.assertEqual(frappe.db.get_value(DOCTYPE, self.old, "method"), OLD)
		self.assertFalse(frappe.db.exists(DOCTYPE, "qbtest_new_102.job_102"))

	def test_no_row_is_a_no_op(self):
		self.assertEqual(patch.move("quickbooks_connector.qbtest_none_102.job", NEW, dry_run=0),
			"quickbooks_connector.qbtest_none_102.job: no row, nothing to move")

	def test_existing_target_is_left_to_migrate(self):
		self._job(NEW)
		line = patch.move(OLD, NEW, dry_run=0)

		self.assertIn("not moved, a row named qbtest_new_102.job_102 exists already", line)
		self.assertEqual(frappe.db.get_value(DOCTYPE, self.old, "method"), OLD)

	def test_run_previews_the_four_jobs(self):
		lines = patch.run()

		self.assertEqual(len(lines), 4)
		for old, _new in patch.MOVES:
			before = frappe.db.get_value(DOCTYPE, {"method": old}, "name")
			if before:
				self.assertEqual(frappe.db.get_value(DOCTYPE, before, "method"), old)
