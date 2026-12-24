# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Move the connector's four Scheduled Job Type rows to the new module paths
(#102).

hooks.py now names the jobs by their new paths. Without this patch, migrate
would add new rows for them and delete the old ones, losing their last run
time, their Stopped flag and the link of their Scheduled Job Log history.

The patch renames each existing row and sets its new method. It runs before
migrate syncs the jobs (post_model_sync), so the sync finds the row by its
new method and keeps it. Last run, Stopped and the log history stay, so no
job runs twice or is skipped.

Preview on a site (changes nothing):
    bench --site <site> execute quickbooks_connector.patches.move_scheduled_jobs.run
"""

import frappe
from frappe.model.rename_doc import rename_doc

DOCTYPE = "Scheduled Job Type"

# old method -> new method
MOVES = (
	("quickbooks_connector.api.scheduled_token_refresh", "quickbooks_connector.core.scheduler.scheduled_token_refresh"),
	("quickbooks_connector.api.scheduled_sync", "quickbooks_connector.core.scheduler.scheduled_sync"),
	("quickbooks_connector.qb_pull.scheduled_pull", "quickbooks_connector.pull.run.scheduled_pull"),
	("quickbooks_connector.qb_issues.retry_due", "quickbooks_connector.core.issues.retry_due"),
)


def execute():
	"""
	Migrate entry point: move every job in MOVES.

	Returns:
		None
	"""
	run(dry_run=0)


def run(dry_run=1):
	"""
	Move every job in MOVES, or with dry_run only say what would happen.

	Args:
		dry_run: 1 (default) changes nothing; 0 renames the rows.

	Returns:
		list[str]: one line per job.
	"""
	return [move(old, new, dry_run) for old, new in MOVES]


def move(old_method, new_method, dry_run=1):
	"""
	Rename the Scheduled Job Type row of old_method to the name Frappe gives
	new_method, and set its method. Fields such as last_execution and stopped
	are kept, and rename_doc points the Scheduled Job Log rows at the new name.

	Args:
		old_method: the dotted path stored on the row today.
		new_method: the dotted path hooks.py names now.
		dry_run: 1 changes nothing.

	Returns:
		str: what was done, or would be done.
	"""
	old = frappe.db.get_value(DOCTYPE, {"method": old_method}, "name")
	if not old:
		return f"{old_method}: no row, nothing to move"
	new = job_name(new_method)
	if new != old and frappe.db.exists(DOCTYPE, new):
		return f"{old}: not moved, a row named {new} exists already; migrate keeps that one"
	if dry_run:
		return f"{old} -> {new} ({__summary(old)}): would move"
	if new != old:
		rename_doc(doctype=DOCTYPE, old=old, new=new, force=True, ignore_permissions=True, show_alert=False, rebuild_search=False)
	frappe.db.set_value(DOCTYPE, new, "method", new_method, update_modified=False)
	return f"{old} -> {new}: moved"


def job_name(method):
	"""
	The name Frappe gives a Scheduled Job Type row (its autoname): the last two
	parts of the method.

	Args:
		method: a dotted path.

	Returns:
		str: for example "issues.retry_due".
	"""
	return ".".join(method.split(".")[-2:])


def __summary(name):
	"""
	Last run, Stopped flag and log count of a row, for the dry run.

	Args:
		name: the Scheduled Job Type name.

	Returns:
		str: a short description.
	"""
	row = frappe.db.get_value(DOCTYPE, name, ["last_execution", "stopped"], as_dict=True)
	logs = frappe.db.count("Scheduled Job Log", {"scheduled_job_type": name})
	return f"last run {row.last_execution or 'never'}, stopped {row.stopped}, {logs} log rows"
