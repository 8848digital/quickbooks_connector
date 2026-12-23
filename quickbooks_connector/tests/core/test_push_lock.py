"""One push per document at a time, and queued pushes never dropped
(qb_push_lock, gap audit G2 / G3). Redis is real; jobs and QuickBooks are mocked."""

import unittest
from unittest import mock

import frappe
from rq.job import JobStatus

from quickbooks_connector.core import push_lock as qb_push_lock

JOB = "quickbooks_connector.payments.push.push_in_background"


class TestQueue(unittest.TestCase):
	def setUp(self):
		frappe.cache().delete_value(qb_push_lock.JOB_KEY.format(doctype="Payment Entry", name="PE-LOCK-1"))

	def __enqueue(self, last_status):
		with mock.patch("frappe.utils.background_jobs.get_job_status", return_value=last_status), \
			mock.patch.object(frappe, "enqueue") as enqueue:
			job_id = qb_push_lock.enqueue_now("Payment Entry", "PE-LOCK-1", JOB, {"payment_entry": "PE-LOCK-1"})
		return job_id, enqueue

	def test_first_change_queues_a_job(self):
		job_id, enqueue = self.__enqueue(None)
		self.assertTrue(job_id)
		self.assertEqual(enqueue.call_args.kwargs["payment_entry"], "PE-LOCK-1")
		self.assertNotIn("deduplicate", enqueue.call_args.kwargs)

	def test_change_while_the_job_waits_is_covered_by_it(self):
		self.__enqueue(None)
		job_id, enqueue = self.__enqueue(JobStatus.QUEUED)
		self.assertIsNone(job_id)
		enqueue.assert_not_called()

	def test_change_while_the_job_runs_queues_another_one(self):
		first, _e = self.__enqueue(None)
		second, enqueue = self.__enqueue(JobStatus.STARTED)
		enqueue.assert_called_once()
		self.assertNotEqual(first, second)

	def test_queue_waits_for_the_commit(self):
		with mock.patch.object(frappe.db, "after_commit") as after_commit, mock.patch.object(frappe, "enqueue") as enqueue:
			qb_push_lock.queue("Payment Entry", "PE-LOCK-1", JOB, payment_entry="PE-LOCK-1")
		after_commit.add.assert_called_once()
		enqueue.assert_not_called()


class TestHold(unittest.TestCase):
	def setUp(self):
		frappe.flags.qb_test_push_lock = True
		qb_push_lock.release_all()

	def tearDown(self):
		qb_push_lock.release_all()
		frappe.flags.qb_test_push_lock = False

	def test_second_holder_waits_then_fails_while_the_first_holds(self):
		other = frappe.cache().lock("quickbooks_push_lock:Payment Entry:PE-LOCK-2", timeout=30)
		self.assertTrue(other.acquire(blocking=False))  # another worker holds it
		try:
			with mock.patch.object(qb_push_lock, "WAIT_SECONDS", 1), self.assertRaises(qb_push_lock.PushBusy):
				qb_push_lock.hold("Payment Entry", "PE-LOCK-2")
		finally:
			other.release()

	def test_reentrant_and_freed_at_transaction_end(self):
		qb_push_lock.hold("Payment Entry", "PE-LOCK-3")
		qb_push_lock.hold("Payment Entry", "PE-LOCK-3")  # nested push of the same document
		probe = frappe.cache().lock("quickbooks_push_lock:Payment Entry:PE-LOCK-3", timeout=5)
		self.assertFalse(probe.acquire(blocking=False))
		qb_push_lock.release_all()  # what commit / rollback runs
		self.assertTrue(probe.acquire(blocking=False))
		probe.release()

	def test_push_takes_the_lock_before_reading_the_document(self):
		from quickbooks_connector.payments import push as qb_payment_push

		order = []
		with mock.patch.object(qb_push_lock, "hold", side_effect=lambda *a, **k: order.append("hold")), \
			mock.patch.object(frappe, "get_doc", side_effect=lambda *a, **k: order.append("read") or (_ for _ in ()).throw(RuntimeError("stop"))), \
			mock.patch("quickbooks_connector.core.issues._push_failed"):
			with self.assertRaises(RuntimeError):
				qb_payment_push.push("PE-LOCK-4")
		self.assertEqual(order, ["hold", "read"])

	def test_busy_job_is_queued_again_not_dropped(self):
		from quickbooks_connector.payments import push as qb_payment_push

		with mock.patch.object(qb_payment_push, "push", side_effect=qb_push_lock.PushBusy("busy")), \
			mock.patch.object(qb_push_lock, "enqueue_now") as again, mock.patch.object(frappe.db, "rollback"), \
			mock.patch.object(frappe.db, "commit"):
			qb_payment_push.push_in_background("PE-LOCK-5")
		self.assertEqual(again.call_args.args[:2], ("Payment Entry", "PE-LOCK-5"))


class TestLatestRows(unittest.TestCase):
	def test_locking_read_returns_the_same_rows(self):
		from quickbooks_connector.core import entity_map as qb_entity_map

		name = f"PE-LOCK-ROWS-{frappe.generate_hash(length=6)}"  # its own rows: no site data needed
		for qbo_id, role in (("8101", "Main"), ("8102", "Deduction")):
			row = frappe.get_doc({"doctype": "QuickBooks Entity Map", "realm_id": qb_entity_map.realm_id(),
				"qbo_entity": "Payment", "qbo_id": qbo_id, "reference_doctype": "Payment Entry", "reference_name": name,
				"origin": "ERPNext", "status": "Linked", "link_role": role})
			row.flags.ignore_links = True
			row.insert(ignore_permissions=True)
		plain = qb_entity_map.rows_for_document("Payment Entry", name)
		self.assertEqual(len(plain), 2)
		latest = qb_entity_map.rows_for_document("Payment Entry", name, latest=True)
		self.assertEqual([(r.qbo_entity, r.qbo_id, r.link_role) for r in plain], [(r.qbo_entity, r.qbo_id, r.link_role) for r in latest])
		frappe.db.rollback()  # free the row locks


class TestPullGuard(unittest.TestCase):
	"""Gap audit #5: one pull of a QuickBooks record at a time; the linked
	lookups also read the Entity Map."""

	def setUp(self):
		frappe.flags.qb_test_push_lock = True
		qb_push_lock.release_all()

	def tearDown(self):
		qb_push_lock.release_all()
		frappe.flags.qb_test_push_lock = False

	def test_busy_record_is_failed_without_running_and_keeps_the_cursor(self):
		from types import SimpleNamespace

		from quickbooks_connector.pull import context as pull_context

		ctx = pull_context.PullContext(mock.MagicMock(), SimpleNamespace(company="C"))
		record = {"Id": "PULL-LOCK-1", "MetaData": {"LastUpdatedTime": "2026-12-01T10:00:00-08:00"}}
		other = frappe.cache().lock("quickbooks_pull_lock:Payment:PULL-LOCK-1", timeout=30)
		self.assertTrue(other.acquire(blocking=False))  # the other pull holds it
		ran = []
		try:
			with mock.patch.object(qb_push_lock, "WAIT_SECONDS", 1), mock.patch("quickbooks_connector.core.issues.record_failure") as issue:
				ctx.run_in_savepoint("Payment", record, lambda: ran.append(1))
		finally:
			other.release()
		self.assertEqual((ran, len(ctx.failed)), ([], 1))
		issue.assert_not_called()
		self.assertLess(ctx.next_cursor(frappe.utils.now_datetime()), frappe.utils.get_datetime("2026-12-02"))

	def test_pull_holds_the_record_lock_while_it_applies(self):
		from types import SimpleNamespace

		from quickbooks_connector.pull import context as pull_context

		ctx = pull_context.PullContext(mock.MagicMock(), SimpleNamespace(company="C"))
		probe = frappe.cache().lock("quickbooks_pull_lock:Purchase:PULL-LOCK-2", timeout=5)
		held = []
		with mock.patch.object(frappe.db, "commit"):
			ctx.run_in_savepoint("Purchase", {"Id": "PULL-LOCK-2"}, lambda: held.append(probe.acquire(blocking=False)))
		self.assertEqual(held, [False])

	def test_linked_lookups_fall_back_to_the_entity_map(self):
		from quickbooks_connector.core import entity_map as qb_entity_map
		from quickbooks_connector.purchases import expense_pull as qb_expenses
		from quickbooks_connector.journals import pull as qb_journal_pull

		row = frappe._dict(status="Linked", reference_doctype="Journal Entry", reference_name="JE-X")
		with mock.patch.object(frappe.db, "get_value", side_effect=lambda dt, f, *a, **k: 1 if dt == "Journal Entry" and f == "JE-X" else None), \
			mock.patch.object(qb_entity_map, "get", return_value=row):
			self.assertEqual(qb_expenses.linked("9"), ("Journal Entry", "JE-X", 1))
			self.assertEqual(qb_journal_pull.linked("9"), ("JE-X", 1))
		row.status = "Unlinked"
		with mock.patch.object(frappe.db, "get_value", return_value=None), mock.patch.object(qb_entity_map, "get", return_value=row):
			self.assertIsNone(qb_journal_pull.linked("9"))
