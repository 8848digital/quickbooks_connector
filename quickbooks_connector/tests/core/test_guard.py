# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""The test guard (test_guard): tests run only on a test site, queue no real
job and never call Intuit. Nothing here writes to the database."""

import unittest
from unittest import mock

import frappe
import requests

from quickbooks_connector.core import test_guard as tg


def run_as_test_runner(scheduler_disabled_by_user, func):
	"""Call func from a frame that has the test runner's local variable."""
	scheduler_disabled_by_user = scheduler_disabled_by_user  # read by _restore_scheduler
	return func()


class TestSiteCheck(unittest.TestCase):
	def test_this_run_is_on_a_test_site(self):
		self.assertTrue(tg.is_test_site(), "the suite must only run on a site with quickbooks_test_site: 1")

	def test_working_site_is_refused_and_scheduler_turned_back_on(self):
		with mock.patch.object(tg, "is_test_site", return_value=False), \
				mock.patch("frappe.utils.scheduler.enable_scheduler") as enable, mock.patch.object(frappe.db, "commit"):
			with self.assertRaises(SystemExit) as caught:
				run_as_test_runner(False, tg.check_site)
		enable.assert_called_once()
		self.assertIn("not a test site", str(caught.exception))

	def test_scheduler_off_by_the_user_stays_off(self):
		with mock.patch.object(tg, "is_test_site", return_value=False), \
				mock.patch("frappe.utils.scheduler.enable_scheduler") as enable:
			with self.assertRaises(SystemExit):
				run_as_test_runner(True, tg.check_site)
		enable.assert_not_called()

	def test_test_site_passes(self):
		with mock.patch.object(tg, "is_test_site", return_value=True):
			tg.check_site()


class TestBlockedSideEffects(unittest.TestCase):
	def test_enqueue_queues_nothing(self):
		before = len(tg.BLOCKED_JOBS)
		self.assertIs(frappe.enqueue, tg._no_enqueue)
		frappe.enqueue("quickbooks_connector.payments.push.push_in_background", queue="short", payment_entry="PE-X")
		self.assertEqual(len(tg.BLOCKED_JOBS), before + 1)
		self.assertEqual(tg.BLOCKED_JOBS[-1][1]["payment_entry"], "PE-X")

	def test_intuit_call_is_refused(self):
		for url in ("https://sandbox-quickbooks.api.intuit.com/v3/company/1/query",
				"https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer"):
			with self.assertRaisesRegex(RuntimeError, "QuickBooks call blocked in tests"):
				requests.get(url, timeout=1)

	def test_other_hosts_pass_through(self):
		original = mock.Mock(return_value="ok")
		guarded = tg._guarded_request(original)
		self.assertEqual(guarded(None, "GET", "https://example.com/x"), "ok")
		original.assert_called_once()
