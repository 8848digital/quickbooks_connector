"""Phase 0 bug-fix tests (docs/TWO_WAY_SYNC_PLAN.md §1.5). QuickBooks is mocked."""

import pathlib
import re
import unittest

from quickbooks_connector.qb_constants import MINOR_VERSION

PACKAGE = pathlib.Path(__file__).resolve().parents[1]


class TestMinorVersion(unittest.TestCase):
	def test_constant_is_75(self):
		self.assertEqual(MINOR_VERSION, 75)

	def test_no_hard_coded_minorversion(self):
		pattern = re.compile(r"""minorversion["']?\s*[:=]\s*["']?\d""")
		offenders = []
		for path in PACKAGE.glob("*.py"):
			for no, line in enumerate(path.read_text().splitlines(), 1):
				if pattern.search(line):
					offenders.append(f"{path.name}:{no}: {line.strip()}")
		self.assertEqual(offenders, [], "use qb_constants.MINOR_VERSION")


class TestLogActionDoesNotCommit(unittest.TestCase):
	"""P0-2: log_action() must not commit the caller's transaction, and its
	entries must survive a rollback of that transaction."""

	ACTION = "Phase0 log test"

	def tearDown(self):
		import frappe

		frappe.db.delete("Quickbooks Sync Log", {"action": ["like", f"{self.ACTION}%"]})
		frappe.db.commit()

	def test_no_commit(self):
		from unittest import mock

		import frappe

		from quickbooks_connector.api import log_action

		with mock.patch.object(frappe.db, "commit") as commit:
			log_action(f"{self.ACTION} no commit", {"x": 1})
		commit.assert_not_called()
		frappe.db.rollback()

	def test_kept_on_commit_once(self):
		import frappe

		from quickbooks_connector.api import log_action

		log_action(f"{self.ACTION} commit", {"x": 1})
		frappe.db.commit()
		frappe.db.rollback()  # a later rollback must not write it a second time
		self.assertEqual(frappe.db.count("Quickbooks Sync Log", {"action": f"{self.ACTION} commit"}), 1)

	def test_survives_rollback_but_caller_work_does_not(self):
		import frappe

		from quickbooks_connector.api import log_action

		frappe.db.commit()
		# caller work in the same transaction
		frappe.get_doc({"doctype": "Quickbooks Sync Log", "action": f"{self.ACTION} caller work"}).insert(
			ignore_permissions=True
		)
		log_action(f"{self.ACTION} failed", {"x": 1}, status="Failed")
		log_action(f"{self.ACTION} second", {"x": 2})
		frappe.db.rollback()

		self.assertEqual(frappe.db.count("Quickbooks Sync Log", {"action": f"{self.ACTION} failed"}), 1)
		self.assertEqual(frappe.db.count("Quickbooks Sync Log", {"action": f"{self.ACTION} second"}), 1)
		self.assertEqual(frappe.db.count("Quickbooks Sync Log", {"action": f"{self.ACTION} caller work"}), 0)


class TestAmendSyncOnSubmit(unittest.TestCase):
	"""P0-3: an amended invoice syncs on submit. The old after_insert hook
	never ran because an amended document is a draft when inserted."""

	def _run(self, hooks_module, handler, doc, original_qb_id, auto=0):
		from types import SimpleNamespace
		from unittest import mock

		import frappe

		calls = {}

		def recorder(name):
			def fn(*args, **kwargs):
				calls.setdefault(name, []).append(args)
				return {"success": True}

			return fn

		settings = SimpleNamespace(auto_sync_sales_invoice=auto, auto_sync_purchase_invoice=auto)
		api = "quickbooks_connector.api"
		with mock.patch.object(frappe, "db", mock.MagicMock()), \
			mock.patch(f"{hooks_module}.get_settings", return_value=settings), \
			mock.patch(f"{hooks_module}.create_qb_invoice_from_sales_invoice", recorder("create_invoice"), create=True), \
			mock.patch(f"{hooks_module}.create_qb_bill_from_purchase_invoice", recorder("create_bill"), create=True), \
			mock.patch(f"{api}.manual_amend_invoice", recorder("amend_invoice")), \
			mock.patch(f"{api}.manual_create_credit_memo", recorder("credit_memo")), \
			mock.patch(f"{api}.manual_amend_bill", recorder("amend_bill")), \
			mock.patch(f"{api}.manual_create_vendor_credit", recorder("vendor_credit")):
			frappe.db.get_value.return_value = original_qb_id
			handler(doc)
			set_value = frappe.db.set_value
		return calls, set_value

	def _si(self, **kw):
		import frappe

		return frappe._dict(name="SINV-1-1", amended_from="SINV-1", is_return=0, quickbooks_id=None, **kw)

	def test_amended_invoice_updates_quickbooks_even_with_auto_off(self):
		from quickbooks_connector import qb_invoice_hooks as h

		calls, _ = self._run(h.__name__, h.on_sales_invoice_submit, self._si(), "146", auto=0)
		self.assertEqual(list(calls), ["amend_invoice"])

	def test_amended_return_creates_new_credit_memo(self):
		from quickbooks_connector import qb_invoice_hooks as h

		doc = self._si()
		doc.is_return = 1
		calls, _ = self._run(h.__name__, h.on_sales_invoice_submit, doc, "147")
		self.assertEqual(list(calls), ["credit_memo"])

	def test_amendment_of_unsynced_invoice_follows_auto_setting(self):
		from quickbooks_connector import qb_invoice_hooks as h

		calls, _ = self._run(h.__name__, h.on_sales_invoice_submit, self._si(), None, auto=0)
		self.assertEqual(calls, {})
		calls, _ = self._run(h.__name__, h.on_sales_invoice_submit, self._si(), None, auto=1)
		self.assertEqual(list(calls), ["create_invoice"])

	def test_failed_amend_marks_error(self):
		from unittest import mock

		import frappe

		from quickbooks_connector import qb_invoice_hooks as h

		with mock.patch("quickbooks_connector.api.manual_amend_invoice", return_value={"success": False, "error": "boom"}), \
			mock.patch.object(frappe, "db", mock.MagicMock()), mock.patch.object(frappe, "log_error"):
			frappe.db.get_value.return_value = "146"
			h.on_sales_invoice_submit(self._si())
			args = frappe.db.set_value.call_args[0]
		self.assertEqual(args[2], {"quickbooks_sync_status": "Error", "quickbooks_sync_error": "boom"})

	def test_amended_bill_and_debit_note(self):
		import frappe

		from quickbooks_connector import qb_purchase_hooks as h

		bill = frappe._dict(name="PINV-1-1", amended_from="PINV-1", is_return=0)
		calls, _ = self._run(h.__name__, h.on_purchase_invoice_submit, bill, "148")
		self.assertEqual(list(calls), ["amend_bill"])
		bill.is_return = 1
		calls, _ = self._run(h.__name__, h.on_purchase_invoice_submit, bill, "149")
		self.assertEqual(list(calls), ["vendor_credit"])

	def test_after_insert_amend_hooks_removed(self):
		from quickbooks_connector import hooks

		for doctype in ("Sales Invoice", "Purchase Invoice"):
			self.assertNotIn("after_insert", hooks.doc_events[doctype])
