# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""The old module paths are gone (#102), and nothing in the app names them
again.

Until #102 the top folder kept a shim at every module path used before the
sub-package move (#99). Only `quickbooks_connector.api.oauth_callback` stays:
it is the OAuth redirect URI registered with Intuit. Paths named in hooks.py,
patches.txt and the JS files must resolve.
"""

import importlib
import importlib.util
import pathlib
import re
import unittest

import frappe

from quickbooks_connector import hooks
from quickbooks_connector.patches import move_scheduled_jobs

APP = pathlib.Path(__file__).resolve().parents[1]

# the modules removed in #102 (old name -> where the code is now)
REMOVED = {
	"qb_pull": "pull (split)",
	"reconcile": "reports.reconcile",
	"reconcile_net": "reports.net_balances",
	"reconcile_accounts": "reports.account_balances",
	"reconcile_trial_balance": "reports.trial_balance",
	"qb_tax": "tax.payloads",
	"qb_tax_masters": "tax.masters",
	"qb_totals": "tax.totals",
	"qb_masters": "masters.ensure",
	"qb_master_sync": "masters.sync_push",
	"qb_master_push": "masters.push",
	"qb_master_pull": "masters.sync_pull",
	"qb_terms": "masters.terms",
	"qb_item_accounts": "masters.item_accounts",
	"qb_accounts": "masters.accounts",
	"qb_classes": "masters.classes",
	"qb_journal_push": "journals.push",
	"qb_journal_pull": "journals.pull",
	"qb_journal_hooks": "journals.hooks",
	"qb_journal_links": "journals.links",
	"qb_bank_journals": "journals.bank_journals",
	"qb_payment_push": "payments.push",
	"qb_payment_hooks": "payments.hooks",
	"qb_payment_checks": "payments.checks",
	"qb_payments": "payments.pull",
	"qb_payment_relink": "payments.relink",
	"qb_payment_accounts": "payments.accounts",
	"qb_credits": "payments.credits",
	"qb_links": "payments.links",
	"qb_refund_push": "payments.refund_push",
	"qb_transfer_push": "payments.transfer_push",
	"qb_bank_transfers": "payments.bank_transfers",
	"qb_purchase_hooks": "purchases.invoice_hooks",
	"qb_purchase_push": "purchases.expense_push",
	"qb_purchase_order_push": "purchases.order_push",
	"qb_purchase_order_hooks": "purchases.order_hooks",
	"qb_expenses": "purchases.expense_pull",
	"qb_invoice_hooks": "sales.invoice_hooks",
	"qb_sales_receipts": "sales.sales_receipt_pull",
	"qb_sales_receipt_push": "sales.sales_receipt_push",
	"qb_refund_receipts": "sales.refund_receipts",
	"qb_deleted": "pull.deleted",
	"qb_entity_map": "core.entity_map",
	"qb_issues": "core.issues",
	"qb_push_lock": "core.push_lock",
	"qb_push_registry": "core.push_registry",
	"qb_refs": "core.refs",
	"qb_doc_hooks": "core.doc_hooks",
	"qb_address": "core.address",
	"qb_currency": "core.currency",
	"qb_constants": "core.constants",
	"test_guard": "core.test_guard",
}

# registered with Intuit as the OAuth redirect URI: must never change
OAUTH_CALLBACK = "quickbooks_connector.api.oauth_callback"

# an old path written in the app: a removed module, any api name but
# oauth_callback, or an import of api / a removed module
OLD_PATH = re.compile(
	r"quickbooks_connector\.(qb_[a-z_]+|reconcile[a-z_]*|test_guard)\b"
	r"|quickbooks_connector\.api\.(?!oauth_callback\b)[a-z_]+"
	r"|from quickbooks_connector\.api import"
	r"|from quickbooks_connector import [^\n]*\b(api|qb_[a-z_]+|reconcile[a-z_]*|test_guard)\b"
)

# files that name the old paths as data, on purpose
OLD_PATHS_ALLOWED = {
	"tests/test_old_paths.py",
	"patches/move_scheduled_jobs.py",
	"tests/patches/test_move_scheduled_jobs.py",
}


def _resolve(path):
	"""The object a dotted path names, imported the way frappe does."""
	module, _, name = path.rpartition(".")
	return getattr(importlib.import_module(module), name)


def _hook_paths(value):
	"""Every dotted string inside a hooks.py value (str, list or dict)."""
	if isinstance(value, str):
		return [value] if value.startswith("quickbooks_connector.") else []
	if isinstance(value, dict):
		return [p for v in value.values() for p in _hook_paths(v)]
	if isinstance(value, (list, tuple)):
		return [p for v in value for p in _hook_paths(v)]
	return []


def _app_files():
	"""Every .py, .js, .json and .html file of the app, plus patches.txt."""
	for path in APP.rglob("*"):
		if path.suffix not in (".py", ".js", ".json", ".html") and path.name != "patches.txt":
			continue
		if {"node_modules", "dist", "__pycache__"} & set(path.parts):
			continue
		yield path


class TestOldPathsRemoved(unittest.TestCase):
	def test_old_modules_are_gone(self):
		for old in REMOVED:
			with self.subTest(old=old):
				self.assertFalse((APP / f"{old}.py").exists())
				self.assertIsNone(importlib.util.find_spec(f"quickbooks_connector.{old}"))

	def test_api_keeps_only_oauth_callback(self):
		from quickbooks_connector import api
		from quickbooks_connector.core import oauth

		names = {n for n in vars(api) if not n.startswith("__")}
		self.assertEqual(names, {"oauth_callback"})
		self.assertIs(api.oauth_callback, oauth.oauth_callback)

	def test_oauth_callback_keeps_its_path(self):
		fn = _resolve(OAUTH_CALLBACK)
		self.assertIn(fn, frappe.whitelisted)
		self.assertIn(fn, frappe.guest_methods)

	def test_no_old_path_named_in_the_app(self):
		found = []
		for path in _app_files():
			rel = path.relative_to(APP).as_posix()
			if rel in OLD_PATHS_ALLOWED:
				continue
			for number, line in enumerate(path.read_text(errors="ignore").splitlines(), 1):
				if OLD_PATH.search(line):
					found.append(f"{rel}:{number}: {line.strip()}")
		self.assertEqual(found, [], "use the new module path (see docs/wiki/developer-reference.md)")

	def test_the_guard_catches_old_paths(self):
		for line in (
			"from quickbooks_connector.qb_tax import x",
			"from quickbooks_connector import api",
			"from quickbooks_connector import hooks, qb_issues",
			'mock.patch("quickbooks_connector.qb_issues.record_failure")',
			'"quickbooks_connector.api.scheduled_sync"',
			"quickbooks_connector.reconcile_net.run",
			"from quickbooks_connector.api import oauth_callback",
		):
			with self.subTest(line=line):
				self.assertTrue(OLD_PATH.search(line))
		for line in (
			"from quickbooks_connector.core import test_guard",
			"/api/method/quickbooks_connector.api.oauth_callback",
			"from quickbooks_connector.core import issues as qb_issues",
			'PREFIX = "qb_push_registry"',
		):
			with self.subTest(line=line):
				self.assertFalse(OLD_PATH.search(line))


class TestCurrentPaths(unittest.TestCase):
	def test_hooks_paths_resolve(self):
		paths = []
		for key in ("doc_events", "scheduler_events", "before_tests", "after_install", "after_uninstall", "commands"):
			paths += _hook_paths(getattr(hooks, key, None))
		self.assertGreater(len(paths), 30)
		for path in paths:
			with self.subTest(path=path):
				self.assertTrue(callable(_resolve(path)))

	def test_scheduled_jobs_match_the_patch(self):
		scheduled = set(_hook_paths(hooks.scheduler_events))
		self.assertEqual(scheduled, {new for _old, new in move_scheduled_jobs.MOVES})

	def test_patches_resolve(self):
		lines = (APP / "patches.txt").read_text().splitlines()
		patches = [line.split()[0] for line in lines if line.strip().startswith("quickbooks_connector.")]
		self.assertTrue(patches)
		for path in patches:
			with self.subTest(path=path):
				self.assertTrue(callable(importlib.import_module(path).execute))

	def test_browser_methods_resolve_and_are_whitelisted(self):
		found = set()
		for path in APP.rglob("*.js"):
			if "node_modules" in path.parts or "dist" in path.parts:
				continue
			text = path.read_text()
			found |= set(re.findall(r"[\"'`](quickbooks_connector\.[a-z_.]+\.[a-z_]+)[\"'`]", text))
			for prefix in re.findall(r"`(quickbooks_connector\.[a-z_.]+)\.\$\{", text):
				found |= {f"{prefix}.{m}" for m in ("retry_issue", "mark_resolved", "ignore_issue")}
		self.assertGreater(len(found), 30)
		for path in sorted(found):
			with self.subTest(path=path):
				self.assertIn(_resolve(path), frappe.whitelisted)
