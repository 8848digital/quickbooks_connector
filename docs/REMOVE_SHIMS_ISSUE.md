<!-- Copyright (c) 2026, 8848 Digital LLP and contributors -->
<!-- For license information, please see license.txt -->

# Issue #102: Remove old-path shims

The text of issue #102 on GitHub, the follow-up to #99. Edit it here first, then copy it to the issue.

Follow-up to #99. The sub-package move kept a shim at every old module path so nothing broke during the move: `api.py` and `qb_pull.py` (re-export every name), 46 `qb_*.py`, 4 `reconcile*.py` and `test_guard.py` (each one points the old name at the new module). This issue removes the shims nothing outside the app needs.

Start only after #99 is merged and has been live for one release, so browser pages opened before #99 have been reloaded. (Started on 24 Dec 2026 at the maintainer's request, right after #99 merged: the live site is a test site.)

## Steps

1. **Internal imports.** Switch every import in the app, the patches, the repairs and the tests that still names an old module path to the new path.
   - Test patch targets move to the new paths too (`mock.patch("quickbooks_connector.qb_tax.…")` becomes `mock.patch("quickbooks_connector.tax.payloads.…")`).
   - Local import names stay: `from quickbooks_connector.tax import payloads as qb_tax` already imports the new path, and `qb_tax` is only a name. Renaming them would touch about 520 lines in 114 files for no change in behaviour, and several new modules share a name (`push`, `pull`).
2. **Scheduled jobs.** Move `scheduler_events` in `hooks.py` to the new paths:
   - `api.scheduled_token_refresh` → `core.scheduler.scheduled_token_refresh`
   - `api.scheduled_sync` → `core.scheduler.scheduled_sync`
   - `qb_pull.scheduled_pull` → `pull.run.scheduled_pull`
   - `qb_issues.retry_due` → `core.issues.retry_due`

   Add a `post_model_sync` patch that renames the existing Scheduled Job Type rows to the new method and name, so migrate doesn't create new rows and delete the old ones. The patch must keep `stopped` and `last_execution`, so no job runs twice or is skipped after the deploy. It must also keep the Scheduled Job Log history linked.
3. **Keep only the shims that must stay.**
   - `api.oauth_callback`: the redirect URI registered with Intuit (`/api/method/quickbooks_connector.api.oauth_callback`). `api.py` shrinks to this name.
   - Anything else called from outside the app. Before deleting, search each site's database for stored old paths (`quickbooks_connector.api.`, `quickbooks_connector.qb_`, `quickbooks_connector.reconcile`, `quickbooks_connector.test_guard`) in Server Script, Client Script, Custom HTML Block, Workspace, Number Card, Report, Scheduled Job Type and queued RQ Job. Also check the other apps on the bench for imports.
4. **Delete the other shims** from the top folder: `qb_pull.py`, every `qb_*.py`, `reconcile*.py` and `test_guard.py`.
5. **Tests.**
   - A test fails if any module, patch, repair or test in the app imports or names a removed old path, or if `hooks.py`, `patches.txt` or a JS file names one.
   - `tests/test_old_paths.py` shrinks to the shims that stay (`api.oauth_callback` still whitelisted with guest access).
   - Full suite on qbtest.local.

## Before the deploy

- Drain the queues: no queued RQ job may still name an old path. #99 already enqueues by new paths, so only jobs queued before #99 went live can name old ones.
- `bench execute` lines in the wiki and the go-live runbook already use the new paths (#99). Older notes in `docs/` (manual test logs, plans) keep the old paths as a record and won't run after this change.

## Version

Minor bump: the patch changes Scheduled Job Type rows.
