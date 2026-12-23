# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Paid Purchase Invoice (Is Paid) → QuickBooks Purchase (qb_purchase_push,
api.create_qb_bill_from_purchase_invoice). QuickBooks and the database are
mocked; nothing is written."""

import unittest
from unittest import mock

import frappe

from quickbooks_connector.core import cancel as qb_cancel
from quickbooks_connector.purchases import bill_push as bill_push
from quickbooks_connector.purchases import manual as purchase_manual
from quickbooks_connector.purchases import expense_pull as qb_expenses
from quickbooks_connector.purchases import expense_push as pp
from quickbooks_connector.tax import totals as qb_totals
from quickbooks_connector.tests.utils import Capture, make_pi

ACCOUNT_CURRENCY = {"Cash - TC": "USD", "Checking - TC": "USD", "Visa - TC": "USD", "Bank EUR - TC": "EUR",
	"Bank GBP - TC": "GBP"}
QBO_ACCOUNTS = {"Cash - TC": {"Id": "4", "AccountType": "Other Current Asset"},
	"Checking - TC": {"Id": "35", "AccountType": "Bank"}, "Visa - TC": {"Id": "42", "AccountType": "Credit Card"},
	"Bank EUR - TC": {"Id": "60", "AccountType": "Bank"}}


def paid_pi(**overrides):
	"""A paid Purchase Invoice in USD for company "Test Co" (USD), paid from the cash account."""
	values = dict(is_paid=1, company="Test Co", currency="USD", conversion_rate=1, outstanding_amount=0,
		write_off_amount=0, cash_bank_account="Cash - TC", mode_of_payment="Cash", remarks="Office paper")
	values.update(overrides)
	return make_pi(rate=0, **values)


def cached_value(doctype, name, field):
	"""Company currency USD; account currencies from ACCOUNT_CURRENCY."""
	if doctype == "Company":
		return "USD"
	return ACCOUNT_CURRENCY.get(name)


class CheckBase(unittest.TestCase):
	def setUp(self):
		self.patch("frappe.get_cached_value", side_effect=cached_value)

	def patch(self, target, **kwargs):
		p = mock.patch(target, **kwargs)
		self.addCleanup(p.stop)
		return p.start()


class TestCheck(CheckBase):
	def assert_refused(self, pi, text):
		with self.assertRaises(pp.NotSupported) as caught:
			pp.check(pi)
		self.assertIn("Not supported yet", str(caught.exception))
		self.assertIn(text, str(caught.exception))

	def test_fully_paid_invoice_passes(self):
		pp.check(paid_pi())

	def test_only_a_paid_non_return_is_a_purchase(self):
		self.assertEqual(pp.entity_of(paid_pi()), "Purchase")
		self.assertEqual(pp.entity_of(paid_pi(is_paid=0)), "Bill")
		self.assertFalse(pp.is_purchase(paid_pi(is_return=1)))

	def test_paid_return_is_refused(self):
		self.assert_refused(paid_pi(is_return=1), "a paid return (money back into Cash - TC)")

	def test_part_paid_is_refused(self):
		self.assert_refused(paid_pi(outstanding_amount=20), "not fully paid (outstanding 20.0)")

	def test_no_account_is_refused(self):
		self.assert_refused(paid_pi(cash_bank_account=None), "without a Cash/Bank Account")

	def test_third_currency_is_refused(self):
		pi = paid_pi(currency="EUR", conversion_rate=1.1, cash_bank_account="Bank GBP - TC")
		self.assert_refused(pi, "one foreign currency per transaction: use an account in USD or EUR")

	def test_foreign_invoice_from_same_currency_account_passes(self):
		pp.check(paid_pi(currency="EUR", conversion_rate=1.1, cash_bank_account="Bank EUR - TC"))


class TestPaymentType(unittest.TestCase):
	def test_card_bank_and_other_accounts(self):
		self.assertEqual(pp.payment_type({"AccountType": "Credit Card"}, "Credit Card"), "CreditCard")
		self.assertEqual(pp.payment_type({"AccountType": "Bank"}, "Cheque"), "Check")
		self.assertEqual(pp.payment_type({"AccountType": "Bank"}, "Check"), "Check")
		self.assertEqual(pp.payment_type({"AccountType": "Bank"}, "Wire Transfer"), "Cash")
		self.assertEqual(pp.payment_type({"AccountType": "Bank"}, None), "Cash")
		self.assertEqual(pp.payment_type({"AccountType": "Other Current Asset"}, "Cheque"), "Cash")


class PushBase(CheckBase):
	def setUp(self):
		super().setUp()
		self.qbo_account_for = self.patch("quickbooks_connector.masters.accounts.qbo_account_for",
			side_effect=lambda api, settings, account, create=False: QBO_ACCOUNTS[account])
		# the registry has its own tests (test_push_registry): no Redis here
		self.registered = self.patch("quickbooks_connector.core.push_registry._set", return_value=None)

	def push(self, pi, **kwargs):
		with Capture() as cap:
			result = bill_push.create_qb_bill_from_purchase_invoice(pi, **kwargs)
			self.marked = bill_push._mark_purchase_invoice_sync_success
			return cap, result, cap.posted("purchase")


class TestPush(PushBase):
	def test_paid_invoice_becomes_a_purchase(self):
		pi = paid_pi()
		cap, result, payload = self.push(pi)
		self.assertEqual(result, {"qb_bill_id": "400", "entity": "Purchase"})
		self.assertEqual(payload["EntityRef"], {"value": "41", "type": "Vendor"})
		self.assertEqual(payload["AccountRef"], {"value": "4"})
		self.assertEqual(payload["PaymentType"], "Cash")
		self.assertEqual(payload["PrivateNote"], "ERPNext PINV-0001: Office paper")
		self.assertEqual(payload["DocNumber"], "PINV-0001")
		self.assertEqual(payload["Line"][0]["Amount"], 100.0)
		for key in ("VendorRef", "DueDate", "SalesTermRef", "Id"):
			self.assertNotIn(key, payload)
		self.assertEqual(cap.posted_all("bill"), [])
		self.qbo_account_for.assert_called_once_with(mock.ANY, mock.ANY, "Cash - TC")
		self.marked.assert_called_once_with(pi, "400", "PINV-0001", "Purchase")

	def test_registered_before_the_pull_can_see_it(self):
		self.push(paid_pi())
		keys = [c.args[0].split(":", 2)[2] for c in self.registered.call_args_list]  # after the realm
		self.assertEqual(keys, ["Purchase:doc:PINV-0001", "Purchase:id:400"])

	def test_card_and_cheque(self):
		_cap, _result, payload = self.push(paid_pi(cash_bank_account="Visa - TC", mode_of_payment="Credit Card"))
		self.assertEqual((payload["AccountRef"], payload["PaymentType"]), ({"value": "42"}, "CreditCard"))
		_cap, _result, payload = self.push(paid_pi(cash_bank_account="Checking - TC", mode_of_payment="Cheque"))
		self.assertEqual((payload["AccountRef"], payload["PaymentType"]), ({"value": "35"}, "Check"))

	def test_foreign_currency_carries_currency_and_rate(self):
		_cap, _result, payload = self.push(paid_pi(currency="EUR", conversion_rate=1.1,
			cash_bank_account="Bank EUR - TC"))
		self.assertEqual((payload["CurrencyRef"], payload["ExchangeRate"]), ({"value": "EUR"}, 1.1))

	def test_write_off_line_makes_the_paid_total(self):
		pi = paid_pi(write_off_amount=6, write_off_account="Write Off - TC", grand_total=100)
		with mock.patch.object(qb_totals, "applies", return_value=True), \
				mock.patch.object(qb_totals, "account_line", side_effect=lambda api, settings, account, amount, text:
				{"DetailType": "AccountBasedExpenseLineDetail", "Amount": amount, "Description": text}):
			_cap, _result, payload = self.push(pi)
		self.assertEqual([line["Amount"] for line in payload["Line"]], [100.0, -6.0])

	def test_retry_updates_the_purchase_an_earlier_push_made(self):
		with mock.patch("quickbooks_connector.core.push_state._earlier_push", return_value={"Id": "400", "SyncToken": "2"}) as earlier:
			_cap, _result, payload = self.push(paid_pi())
		earlier.assert_called_once_with(mock.ANY, "Purchase Invoice", "PINV-0001", "Purchase")
		self.assertEqual((payload["Id"], payload["SyncToken"]), ("400", "2"))

	def test_update_given_updates_that_record(self):
		with mock.patch("quickbooks_connector.core.push_state._earlier_push") as earlier:
			_cap, result, payload = self.push(paid_pi(), update={"Id": "400", "SyncToken": "5"})
		earlier.assert_not_called()
		self.assertEqual((payload["Id"], payload["SyncToken"]), ("400", "5"))

	def test_unsupported_purchase_sends_nothing(self):
		with Capture() as cap:
			with self.assertRaises(pp.NotSupported):
				bill_push.create_qb_bill_from_purchase_invoice(paid_pi(outstanding_amount=5))
			cap.api_instance.make_request.assert_not_called()

	def test_unpaid_invoice_is_still_a_bill(self):
		with Capture() as cap:
			result = bill_push.create_qb_bill_from_purchase_invoice(make_pi(rate=0))
			self.assertEqual(cap.posted_all("purchase"), [])
			self.assertIn("VendorRef", cap.posted("bill"))
		self.assertEqual(result["entity"], "Bill")

	def test_total_is_checked(self):
		self.assertIn("Purchase", qb_totals.CHECKED["Purchase Invoice"])


class TestPaidReturn(unittest.TestCase):
	def test_paid_return_is_not_sent_as_a_vendor_credit(self):
		pi = frappe._dict(name="PINV-0002", is_return=1, is_paid=1, quickbooks_id=None, cash_bank_account="Cash - TC")
		with mock.patch.object(frappe, "get_doc", return_value=pi), \
				mock.patch("quickbooks_connector.purchases.bill_push._mark_purchase_invoice_sync_error") as mark, \
				mock.patch("quickbooks_connector.core.client.QuickBooksAPI") as client, \
				mock.patch("quickbooks_connector.core.issues._push_failed"):
			result = purchase_manual.manual_create_vendor_credit("PINV-0002")
		self.assertFalse(result["success"])
		self.assertIn("a paid return", result["error"])
		mark.assert_called_once()
		client.assert_not_called()


class TestCancel(unittest.TestCase):
	def test_cancel_deletes_the_purchase(self):
		self.assertEqual(qb_cancel.QB_CANCEL_OPERATION["Purchase"], "delete")
		api = mock.Mock()
		api.make_request.side_effect = [{"Purchase": {"Id": "400", "SyncToken": "3"}}, {}]
		self.assertEqual(qb_cancel.remove_qb_transaction(api, "Purchase", "400"), "delete")
		args, kwargs = api.make_request.call_args
		self.assertEqual(args[0], "purchase")
		self.assertEqual(kwargs["params"]["operation"], "delete")
		self.assertEqual(kwargs["data"], {"Id": "400", "SyncToken": "3"})


class TestAmend(PushBase):
	def setUp(self):
		super().setUp()
		# the messages are translated; translations read the (mocked) database
		self.patch("quickbooks_connector.purchases.expense_push._", side_effect=lambda text: text)

	def amend(self, pi, original_entity, found=None):
		def get_value(doctype, name=None, fieldname=None, *args, **kwargs):
			if fieldname in ("quickbooks_id", "quickbooks_entity") and name == "PINV-0001":
				return {"quickbooks_id": "400", "quickbooks_entity": original_entity}[fieldname]
			from quickbooks_connector.tests.utils import fake_get_value

			return fake_get_value(doctype, name, fieldname, *args, **kwargs)

		with Capture() as cap:
			frappe.db.get_value.side_effect = get_value
			cap.responses["purchase_get"] = found or {}
			cap.docs[("Purchase Invoice", pi.name)] = pi
			return cap, purchase_manual.manual_amend_bill(pi.name)

	def test_deleted_original_gives_a_new_purchase(self):
		cap, result = self.amend(paid_pi(name="PINV-0001-1", amended_from="PINV-0001"), "Purchase")
		self.assertTrue(result["success"], result)
		self.assertIn("was deleted on cancel; created QB Purchase 400", result["message"])
		self.assertNotIn("Id", cap.posted("purchase"))

	def test_existing_original_purchase_is_updated(self):
		cap, result = self.amend(paid_pi(name="PINV-0001-1", amended_from="PINV-0001"), "Purchase",
			{"Id": "400", "SyncToken": "7"})
		self.assertTrue(result["success"], result)
		self.assertEqual((cap.posted("purchase")["Id"], cap.posted("purchase")["SyncToken"]), ("400", "7"))

	def test_paid_amendment_of_a_deleted_bill_gives_a_purchase(self):
		pi = paid_pi(name="PINV-0001-1", amended_from="PINV-0001")
		with Capture() as cap:
			frappe.db.get_value.side_effect = lambda d, n=None, f=None, *a, **k: \
				{"quickbooks_id": "400", "quickbooks_entity": "Bill"}.get(f)
			cap.docs[("Purchase Invoice", pi.name)] = pi
			cap.api_instance.make_request.side_effect = lambda endpoint, method="GET", data=None, params=None, **kw: \
				{} if endpoint.startswith("bill/") else cap._make_request(endpoint, method, data, params, **kw)
			with mock.patch("quickbooks_connector.purchases.bill_push.create_qb_bill_from_purchase_invoice",
					return_value={"qb_bill_id": "401"}) as create:
				result = purchase_manual.manual_amend_bill(pi.name)
		create.assert_called_once_with(pi, update=None)
		self.assertIn("QB Bill 400 was deleted on cancel; created QB Purchase 401", result["message"])

	def test_existing_original_of_another_kind_is_not_touched(self):
		pi = paid_pi(name="PINV-0001-1", amended_from="PINV-0001", is_paid=0)
		cap, result = self.amend(pi, "Purchase", {"Id": "400", "SyncToken": "7"})
		self.assertFalse(result["success"])
		self.assertIn("QuickBooks Purchase 400 of PINV-0001 still exists, and this amendment is a Bill", result["error"])
		self.assertEqual(cap.posted_all("bill") + cap.posted_all("purchase"), [])


class TestPullEchoGuard(unittest.TestCase):
	def test_purchase_pushed_for_a_purchase_invoice_is_not_pulled(self):
		record = {"Id": "400", "DocNumber": "PINV-0001", "PrivateNote": "ERPNext PINV-0001: Office paper"}
		with mock.patch("quickbooks_connector.core.entity_map.get", return_value=None), \
				mock.patch("quickbooks_connector.core.push_registry.pushed_from_erpnext",
					return_value=("Purchase Invoice", "PINV-0001")) as origin:
			reason = qb_expenses.pushed_refund(record)
		self.assertIn("pushed from ERPNext Purchase Invoice PINV-0001", reason)
		self.assertEqual(origin.call_args.args[2], ("Payment Entry", "Purchase Invoice"))

	def test_linked_purchase_goes_through_the_token_check(self):
		row = frappe._dict(reference_doctype="Purchase Invoice", reference_name="PINV-0001")
		with mock.patch("quickbooks_connector.core.entity_map.get", return_value=row), \
				mock.patch("quickbooks_connector.core.push_registry.pushed_from_erpnext",
					return_value=("Purchase Invoice", "PINV-0001")):
			self.assertIsNone(qb_expenses.pushed_refund({"Id": "400"}))


class TestRepair(unittest.TestCase):
	"""repairs.issue_55_paid_bills: which Bills are fixed, and that the dry run changes nothing."""

	def setUp(self):
		from quickbooks_connector.repairs import issue_55_paid_bills as repair

		self.repair = repair
		rows = [frappe._dict(name=n, quickbooks_id=b, supplier="Supp A", grand_total=100, currency="USD",
			cash_bank_account="Cash - TC") for n, b in (("PINV-1", "501"), ("PINV-2", "502"), ("PINV-3", "503"),
			("PINV-4", "504"))]
		self.bills = {"501": {"Id": "501", "TotalAmt": 100, "Balance": 100},
			"502": {"Id": "502", "TotalAmt": 100, "Balance": 0, "LinkedTxn": [{"TxnType": "BillPaymentCheck", "TxnId": "9"}]},
			"504": {"Id": "504", "TotalAmt": 100, "Balance": 100}}
		self.api = mock.Mock()
		self.api.make_request.side_effect = lambda endpoint, **kw: {"Bill": self.bills.get(endpoint.split("/")[1])}
		for target, kw in (("frappe.get_all", {"return_value": rows}),
				("frappe.get_doc", {"side_effect": lambda doctype, name: paid_pi(name=name,
					outstanding_amount=20 if name == "PINV-4" else 0)}),
				("frappe.get_cached_value", {"side_effect": cached_value}),
				("quickbooks_connector.core.client.QuickBooksAPI", {"return_value": self.api})):
			p = mock.patch(target, **kw)
			self.addCleanup(p.stop)
			p.start()

	def test_plan(self):
		steps = {s["invoice"]: s for s in self.repair.plan(self.api)}
		self.assertEqual(steps["PINV-1"]["action"], self.repair.FIX)
		self.assertIn("BillPaymentCheck 9 applied in QuickBooks: fix by hand", steps["PINV-2"]["reason"])
		self.assertEqual(steps["PINV-3"]["reason"], "Bill not found in QuickBooks")
		self.assertIn("not fully paid", steps["PINV-4"]["reason"])
		self.assertEqual([s["action"] for s in steps.values()].count("skip"), 3)

	def test_dry_run_changes_nothing(self):
		with mock.patch.object(self.repair, "fix") as fix, mock.patch("builtins.print"):
			result = self.repair.run()
		fix.assert_not_called()
		self.assertEqual(result["dry_run"], 1)
		self.assertTrue(all(kw.get("method", "GET") == "GET" for _a, kw in self.api.make_request.call_args_list))

	def test_real_run_fixes_only_the_planned(self):
		with mock.patch.object(self.repair, "fix", return_value={"purchase": "400"}) as fix, \
				mock.patch("frappe.db.commit"), mock.patch("builtins.print"):
			result = self.repair.run(dry_run=0)
		fix.assert_called_once_with(self.api, "PINV-1", "501")
		self.assertEqual(result["done"], [{"invoice": "PINV-1", "purchase": "400"}])
