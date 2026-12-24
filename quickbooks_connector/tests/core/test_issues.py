"""QuickBooks Sync Issues. Uses the site database with test-only ids that are
removed afterwards; QuickBooks is never called."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.utils import add_to_date, get_datetime, now_datetime

from quickbooks_connector.core import issues as qi

T = "TISSUE-"


def issues(**filters):
	return frappe.get_all(qi.DOCTYPE, filters={"qbo_id": ["like", f"{T}%"], **filters},
		fields=["name", "resolution", "status", "error_type", "attempts", "next_retry_at", "message", "direction"])


class Base(unittest.TestCase):
	def tearDown(self):
		frappe.db.rollback()
		for name in frappe.get_all(qi.DOCTYPE, filters={"qbo_id": ["like", f"{T}%"]}, pluck="name") + \
				frappe.get_all(qi.DOCTYPE, filters={"reference_name": ["like", f"{T}%"]}, pluck="name"):
			frappe.delete_doc(qi.DOCTYPE, name, force=True, ignore_permissions=True)
		frappe.db.commit()


class TestRecordAndResolve(Base):
	def test_one_open_issue_per_record_with_backoff(self):
		for i in range(1, 8):
			qi.record_failure("Pull", "QuickBooks error 6000: boom", entity="Invoice", qbo_id=f"{T}1")
			rows = issues()
			self.assertEqual(len(rows), 1)
			self.assertEqual(rows[0].attempts, i)
			if i <= len(qi.BACKOFF_MINUTES):
				wait = (get_datetime(rows[0].next_retry_at) - now_datetime()).total_seconds() / 60
				self.assertAlmostEqual(wait, qi.BACKOFF_MINUTES[i - 1], delta=1)
			else:
				self.assertIsNone(rows[0].next_retry_at)  # waits for a manual Retry

	def test_resolve_then_new_failure_opens_new_issue(self):
		qi.record_failure("Pull", "boom", entity="Bill", qbo_id=f"{T}2")
		qi.resolve("Pull", entity="Bill", qbo_id=f"{T}2")
		self.assertEqual(issues()[0].resolution, "Resolved")
		self.assertEqual(issues()[0].status, "Success")
		qi.record_failure("Pull", "boom again", entity="Bill", qbo_id=f"{T}2")
		self.assertEqual(sorted(r.resolution for r in issues()), ["Open", "Resolved"])

	def test_push_issue_keyed_by_document(self):
		qi.record_failure("Push", "QuickBooks error 6240: Duplicate Name", reference_doctype="Sales Invoice",
			reference_name=f"{T}SINV", entity="Invoice", qbo_id=None)
		qi.record_failure("Push", "again", reference_doctype="Sales Invoice", reference_name=f"{T}SINV")
		rows = frappe.get_all(qi.DOCTYPE, filters={"reference_name": f"{T}SINV"}, fields=["attempts", "resolution"])
		self.assertEqual([(r.attempts, r.resolution) for r in rows], [(2, "Open")])
		qi.resolve("Push", reference_doctype="Sales Invoice", reference_name=f"{T}SINV")
		self.assertEqual(frappe.db.get_value(qi.DOCTYPE, {"reference_name": f"{T}SINV"}, "resolution"), "Resolved")

	def test_survives_rollback(self):
		frappe.db.commit()
		qi.record_failure("Pull", "Closed accounting period", entity="Invoice", qbo_id=f"{T}3")
		frappe.db.rollback()
		rows = issues()
		self.assertEqual(len(rows), 1)
		self.assertEqual((rows[0].status, rows[0].error_type), ("Validation Error", "Closed Period"))

	def test_record_never_raises(self):
		with mock.patch.object(qi, "_upsert", side_effect=Exception("db down")), mock.patch.object(frappe, "log_error"):
			self.assertIsNone(qi.record_failure("Pull", "x", entity="Invoice", qbo_id=f"{T}4"))


class TestConflictIssues(Base):
	def test_conflict_issue_is_kept_apart_and_never_auto_resolved(self):
		doc = dict(reference_doctype="Customer", reference_name=f"{T}CUST", entity="Customer", qbo_id=None)
		qi.record_failure("Push", "both changed", status="Partial", error_type="Conflict", **doc)
		qi.record_failure("Push", "QuickBooks error 6000: boom", **doc)
		qi.resolve("Push", reference_doctype="Customer", reference_name=f"{T}CUST")
		rows = frappe.get_all(qi.DOCTYPE, filters={"reference_name": f"{T}CUST"}, fields=["error_type", "resolution"])
		self.assertEqual(sorted((r.error_type, r.resolution) for r in rows), [("API Error", "Resolved"), ("Conflict", "Open")])


class TestClassify(unittest.TestCase):
	def test_cases(self):
		cases = {
			"Cannot create accounting entries against a closed accounting period": ("Validation Error", "Closed Period"),
			"Network error while calling QuickBooks: Read timed out": ("Error", "API Error"),
			"QuickBooks error 5010: Stale Object Error": ("Error", "Stale Object"),
			"QuickBooks error 6240: Duplicate Name Exists Error": ("Error", "API Error"),
			"Could not create Customer Bay (see Error Log)": ("Validation Error", "Missing Mapping"),
			"Total check: QuickBooks total is 10 but ERPNext grand total is 9": ("Partial", "Total Mismatch"),
			"Edited in QuickBooks (lines) but it has payments: amend it manually.": ("Partial", "Has Payments"),
			"Posting Date cannot be empty": ("Validation Error", "Validation"),
		}
		for message, expected in cases.items():
			self.assertEqual(qi.classify(message), expected, message)


class TestTrackPush(Base):
	def test_failure_recorded_and_success_resolves(self):
		calls = {"fail": True}

		@qi.track_push("Sales Invoice")
		def push(name):
			if calls["fail"]:
				frappe.throw("QuickBooks error 2020: Required param missing")
			return {"success": True}

		with self.assertRaises(frappe.ValidationError):
			push(f"{T}S1")
		self.assertEqual(frappe.db.get_value(qi.DOCTYPE, {"reference_name": f"{T}S1"}, "resolution"), "Open")
		calls["fail"] = False
		push(f"{T}S1")
		self.assertEqual(frappe.db.get_value(qi.DOCTYPE, {"reference_name": f"{T}S1"}, "resolution"), "Resolved")

	def test_failed_result_dict_recorded(self):
		@qi.track_push("Purchase Invoice")
		def push(name):
			return {"success": False, "error": "QB Error: something"}

		push(f"{T}P1")
		self.assertEqual(frappe.db.get_value(qi.DOCTYPE, {"reference_name": f"{T}P1"}, "message"), "QB Error: something")

	def test_only_outermost_call_records(self):
		@qi.track_push("Sales Invoice")
		def inner(name):
			frappe.throw("boom")

		@qi.track_push("Sales Invoice")
		def outer(name):
			try:
				inner(name)
			except frappe.ValidationError:
				return {"success": False, "error": "boom"}

		outer(f"{T}S2")
		self.assertEqual(frappe.db.get_value(qi.DOCTYPE, {"reference_name": f"{T}S2"}, "attempts"), 1)


class TestPullIntegration(Base):
	def _ctx(self):
		from quickbooks_connector.pull import specs as pull_specs
		from quickbooks_connector.pull import context as pull_context

		return pull_specs, pull_context.PullContext(mock.MagicMock(), SimpleNamespace(company="C"))

	def test_failed_pull_opens_issue_and_later_success_resolves(self):
		pull_specs, ctx = self._ctx()
		record = {"Id": f"{T}10", "DocNumber": "Q-10"}
		with mock.patch("quickbooks_connector.core.sync_log.log_action"):
			ctx.run_in_savepoint("Invoice", record, lambda: frappe.throw("Closed accounting period"))
			row = issues()[0]
			self.assertEqual((row.direction, row.resolution, row.error_type), ("Pull", "Open", "Closed Period"))
			ctx.run_in_savepoint("Invoice", record, lambda: None)
		self.assertEqual(issues()[0].resolution, "Resolved")

	def test_ignored_record_is_skipped_without_new_issue_and_cursor_moves(self):
		pull_specs, ctx = self._ctx()
		record = {"Id": f"{T}12", "DocNumber": "Q-12", "MetaData": {"LastUpdatedTime": "2026-10-31T10:00:00-07:00"}}
		with mock.patch("quickbooks_connector.core.sync_log.log_action"):
			ctx.run_in_savepoint("Invoice", record, lambda: frappe.throw("Item not found"))
			qi._close(issues()[0].name, "Ignored")
			ctx = self._ctx()[1]
			ctx.run_in_savepoint("Invoice", record, lambda: frappe.throw("Item not found"))
		self.assertEqual([r.resolution for r in issues()], ["Ignored"])
		self.assertEqual((ctx.failed, len(ctx.skipped)), ([], 1))
		self.assertIn("skipped (ignored", ctx.skipped[0]["reason"])
		started = now_datetime()
		self.assertEqual(ctx.next_cursor(started), started)

	def test_ignored_master_is_skipped_without_new_issue(self):
		from quickbooks_connector.pull import run as pull_run

		record = {"Id": f"{T}13", "DisplayName": "X"}
		with mock.patch("quickbooks_connector.masters.party_pull.create_or_update_customer", side_effect=Exception("boom"), create=True):
			self.assertEqual(pull_run.pull_master("Customer", record, "create_or_update_customer"), "failed")
			qi._close(issues()[0].name, "Ignored")
			self.assertEqual(pull_run.pull_master("Customer", record, "create_or_update_customer"), "skipped")
		self.assertEqual([r.resolution for r in issues()], ["Ignored"])

	def test_partial_stays_open(self):
		pull_specs, ctx = self._ctx()
		record = {"Id": f"{T}11", "DocNumber": "Q-11"}
		ctx.run_in_savepoint("Bill", record, lambda: ctx.partial(pull_specs.SPECS["Bill"], record, "PINV-X", "Total check: mismatch", "Total Mismatch"))
		row = issues()[0]
		self.assertEqual((row.resolution, row.status, row.error_type), ("Open", "Partial", "Total Mismatch"))


class TestRetryDue(Base):
	def test_only_due_issues_retried_and_setting_respected(self):
		qi.record_failure("Pull", "boom", entity="Invoice", qbo_id=f"{T}20")
		qi.record_failure("Pull", "boom", entity="Invoice", qbo_id=f"{T}21")  # next retry in 1 minute
		due = frappe.db.get_value(qi.DOCTYPE, {"qbo_id": f"{T}20"})
		later = frappe.db.get_value(qi.DOCTYPE, {"qbo_id": f"{T}21"})
		frappe.db.set_value(qi.DOCTYPE, due, "next_retry_at", add_to_date(now_datetime(), minutes=-1))
		settings = SimpleNamespace(is_connected=1, get=lambda k: 1)
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=settings), \
			mock.patch.object(qi, "_retry") as retry, mock.patch.object(qi, "RETRY_BATCH", 500):
			qi.retry_due()
		retried = [c.args[0] for c in retry.call_args_list]
		self.assertIn(due, retried)
		self.assertNotIn(later, retried)
		settings.get = lambda k: 0
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=settings), mock.patch.object(qi, "_retry") as retry:
			qi.retry_due()
		retry.assert_not_called()


class TestFailedRetryIsCounted(Base):
	def test_failed_retry_moves_next_retry_at(self):
		# #28: a retry that raises used to keep next_retry_at in the past: retried every 5 minutes for ever
		qi.record_failure("Push", "boom", entity="JournalEntry", qbo_id=f"{T}30")
		name = frappe.db.get_value(qi.DOCTYPE, {"qbo_id": f"{T}30"})
		frappe.db.set_value(qi.DOCTYPE, name, "next_retry_at", add_to_date(now_datetime(), minutes=-1))
		frappe.db.commit()
		settings = SimpleNamespace(is_connected=1, get=lambda k: 1)
		real_get_all = frappe.get_all

		def only_this_issue(doctype, *args, **kwargs):
			# retry_due must see only the test issue: real due issues on the site stay untouched
			if doctype == qi.DOCTYPE and kwargs.get("pluck") == "name":
				return [name]
			return real_get_all(doctype, *args, **kwargs)

		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=settings), \
				mock.patch.object(frappe, "get_all", side_effect=only_this_issue), \
				mock.patch.object(qi, "_retry", side_effect=frappe.ValidationError("more credits than bills due")):
			qi.retry_due()
		row = issues(name=name)[0]
		self.assertEqual(row.attempts, 2)
		self.assertGreater(get_datetime(row.next_retry_at), now_datetime())
		self.assertIn("more credits", row.message)

	def test_issue_without_next_retry_is_not_retried(self):
		# #28: Frappe compared an empty next_retry_at as 0001-01-01: due every 5 minutes
		qi.record_failure("Push", "boom", entity="JournalEntry", qbo_id=f"{T}32")
		qi.record_failure("Push", "boom", entity="JournalEntry", qbo_id=f"{T}33")
		paused = frappe.db.get_value(qi.DOCTYPE, {"qbo_id": f"{T}32"})
		due = frappe.db.get_value(qi.DOCTYPE, {"qbo_id": f"{T}33"})
		frappe.db.set_value(qi.DOCTYPE, paused, "next_retry_at", None)
		frappe.db.set_value(qi.DOCTYPE, due, "next_retry_at", add_to_date(now_datetime(), minutes=-1))
		settings = SimpleNamespace(is_connected=1, get=lambda k: 1)
		with mock.patch("quickbooks_connector.core.settings.get_settings", return_value=settings), \
				mock.patch.object(qi, "_retry") as retry, mock.patch.object(qi, "_count_if_still_due"), \
				mock.patch.object(qi, "RETRY_BATCH", 500):
			qi.retry_due()
		retried = [c.args[0] for c in retry.call_args_list]
		self.assertIn(due, retried)
		self.assertNotIn(paused, retried)

	def test_retry_without_error_that_stays_open_moves_next_retry(self):
		qi.record_failure("Push", "boom", entity="JournalEntry", qbo_id=f"{T}34")
		name = frappe.db.get_value(qi.DOCTYPE, {"qbo_id": f"{T}34"})
		frappe.db.set_value(qi.DOCTYPE, name, "next_retry_at", add_to_date(now_datetime(), minutes=-1))
		qi._count_if_still_due(name, now_datetime())
		row = issues(name=name)[0]
		self.assertEqual((row.attempts, row.message), (2, "boom"))
		self.assertGreater(get_datetime(row.next_retry_at), now_datetime())

	def test_after_the_last_step_no_automatic_retry(self):
		qi.record_failure("Push", "boom", entity="JournalEntry", qbo_id=f"{T}31")
		name = frappe.db.get_value(qi.DOCTYPE, {"qbo_id": f"{T}31"})
		frappe.db.set_value(qi.DOCTYPE, name, {"attempts": len(qi.BACKOFF_MINUTES),
			"next_retry_at": add_to_date(now_datetime(), minutes=-1)})
		frappe.db.commit()
		qi._count_failed_retry(name, frappe.ValidationError("still failing"))
		self.assertIsNone(issues(name=name)[0].next_retry_at)


class TestDashboardData(Base):
	def test_open_issue_counted_and_listed(self):
		qi.record_failure("Pull", "Closed accounting period", entity="Invoice", qbo_id=f"{T}30", doc_number="Q-30")
		data = qi.get_dashboard_data()
		mine = [i for i in data["issues"] if i.qbo_id == f"{T}30"]
		self.assertEqual(len(mine), 1)
		self.assertGreaterEqual(data["open_total"], 1)
		self.assertGreaterEqual(data["by_type"].get("Closed Period", 0), 1)
		self.assertGreaterEqual(data["by_entity"].get("Invoice", 0), 1)
		self.assertIsNotNone(data["next_retry_at"])
		self.assertIn("last_pull_at", data["settings"])

	def test_page_script_loads(self):
		page = frappe.get_doc("Page", "quickbooks-dashboard")
		page.load_assets()
		self.assertIn("class QuickBooksDashboard", page.script)


class TestPartialStaysOpenOnSkip(Base):
	def test_skip_does_not_resolve_partial_but_real_sync_does(self):
		from quickbooks_connector.pull import context as pull_context
		from quickbooks_connector.pull import specs as pull_specs

		ctx = pull_context.PullContext(mock.MagicMock(), SimpleNamespace(company="C"))
		spec = pull_specs.SPECS["Bill"]
		record = {"Id": f"{T}40", "DocNumber": "Q-40"}
		ctx.run_in_savepoint("Bill", record, lambda: ctx.partial(spec, record, "PINV-X", "Edited in QuickBooks, has payments", "Has Payments"))
		# next pull: record unchanged -> skipped
		ctx.run_in_savepoint("Bill", record, lambda: ctx.note("skipped", "Bill", record, "already in ERPNext"))
		self.assertEqual(issues()[0].resolution, "Open")
		# a real sync (e.g. amended later) resolves it
		ctx.run_in_savepoint("Bill", record, lambda: ctx.note("updated", "Bill", record, "amended"))
		self.assertEqual(issues()[0].resolution, "Resolved")

	def test_skip_still_resolves_a_failure(self):
		from quickbooks_connector.pull import context as pull_context

		ctx = pull_context.PullContext(mock.MagicMock(), SimpleNamespace(company="C"))
		record = {"Id": f"{T}41", "DocNumber": "Q-41"}
		with mock.patch("quickbooks_connector.core.sync_log.log_action"):
			ctx.run_in_savepoint("Bill", record, lambda: frappe.throw("Network error while calling QuickBooks"))
		ctx.run_in_savepoint("Bill", record, lambda: ctx.note("skipped", "Bill", record, "already in ERPNext"))
		self.assertEqual(issues()[0].resolution, "Resolved")
