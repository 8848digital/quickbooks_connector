"""One QuickBooks push per ERPNext document at a time, and no lost update.

Two problems this module solves (gap audit G2, G3):

- The auto push job and the "Push" button can push the same Payment Entry or
  Journal Entry at the same time. Both see "not in QuickBooks yet" and both
  create a record. hold() takes a Redis lock per document and keeps it until
  the transaction ends, so the second push waits, then sees the first push's
  Entity Map rows (committed) and only updates.
- RQ deduplication drops a new job while the old one is STARTED, but a
  started job may have read the document before the change. queue() skips a
  new job only while the old one is still QUEUED (it reads the committed
  change when it starts). Otherwise it queues a new job.

Example: PE submitted (job queued), user clicks "Push" at once. The button
holds the lock and creates the Payment. The job waits, then finds the
Entity Map row and sends nothing new.
"""

import functools

import frappe
from frappe import _

LOCK_TIMEOUT = 600  # seconds; a crashed worker frees the lock after this
WAIT_SECONDS = 120
JOB_KEY = "quickbooks_push_job:{doctype}:{name}"


class PushBusy(frappe.ValidationError):
	"""Another push of the same document still holds the lock."""


def hold(doctype, name, fresh=True):
	"""
	Take the push lock of one document until the transaction ends.

	Re-entrant in one process. The first lock of a transaction commits once
	(when fresh) so the reads after it see what an earlier push committed:
	the database keeps one snapshot per transaction (REPEATABLE READ).

	Parameters:
		doctype (str, required): "Payment Entry" or "Journal Entry".
		name (str, required): The document name.
		fresh (bool, optional): Commit to get a fresh snapshot. False inside
			document events (a commit there would split the cancel).

	Returns:
		None. Raises PushBusy when the lock is not free after WAIT_SECONDS.
	"""
	__take(f"quickbooks_push_lock:{doctype}:{name}", fresh,
		_("A QuickBooks push of {0} {1} is still running. Try again in a minute.").format(doctype, name))


def hold_pull(entity, qbo_id):
	"""
	Take the pull lock of one QuickBooks record until the transaction ends
	(gap audit #5). Two pulls of the same record (the scheduled pull and
	"Import from QuickBooks") then run one after the other: the second one
	finds the Entity Map row and the id field the first one committed, and
	does not insert a duplicate.

	Parameters:
		entity (str, required): The QuickBooks entity, e.g. "Payment".
		qbo_id (str, required): The QuickBooks id.

	Returns:
		None. Raises PushBusy when the lock is not free after WAIT_SECONDS.
	"""
	__take(f"quickbooks_pull_lock:{entity}:{qbo_id}", True,
		_("A QuickBooks pull of {0} {1} is still running.").format(entity, qbo_id))


def __take(key, fresh, busy_message):
	"""
	Take one Redis lock until the transaction ends (see hold()).

	Parameters:
		key (str, required): The Redis lock key.
		fresh (bool, required): Commit once to get a fresh snapshot.
		busy_message (str, required): The PushBusy message.

	Returns:
		None
	"""
	if frappe.flags.in_test and not frappe.flags.qb_test_push_lock:
		return  # unit tests mock frappe.db: a lock would outlive them
	held = __held()
	if key in held:
		return
	nested = bool(held)
	lock = frappe.cache().lock(key, timeout=LOCK_TIMEOUT, blocking_timeout=WAIT_SECONDS)
	if not lock.acquire(blocking=True):
		raise PushBusy(busy_message)
	if fresh and not nested and not frappe.flags.in_test:  # tests: no commit, keep the test transaction
		frappe.db.commit()
	held[key] = lock
	if not nested:
		frappe.db.after_commit.add(release_all)
		frappe.db.after_rollback.add(release_all)


def release_all():
	"""
	Free every push lock this process holds (transaction committed or rolled back).

	Returns:
		None
	"""
	held = __held()
	for lock in held.values():
		try:
			lock.release()
		except Exception:
			pass  # expired: another process may own the key now
	held.clear()


def queue(doctype, name, method, **kwargs):
	"""
	Queue the background push of a document after the current commit.

	Parameters:
		doctype (str, required): The document type.
		name (str, required): The document name.
		method (str, required): Dotted path of the job.
		kwargs: Keyword arguments of the job.

	Returns:
		None
	"""
	frappe.db.after_commit.add(functools.partial(enqueue_now, doctype, name, method, kwargs))


def enqueue_now(doctype, name, method, kwargs):
	"""
	Queue the push job unless one for this document is still waiting (not
	started). A started job may have read the old document: a new job is
	queued then, never dropped.

	Parameters:
		doctype (str, required): The document type.
		name (str, required): The document name.
		method (str, required): Dotted path of the job.
		kwargs (dict, required): Keyword arguments of the job.

	Returns:
		str: The job id queued, or None when a waiting job covers the change.
	"""
	from frappe.utils.background_jobs import get_job_status
	from rq.job import JobStatus

	key = JOB_KEY.format(doctype=doctype, name=name)
	last = frappe.cache().get_value(key, expires=True)  # expires: never the stale per-request copy
	if last and get_job_status(last) == JobStatus.QUEUED:
		return None
	job_id = f"quickbooks_push_{frappe.scrub(doctype)}_{name}_{frappe.generate_hash(length=8)}"
	frappe.enqueue(method, queue="short", job_id=job_id, **kwargs)
	frappe.cache().set_value(key, job_id, expires_in_sec=3600)
	return job_id


def __held():
	"""
	The push locks this process holds, by Redis key.

	Returns:
		dict: {key: redis Lock}.
	"""
	if not hasattr(frappe.local, "qb_push_locks"):
		frappe.local.qb_push_locks = {}
	return frappe.local.qb_push_locks
