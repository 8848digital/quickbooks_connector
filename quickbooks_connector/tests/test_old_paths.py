# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Every dotted path used before the sub-package move (#99) still works.

Old module paths are kept as shims, so hooks, scheduled jobs, browser code
cached before an update, the OAuth redirect URI registered with Intuit and
`bench execute` commands in the runbooks keep resolving. Paths named in
hooks.py, patches.txt and the JS files must resolve too.
"""

import importlib
import pathlib
import re
import sys
import unittest

import frappe

from quickbooks_connector import hooks

APP = pathlib.Path(__file__).resolve().parents[1]

# old module -> new module, for every module that moved as a whole
MOVED = {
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

# methods the browser called before the move (a page loaded before an update
# keeps calling these until it is reloaded)
OLD_BROWSER_METHODS = """
api.bulk_push_purchase_invoices api.bulk_push_sales_invoices api.clear_sync_logs api.disconnect
api.get_authorization_url api.get_company_info api.get_master_sync_counts api.get_sync_status
api.get_us_tax_codes api.manual_amend_bill api.manual_amend_invoice api.manual_create_credit_memo
api.manual_create_vendor_credit api.push_purchase_invoice_to_quickbooks api.push_sales_invoice_to_quickbooks
api.refresh_tokens api.sync_accounts api.sync_all api.sync_bill_payments api.sync_customers api.sync_items
api.sync_payments api.sync_suppliers api.test_connection api.two_way_master_sync
qb_issues.get_dashboard_data qb_issues.quickbooks_url qb_issues.retry_all_failed qb_issues.retry_issue
qb_issues.mark_resolved qb_issues.ignore_issue
qb_journal_hooks.push_journal_entry qb_payment_push.bulk_push_payment_entries qb_payment_push.push_payment_entry
qb_pull.pull_invoices qb_pull.start_import qb_purchase_order_hooks.bulk_push_purchase_orders
qb_purchase_order_hooks.push_purchase_order qb_tax_masters.start_sync
""".split()

# registered with Intuit as the OAuth redirect URI: must never change
OAUTH_CALLBACK = "quickbooks_connector.api.oauth_callback"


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


class TestOldModulePaths(unittest.TestCase):
	def test_moved_modules_are_the_same_object(self):
		for old, new in MOVED.items():
			with self.subTest(old=old):
				before = importlib.import_module(f"quickbooks_connector.{old}")
				self.assertIs(before, importlib.import_module(f"quickbooks_connector.{new}"))
				self.assertIs(sys.modules[f"quickbooks_connector.{old}"], before)

	def test_split_modules_reexport_every_name(self):
		from quickbooks_connector import api, qb_pull

		for shim in (api, qb_pull):
			names = [n for n in vars(shim) if not n.startswith("__")]
			self.assertGreater(len(names), 20)
			for name in names:
				value = getattr(shim, name)
				home = getattr(value, "__module__", None)
				if callable(value) and home and home.startswith("quickbooks_connector.") and home != shim.__name__:
					with self.subTest(path=f"{shim.__name__}.{name}"):
						self.assertIs(getattr(sys.modules[home], value.__name__), value)

	def test_old_browser_methods_stay_whitelisted(self):
		for path in OLD_BROWSER_METHODS:
			with self.subTest(path=path):
				fn = _resolve(f"quickbooks_connector.{path}")
				self.assertIn(fn, frappe.whitelisted)

	def test_oauth_callback_keeps_its_path(self):
		fn = _resolve(OAUTH_CALLBACK)
		self.assertIn(fn, frappe.whitelisted)
		self.assertIn(fn, frappe.guest_methods)


class TestCurrentPaths(unittest.TestCase):
	def test_hooks_paths_resolve(self):
		paths = []
		for key in ("doc_events", "scheduler_events", "before_tests", "after_install", "after_uninstall", "commands"):
			paths += _hook_paths(getattr(hooks, key, None))
		self.assertGreater(len(paths), 30)
		for path in paths:
			with self.subTest(path=path):
				self.assertTrue(callable(_resolve(path)))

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
