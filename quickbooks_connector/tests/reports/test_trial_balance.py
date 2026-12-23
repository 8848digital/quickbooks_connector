# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Trial Balance / Profit and Loss check, QuickBooks vs ERPNext (issue #77).
QuickBooks is faked from the report shapes the sandbox returned; the
read-only test runs against this site's database and records every query."""

import datetime
import unittest
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.reports import reconcile
from quickbooks_connector.reports import trial_balance as rtb

D = datetime.date
ACCOUNTS = {
	"35": {"Id": "35", "Name": "Checking", "AccountType": "Bank", "Classification": "Asset"},
	"79": {"Id": "79", "Name": "Sales of Product Income", "AccountType": "Income", "Classification": "Revenue"},
	"80": {"Id": "80", "Name": "Cost of Goods Sold", "AccountType": "Cost of Goods Sold", "Classification": "Expense"},
	"7": {"Id": "7", "Name": "Advertising", "AccountType": "Expense", "Classification": "Expense"},
	"2": {"Id": "2", "Name": "Retained Earnings", "AccountType": "Equity", "AccountSubType": "RetainedEarnings",
		"Classification": "Equity"},
	"95": {"Id": "95", "Name": "Accounts Payable (A/P) - EUR", "AccountType": "Accounts Payable",
		"Classification": "Liability", "CurrencyRef": {"value": "EUR"}},
}


def tb_report(rows):
	"""A TrialBalance response: (id, name, debit, credit) rows and the total."""
	data = [{"ColData": [{"value": name, "id": i}, {"value": debit}, {"value": credit}]} for i, name, debit, credit in rows]
	data.append({"Summary": {"ColData": [{"value": "TOTAL"}, {"value": "0"}, {"value": "0"}]}, "type": "Section",
		"group": "GrandTotal"})
	return {"Header": {"Currency": "USD"}, "Columns": {"Column": [{"ColTitle": "Account"}, {"ColTitle": "Debit"},
		{"ColTitle": "Credit"}]}, "Rows": {"Row": data}}


def pl_report(rows):
	"""A ProfitAndLoss response: (id, name, amount) rows in one Income section."""
	return {"Columns": {"Column": [{"ColTitle": "Account"}, {"ColTitle": "Total"}]}, "Rows": {"Row": [
		{"Header": {"ColData": [{"value": "Income"}, {"value": ""}]}, "Rows": {"Row": [
			{"ColData": [{"value": name, "id": i}, {"value": amount}], "type": "Data"} for i, name, amount in rows]},
			"Summary": {"ColData": [{"value": "Total Income"}, {"value": "0"}]}, "type": "Section", "group": "Income"}]}}


def gl_report(rows):
	"""A GeneralLedger response for account 35: (date, type, id, num, amount) rows."""
	titles = ["Date", "Transaction Type", "Num", "Name", "Memo/Description", "Split", "Amount", "Balance"]
	data = [{"ColData": [{"value": "Beginning Balance"}] + [{"value": ""}] * 6 + [{"value": "1031.00"}], "type": "Data"}]
	for date, kind, txn, num, amount in rows:
		data.append({"ColData": [{"value": date}, {"value": kind, "id": txn}, {"value": num}, {"value": "x"}, {"value": ""},
			{"value": "Accounts Payable (A/P)", "id": "33"}, {"value": amount}, {"value": "0"}], "type": "Data"})
	return {"Columns": {"Column": [{"ColTitle": t} for t in titles]}, "Rows": {"Row": [
		{"Header": {"ColData": [{"value": "Checking", "id": "35"}]}, "Rows": {"Row": data}}]}}


def parent_pl_report():
	"""A ProfitAndLoss response as the sandbox returns a parent account: its own
	amount in the section header, its sub-account as a row below."""
	return {"Columns": {"Column": [{"ColTitle": "Account"}, {"ColTitle": "Total"}]}, "Rows": {"Row": [
		{"Header": {"ColData": [{"value": "Expenses"}, {"value": ""}]}, "type": "Section", "Rows": {"Row": [
			{"Header": {"ColData": [{"value": "Automobile", "id": "55"}, {"value": "179.36"}]}, "type": "Section",
				"Rows": {"Row": [{"ColData": [{"value": "Fuel", "id": "56"}, {"value": "355.41"}], "type": "Data"}]},
				"Summary": {"ColData": [{"value": "Total Automobile"}, {"value": "534.77"}]}},
			{"Header": {"ColData": [{"value": "Job Materials", "id": "63"}, {"value": ""}]}, "type": "Section",
				"Rows": {"Row": [{"ColData": [{"value": "Plants and Soil", "id": "66"}, {"value": "20.00"}],
					"type": "Data"}]}}]}}]}}


def parent_gl_report():
	"""A GeneralLedger response for a parent account (Automobile), as the
	sandbox returns it: its own rows in a section without a header, the
	sub-account Fuel in its own section."""
	def line(date, kind, txn, amount):
		return {"ColData": [{"value": date}, {"value": kind, "id": txn}, {"value": ""}, {"value": "x"}, {"value": ""},
			{"value": "Checking", "id": "35"}, {"value": amount}, {"value": "0"}], "type": "Data"}
	titles = ["Date", "Transaction Type", "Num", "Name", "Memo/Description", "Split", "Amount", "Balance"]
	return {"Columns": {"Column": [{"ColTitle": t} for t in titles]}, "Rows": {"Row": [
		{"Header": {"ColData": [{"value": "Automobile"}]}, "type": "Section", "Rows": {"Row": [
			{"type": "Section", "Rows": {"Row": [line("2026-12-01", "Expense", "601", "19.99")]},
				"Summary": {"ColData": [{"value": "Total for Automobile"}]}},
			{"Header": {"ColData": [{"value": "Fuel"}]}, "type": "Section",
				"Rows": {"Row": [line("2026-12-02", "Check", "602", "54.55")]}}]}}]}}


class FakeAPI:
	"""Answers GET requests from a dict of endpoint -> response (or a function
	of the params); any other method fails the test."""

	def __init__(self, answers):
		self.answers = answers
		self.calls = []

	def make_request(self, endpoint, method="GET", data=None, params=None, **kwargs):
		assert method == "GET" and data is None, f"write to QuickBooks: {method} {endpoint}"
		self.calls.append((endpoint, dict(params or {})))
		if endpoint == "query":
			return {"QueryResponse": {"Account": list(ACCOUNTS.values())}}
		answer = self.answers.get(endpoint, {})
		return answer(params or {}) if callable(answer) else answer


PREFS = {"Preferences": {"AccountingInfoPrefs": {"FirstMonthOfFiscalYear": "January"}}}


class TestQuickBooksSide(unittest.TestCase):
	def test_trial_balance_is_debit_minus_credit(self):
		api = FakeAPI({"reports/TrialBalance": tb_report([("35", "Checking", "415.13", ""),
			("79", "Sales of Product Income", "", "22357.75")])})
		self.assertEqual(rtb.qbo_trial_balance(api, D(2026, 12, 22)), {"35": 415.13, "79": -22357.75})
		self.assertEqual(api.calls[0][1]["end_date"], "2026-12-22")

	def test_profit_and_loss_reads_nested_sections_debit_positive(self):
		api = FakeAPI({"reports/ProfitAndLoss": pl_report([("79", "Sales", "795.00"), ("86", "Discounts", "-126.18"),
			("7", "Advertising", "50.00")])})
		accounts = {**ACCOUNTS, "86": {"Id": "86", "Name": "Discounts given", "Classification": "Revenue"}}
		self.assertEqual(rtb.qbo_profit_and_loss(api, D(2026, 12, 1), D(2026, 12, 22), accounts),
			{"79": -795.0, "86": 126.18, "7": 50.0})  # income is a credit, a discount given a debit

	def test_profit_and_loss_reads_a_parent_account_from_its_header(self):
		accounts = {"55": {"Id": "55", "Classification": "Expense"}, "56": {"Id": "56", "Classification": "Expense"},
			"63": {"Id": "63", "Classification": "Expense"}, "66": {"Id": "66", "Classification": "Expense"}}
		api = FakeAPI({"reports/ProfitAndLoss": parent_pl_report()})
		self.assertEqual(rtb.qbo_profit_and_loss(api, D(2026, 1, 1), D(2026, 12, 23), accounts),
			{"55": 179.36, "56": 355.41, "66": 20.0})  # Job Materials has no own amount: not listed

	def test_general_ledger_of_a_parent_reads_only_its_own_rows(self):
		api = FakeAPI({"reports/GeneralLedger": parent_gl_report()})
		self.assertEqual(set(rtb.qbo_transactions(api, "55", D(2026, 12, 1), D(2026, 12, 23), name="Automobile")), {("Purchase", "601")})
		self.assertEqual(set(rtb.qbo_transactions(api, "56", D(2026, 12, 1), D(2026, 12, 23), name="Fuel")), {("Purchase", "602")})
		self.assertEqual(set(rtb.qbo_transactions(api, "55", D(2026, 12, 1), D(2026, 12, 23))), {("Purchase", "601"), ("Purchase", "602")})

	def test_general_ledger_of_many_accounts_is_split_by_full_name(self):
		api = FakeAPI({"reports/GeneralLedger": parent_gl_report()})
		found = rtb.qbo_transactions_many(api, {"55": ("Automobile", 1), "56": ("Automobile:Fuel", 1),
			"79": ("Sales of Product Income", -1)}, D(2026, 12, 1), D(2026, 12, 23))
		self.assertEqual({k: set(v) for k, v in found.items()}, {"55": {("Purchase", "601")}, "56": {("Purchase", "602")},
			"79": set()})
		self.assertEqual(found["56"][("Purchase", "602")]["amount"], 54.55)
		self.assertEqual(len(api.calls), 1)
		self.assertEqual(set(api.calls[0][1]["account"].split(",")), {"55", "56", "79"})

	def test_general_ledger_accounts_are_sent_in_batches(self):
		api = FakeAPI({"reports/GeneralLedger": parent_gl_report()})
		rtb.qbo_transactions_many(api, {str(i): (f"A{i}", 1) for i in range(5)}, D(2026, 12, 1), D(2026, 12, 23), batch=2)
		self.assertEqual([len(c[1]["account"].split(",")) for c in api.calls], [2, 2, 1])

	def test_documents_read_the_account_by_its_own_name(self):
		with mock.patch.object(rtb, "erp_vouchers", return_value={}), \
				mock.patch.object(rtb, "qbo_transactions", return_value={}) as read, \
				mock.patch.object(rtb, "qbo_ids_of", return_value={}), mock.patch.object(rtb, "docs_of_qbo", return_value={}):
			rtb.documents(None, "US Test Co", {"qbo_id": "56", "qbo_account": "Automobile:Fuel", "erp_accounts": []},
				D(2026, 12, 1), D(2026, 12, 23))
		self.assertEqual(read.call_args.kwargs["name"], "Fuel")

	def test_debit_sign_by_classification(self):
		self.assertEqual([rtb.debit_sign(ACCOUNTS[i]) for i in ("35", "79", "80", "2", "95")], [1, -1, 1, -1, -1])
		self.assertEqual(rtb.debit_sign({}), 1)

	def test_fiscal_year_start(self):
		april = FakeAPI({"preferences": {"Preferences": {"AccountingInfoPrefs": {"FirstMonthOfFiscalYear": "April"}}}})
		self.assertEqual(rtb.fiscal_year_start(april, D(2026, 2, 10)), D(2025, 4, 1))
		self.assertEqual(rtb.fiscal_year_start(april, D(2026, 4, 1)), D(2026, 4, 1))
		self.assertEqual(rtb.fiscal_year_start(FakeAPI({}), D(2026, 12, 22)), D(2026, 1, 1))  # January when unknown

	def test_general_ledger_transactions(self):
		api = FakeAPI({"reports/GeneralLedger": gl_report([("2026-12-01", "Bill Payment (Check)", "258", "", "-100.00"),
			("2026-12-02", "Journal Entry", "300", "JE-1", "40.00"), ("2026-12-02", "Journal Entry", "300", "JE-1", "10.00")])})
		found = rtb.qbo_transactions(api, "35", D(2026, 12, 1), D(2026, 12, 22))
		self.assertEqual(set(found), {("BillPayment", "258"), ("JournalEntry", "300")})  # Beginning Balance skipped
		self.assertEqual((found[("JournalEntry", "300")]["amount"], found[("JournalEntry", "300")]["number"],
			found[("BillPayment", "258")]["type"]),
			(50.0, "JE-1", "Bill Payment (Check)"))
		self.assertEqual(api.calls[0][1]["account"], "35")

	def test_general_ledger_of_a_credit_account_is_turned_round(self):
		api = FakeAPI({"reports/GeneralLedger": gl_report([("2026-12-01", "Invoice", "500", "1001", "100.00"),
			("2026-12-02", "Credit Memo", "501", "CM-1", "-30.00")])})
		found = rtb.qbo_transactions(api, "79", D(2026, 12, 1), D(2026, 12, 22), sign=-1)  # income: credit positive
		self.assertEqual((found[("Invoice", "500")]["amount"], found[("CreditMemo", "501")]["amount"]), (-100.0, 30.0))

	def test_same_id_in_two_entities_is_two_transactions(self):
		api = FakeAPI({"reports/GeneralLedger": gl_report([("2026-12-01", "Invoice", "74", "1001", "100.00"),
			("2026-12-02", "Payment", "74", "", "-100.00")])})
		found = rtb.qbo_transactions(api, "84", D(2026, 12, 1), D(2026, 12, 22))
		self.assertEqual((found[("Invoice", "74")]["amount"], found[("Payment", "74")]["amount"]), (100.0, -100.0))

	def test_general_ledger_is_read_month_by_month(self):
		api = FakeAPI({"reports/GeneralLedger": gl_report([])})
		rtb.qbo_transactions(api, "35", D(2026, 10, 15), D(2026, 12, 22))
		self.assertEqual([(c[1]["start_date"], c[1]["end_date"]) for c in api.calls],
			[("2026-10-15", "2026-10-31"), ("2026-11-01", "2026-11-30"), ("2026-12-01", "2026-12-22")])


class TestCellLimit(unittest.TestCase):
	def test_a_report_at_the_limit_is_split_in_halves(self):
		big = {"Columns": {"Column": [{}] * 8}, "Rows": {"Row": [{"ColData": [{}]}] * 50000}}  # 400,000 cells
		small = gl_report([])

		def answer(params):
			return big if params["start_date"] == "2026-12-01" and params["end_date"] == "2026-12-31" else small

		api = FakeAPI({"reports/GeneralLedger": answer})
		parts = rtb.report_parts(api, "GeneralLedger", {"account": "35"}, D(2026, 12, 1), D(2026, 12, 31))
		self.assertEqual(len(parts), 2)
		self.assertEqual([(c[1]["start_date"], c[1]["end_date"]) for c in api.calls[1:]],
			[("2026-12-01", "2026-12-16"), ("2026-12-17", "2026-12-31")])

	def test_a_refused_report_is_split(self):
		def answer(params):
			if params["start_date"] == "2026-01-01" and params["end_date"] == "2026-12-31":
				raise frappe.ValidationError("QuickBooks error: report exceeds the 400000 cell limit")
			return pl_report([("79", "Sales", "10.00")])

		self.assertEqual(rtb.qbo_profit_and_loss(FakeAPI({"reports/ProfitAndLoss": answer}), D(2026, 1, 1),
			D(2026, 12, 31), ACCOUNTS), {"79": -20.0})  # both halves added

	def test_one_day_is_never_split(self):
		big = {"Columns": {"Column": [{}] * 8}, "Rows": {"Row": [{"ColData": [{}]}] * 50000}}
		api = FakeAPI({"reports/GeneralLedger": big})
		self.assertEqual(len(rtb.report_parts(api, "GeneralLedger", {}, D(2026, 12, 1), D(2026, 12, 1))), 1)

	def test_other_errors_are_raised(self):
		def answer(params):
			raise frappe.ValidationError("QuickBooks error 3200: token expired")

		with self.assertRaises(frappe.ValidationError):
			rtb.report_parts(FakeAPI({"reports/GeneralLedger": answer}), "GeneralLedger", {}, D(2026, 1, 1), D(2026, 1, 31))


class TestMapping(unittest.TestCase):
	def test_links_then_entity_map_then_id_then_same_name(self):
		accounts = [frappe._dict(name="Checking - UTC", account_name="Checking", quickbooks_id=None),
			frappe._dict(name="Bank Main - UTC", account_name="Bank Main", quickbooks_id=None),
			frappe._dict(name="Ads - UTC", account_name="Ads", quickbooks_id="7"),
			frappe._dict(name="Sales of Product Income - UTC", account_name="Sales of Product Income", quickbooks_id=None),
			frappe._dict(name="Nothing - UTC", account_name="Nothing", quickbooks_id=None)]

		def get_all(doctype, filters=None, fields=None, as_list=False, **kwargs):
			if doctype == "Account":
				return accounts
			return [("Bank Main - UTC", "35")]  # Entity Map

		settings = SimpleNamespace(get=lambda key, default=None: [frappe._dict(erpnext_account="Checking - UTC",
			qbo_account_id="35")])
		with mock.patch.object(frappe, "get_all", side_effect=get_all):
			mapping = rtb.erp_to_qbo("US Test Co", settings, ACCOUNTS)
		self.assertEqual(mapping, {"Checking - UTC": "35", "Bank Main - UTC": "35", "Ads - UTC": "7",
			"Sales of Product Income - UTC": "79"})

	def test_same_name_on_two_quickbooks_accounts_is_not_guessed(self):
		accounts = {**ACCOUNTS, "99": {"Id": "99", "Name": "Checking", "FullyQualifiedName": "Old:Checking"}}

		def get_all(doctype, filters=None, fields=None, as_list=False, **kwargs):
			return [frappe._dict(name="Checking - UTC", account_name="Checking", quickbooks_id=None)] \
				if doctype == "Account" else []

		with mock.patch.object(frappe, "get_all", side_effect=get_all):
			self.assertEqual(rtb.erp_to_qbo("US Test Co", SimpleNamespace(get=lambda k, d=None: []), accounts), {})


class TestERPNextSide(unittest.TestCase):
	def gl(self):
		return {"Checking - UTC": frappe._dict(root_type="Asset", prior=900, current=100),
			"Sales - UTC": frappe._dict(root_type="Income", prior=-5000, current=-700),
			"Ads - UTC": frappe._dict(root_type="Expense", prior=1000, current=50)}

	def test_trial_balance_terms(self):
		with mock.patch.object(rtb, "gl_by_account", return_value=self.gl()):
			erp = rtb.erp_trial_balance("US Test Co", D(2026, 1, 1), D(2026, 12, 22), ACCOUNTS, {})
		self.assertEqual(erp["Checking - UTC"], 1000)  # since inception
		self.assertEqual((erp["Sales - UTC"], erp["Ads - UTC"]), (-700, 50))  # fiscal year to date
		self.assertEqual(erp[("retained", "2")], -4000)  # earlier years' profit, debit minus credit

	def test_profit_and_loss_signs(self):
		mapping = {"Sales - UTC": "79", "Ads - UTC": "7"}
		with mock.patch.object(rtb, "gl_by_account", return_value=self.gl()):
			erp = rtb.erp_profit_and_loss("US Test Co", D(2026, 12, 1), D(2026, 12, 22), ACCOUNTS, mapping)
		self.assertEqual(erp, {"Sales - UTC": -700, "Ads - UTC": 50})  # debit minus credit, as QuickBooks after the turn


class TestRows(unittest.TestCase):
	def setUp(self):
		patcher = mock.patch.object(frappe, "get_cached_value", return_value="USD")
		patcher.start()
		self.addCleanup(patcher.stop)

	def test_accounts_of_one_quickbooks_account_are_added(self):
		mapping = {"Checking - UTC": "35", "Bank Main - UTC": "35", "Sales - UTC": "79"}
		rows = rtb.build_rows({"35": 600.0, "79": -700.0, "7": 0.0},
			{"Checking - UTC": 500.0, "Bank Main - UTC": 100.0, "Sales - UTC": -650.0, "Loose - UTC": 25.0},
			ACCOUNTS, mapping, "USD", 0)
		by_name = {r["qbo_account"]: r for r in rows}
		self.assertTrue(by_name["Checking"]["ok"])
		self.assertEqual(by_name["Checking"]["erp_accounts"], ["Bank Main - UTC", "Checking - UTC"])
		self.assertEqual((by_name["Sales of Product Income"]["diff"], by_name["Sales of Product Income"]["ok"]), (50.0, False))
		self.assertNotIn("Advertising", by_name)  # zero on both sides
		loose = rows[-1]
		self.assertEqual((loose["qbo_id"], loose["erp_accounts"], loose["ok"]), (None, ["Loose - UTC"], False))

	def test_opposite_signs_are_a_mismatch(self):
		rows = rtb.build_rows({"35": 100.0}, {"Checking - UTC": -100.0}, ACCOUNTS, {"Checking - UTC": "35"}, "USD", 0)
		self.assertEqual((rows[0]["quickbooks"], rows[0]["erpnext"], rows[0]["diff"], rows[0]["ok"]),
			(100.0, -100.0, -200.0, False))

	def test_zero_rows_on_request(self):
		rows = rtb.build_rows({"7": 0.0}, {}, ACCOUNTS, {}, "USD", 1)
		self.assertEqual([r["qbo_account"] for r in rows], ["Advertising"])

	def test_earlier_profit_on_retained_earnings(self):
		rows = rtb.build_rows({"2": -4000.0}, {("retained", "2"): -4000.0}, ACCOUNTS, {}, "USD", 0)
		self.assertTrue(rows[0]["ok"])
		self.assertEqual(rows[0]["earlier"], -4000.0)


class TestCauses(unittest.TestCase):
	def cause(self, row, qbo_id=None, types=None, context=None):
		row = {**rtb.make_row(qbo_id, "", row.get("erp_accounts", []), row.get("currency", "USD"), 0, 10), **row}
		context = context or frappe._dict(stock=set(), exchange=set(), round_off=None)
		with mock.patch.object(frappe, "get_cached_value", side_effect=lambda dt, name, field: (types or {}).get(name)):
			return rtb.causes(row, ACCOUNTS.get(qbo_id) or {}, "USD", context)

	def test_unmapped_both_ways(self):
		self.assertIn("not linked to QuickBooks", self.cause({"erp_accounts": ["Loose - UTC"]})[0])
		self.assertIn("unmapped", self.cause({}, qbo_id="35")[0])

	def test_stock_and_cost_of_goods_sold(self):
		self.assertTrue(any("owned by ERPNext" in c for c in self.cause({"erp_accounts": ["COGS - UTC"]}, qbo_id="80")))
		self.assertTrue(any("owned by ERPNext" in c for c in self.cause({"erp_accounts": ["Stores - UTC"]}, qbo_id="35",
			types={"Stores - UTC": "Stock"})))

	def test_income_account_from_the_item(self):
		self.assertTrue(any("#75" in c for c in self.cause({"erp_accounts": ["Sales - UTC"]}, qbo_id="79")))

	def test_retained_exchange_foreign(self):
		self.assertTrue(any("earlier years" in c for c in self.cause({"erp_accounts": ["RE - UTC"]}, qbo_id="2")))
		context = frappe._dict(stock=set(), exchange={"FX - UTC"}, round_off=None)
		self.assertTrue(any("exchange differences" in c for c in self.cause({"erp_accounts": ["FX - UTC"]}, qbo_id="7",
			context=context)))
		self.assertTrue(any("foreign-currency" in c for c in self.cause({"erp_accounts": ["AP EUR - UTC"],
			"currency": "EUR"}, qbo_id="95")))

	def test_records_not_synced(self):
		causes = self.cause({"erp_accounts": ["Ads - UTC"], "counts": {"erp_only": 2, "qbo_only": 1, "amount": 1,
			"erpnext_only_type": 3, "erp_other_account": 4, "qbo_other_account": 5}}, qbo_id="7")
		self.assertEqual(causes, ["2 ERPNext document(s) not in QuickBooks (records not synced yet)",
			"4 ERPNext document(s) booked on another account in QuickBooks",
			"3 ERPNext-only document(s): stock, revaluation, closing, assets",
			"1 QuickBooks transaction(s) not in ERPNext (records not pulled yet)",
			"5 QuickBooks transaction(s) booked on another account in ERPNext", "1 document(s) with a different amount"])

	def test_profit_and_loss_account_linked_to_a_balance_sheet_account(self):
		accounts = {**ACCOUNTS, "39": {"Id": "39", "Name": "Depreciation", "Classification": "Asset", "AccountType": "Fixed Asset"}}
		row = {**rtb.make_row("39", "Truck:Depreciation", ["Dep - UTC"], "USD", 0, 300), "erp_accounts": ["Dep - UTC"]}
		with mock.patch.object(frappe, "get_cached_value", side_effect=lambda dt, n, f: "Profit and Loss"
				if f == "report_type" else None):
			causes = rtb.causes(row, accounts["39"], "USD", frappe._dict(stock=set(), exchange=set(), round_off=None))
		self.assertTrue(causes[0].startswith("linked across statements"))

	def test_no_known_cause(self):
		self.assertEqual(self.cause({"erp_accounts": ["Ads - UTC"]}, qbo_id="7"),
			["no known cause: compare the account in both general ledgers"])


class TestDocuments(unittest.TestCase):
	def test_each_kind_of_difference(self):
		erp = {("Payment Entry", "ACC-PAY-1"): -100.0, ("Journal Entry", "ACC-JV-1"): 60.0,
			("Purchase Invoice", "ACC-PINV-9"): -30.0, ("Stock Entry", "MAT-STE-1"): 15.0,
			("Payment Entry", "ACC-PAY-2"): -20.0}
		qbo = {("BillPayment", "258"): {"type": "Bill Payment (Check)", "id": "258", "date": "2026-12-01", "number": "",
				"amount": -100.0},
			("JournalEntry", "300"): {"type": "Journal Entry", "id": "300", "date": "2026-12-02", "number": "JE-1",
				"amount": 50.0},
			("Deposit", "400"): {"type": "Deposit", "id": "400", "date": "2026-12-03", "number": "", "amount": 75.0}}
		ids = {("Payment Entry", "ACC-PAY-1"): {("BillPayment", "258")}, ("Journal Entry", "ACC-JV-1"): {(None, "300")},
			("Payment Entry", "ACC-PAY-2"): {("Payment", "999")}}
		with mock.patch.object(rtb, "erp_vouchers", return_value=erp), \
				mock.patch.object(rtb, "qbo_transactions", return_value=qbo), \
				mock.patch.object(rtb, "qbo_ids_of", return_value=ids), \
				mock.patch.object(rtb, "docs_of_qbo", return_value={}):
			docs, counts = rtb.documents(None, "US Test Co", {"qbo_id": "35", "erp_accounts": ["Checking - UTC"]},
				D(2026, 12, 1), D(2026, 12, 22))
		self.assertEqual(counts, {"erp_only": 1, "erp_other_account": 1, "erpnext_only_type": 1, "qbo_only": 1,
			"qbo_other_account": 0, "amount": 1})
		by_name = {(d["reference_name"] or d["qbo_txn"]): d for d in docs}
		self.assertEqual(by_name["ACC-JV-1"]["side"], "Different amount")
		self.assertEqual(by_name["ACC-PINV-9"]["note"], "not in QuickBooks")
		self.assertIn("another account (Payment 999)", by_name["ACC-PAY-2"]["note"])
		self.assertEqual(by_name["MAT-STE-1"]["note"], "never sent to QuickBooks")
		self.assertEqual((by_name["400"]["side"], by_name["400"]["note"]), ("QuickBooks only", "not in ERPNext (not pulled yet)"))
		self.assertNotIn("ACC-PAY-1", by_name)  # same amount in both

	def test_a_document_in_erpnext_on_another_account_is_not_called_not_pulled(self):
		qbo = {("Invoice", "93"): {"type": "Invoice", "id": "93", "date": "2026-12-01", "number": "1001", "amount": -38.4}}
		ref = frappe._dict(reference_doctype="Sales Invoice", reference_name="ACC-SINV-4")
		with mock.patch.object(rtb, "erp_vouchers", return_value={}), \
				mock.patch.object(rtb, "qbo_transactions", return_value=qbo), \
				mock.patch.object(rtb, "qbo_ids_of", return_value={}), \
				mock.patch.object(rtb, "docs_of_qbo", return_value={("Invoice", "93"): ref}):
			docs, counts = rtb.documents(None, "US Test Co", {"qbo_id": "7", "erp_accounts": ["Tax - UTC"]},
				D(2026, 12, 1), D(2026, 12, 22))
		self.assertEqual((counts["qbo_only"], counts["qbo_other_account"]), (0, 1))
		self.assertEqual(docs[0]["note"], "Sales Invoice ACC-SINV-4 has no entry on this account")

	def test_opposite_signs_on_a_document_are_a_difference(self):
		erp = {("Journal Entry", "ACC-JV-7"): 100.0}  # a debit in ERPNext
		qbo = {("JournalEntry", "700"): {"type": "Journal Entry", "id": "700", "date": "2026-12-05", "number": "JV-7",
			"amount": -100.0}}
		with mock.patch.object(rtb, "erp_vouchers", return_value=erp), \
				mock.patch.object(rtb, "qbo_transactions", return_value=qbo), \
				mock.patch.object(rtb, "qbo_ids_of", return_value={("Journal Entry", "ACC-JV-7"): {("JournalEntry", "700")}}), \
				mock.patch.object(rtb, "docs_of_qbo", return_value={}):
			docs, counts = rtb.documents(None, "US Test Co", {"qbo_id": "35", "erp_accounts": ["Checking - UTC"]},
				D(2026, 12, 1), D(2026, 12, 22))
		self.assertEqual(counts["amount"], 1)
		self.assertEqual((docs[0]["side"], docs[0]["erpnext"], docs[0]["quickbooks"]), ("Different amount", 100.0, -100.0))

	def test_same_credit_on_an_income_account_matches(self):
		api = FakeAPI({"reports/GeneralLedger": gl_report([("2026-12-01", "Invoice", "500", "1001", "100.00")])})
		with mock.patch.object(rtb, "erp_vouchers", return_value={("Sales Invoice", "ACC-SINV-1"): -100.0}), \
				mock.patch.object(rtb, "qbo_ids_of", return_value={("Sales Invoice", "ACC-SINV-1"): {("Invoice", "500")}}), \
				mock.patch.object(rtb, "docs_of_qbo", return_value={}):
			docs, counts = rtb.documents(api, "US Test Co", {"qbo_id": "79", "erp_accounts": ["Sales - UTC"]},
				D(2026, 12, 1), D(2026, 12, 22), sign=rtb.debit_sign(ACCOUNTS["79"]))
		self.assertEqual((docs, counts["amount"]), ([], 0))

	def test_a_payment_with_the_id_of_an_invoice_is_not_its_document(self):
		qbo = {("Payment", "74"): {"type": "Payment", "id": "74", "date": "2026-12-01", "number": "", "amount": -50.0}}
		with mock.patch.object(rtb, "erp_vouchers", return_value={("Sales Invoice", "ACC-SINV-74"): 50.0}), \
				mock.patch.object(rtb, "qbo_transactions", return_value=qbo), \
				mock.patch.object(rtb, "qbo_ids_of", return_value={("Sales Invoice", "ACC-SINV-74"): {("Invoice", "74")}}), \
				mock.patch.object(rtb, "docs_of_qbo", return_value={}):
			docs, counts = rtb.documents(None, "US Test Co", {"qbo_id": "84", "erp_accounts": ["Debtors - UTC"]},
				D(2026, 12, 1), D(2026, 12, 22))
		self.assertEqual((counts["amount"], counts["erp_other_account"], counts["qbo_only"]), (0, 1, 1))

	def test_entity_map_keys(self):
		self.assertEqual(rtb.map_key("CreditApplication", "164-163"), ("Payment", "164"))
		self.assertEqual(rtb.map_key("Invoice", 42), ("Invoice", "42"))
		self.assertEqual(rtb.txn_key({"value": "Bill Payment (Check)", "id": "258"}), ("BillPayment", "258"))
		self.assertEqual(rtb.txn_key({"value": "Inventory Adjust", "id": "9"}), ("InventoryAdjust", "9"))

	def test_docs_of_qbo_match_entity_and_id(self):
		rows = [frappe._dict(qbo_entity="Invoice", qbo_id="74", reference_doctype="Sales Invoice", reference_name="SI-74"),
			frappe._dict(qbo_entity="CreditApplication", qbo_id="74-70", reference_doctype="Journal Entry",
				reference_name="JV-74")]
		with mock.patch.object(frappe, "get_all", side_effect=lambda dt, filters, fields: [r for r in rows
				if filters.get("qbo_entity") == "CreditApplication" and r.qbo_entity == "CreditApplication"
				or "qbo_id" in filters and r.qbo_entity != "CreditApplication"]):
			found = rtb.docs_of_qbo([("Payment", "74"), ("Invoice", "74")])
		self.assertEqual({k: v.reference_name for k, v in found.items()}, {("Invoice", "74"): "SI-74",
			("Payment", "74"): "JV-74"})

	def test_zero_documents_are_not_differences(self):
		qbo = {("Invoice", "190"): {"type": "Invoice", "id": "190", "date": "2026-12-01", "number": "", "amount": 0.0}}
		with mock.patch.object(rtb, "erp_vouchers", return_value={("Journal Entry", "JV-0"): 0.0}), \
				mock.patch.object(rtb, "qbo_transactions", return_value=qbo), \
				mock.patch.object(rtb, "qbo_ids_of", return_value={}), mock.patch.object(rtb, "docs_of_qbo", return_value={}):
			docs, counts = rtb.documents(None, "US Test Co", {"qbo_id": "84", "erp_accounts": ["Debtors - UTC"]},
				D(2026, 12, 1), D(2026, 12, 22))
		self.assertEqual((docs, sum(counts.values())), ([], 0))

	def test_list_is_capped_largest_first(self):
		erp = {("Journal Entry", f"JV-{i}"): float(i) for i in range(1, 50)}
		with mock.patch.object(rtb, "erp_vouchers", return_value=erp), \
				mock.patch.object(rtb, "qbo_transactions", return_value={}), \
				mock.patch.object(rtb, "qbo_ids_of", return_value={}), mock.patch.object(rtb, "docs_of_qbo", return_value={}):
			docs, counts = rtb.documents(None, "US Test Co", {"qbo_id": "7", "erp_accounts": ["Ads - UTC"]},
				D(2026, 1, 1), D(2026, 12, 31))
		self.assertEqual((len(docs), counts["erp_only"], docs[0]["reference_name"]), (rtb.DOC_LIMIT, 49, "JV-49"))


class TestCheck(unittest.TestCase):
	def setUp(self):
		self.settings = SimpleNamespace(company="US Test Co", is_connected=1, get=lambda key, default=None: [])
		self.api = FakeAPI({"preferences": PREFS,
			"reports/TrialBalance": tb_report([("35", "Checking", "1000.00", ""), ("79", "Sales", "", "700.00")]),
			"reports/ProfitAndLoss": pl_report([("79", "Sales", "700.00")]),
			"reports/GeneralLedger": gl_report([])})
		patches = [mock.patch.object(rtb, "erp_to_qbo", return_value={"Checking - UTC": "35", "Sales - UTC": "79"}),
			mock.patch.object(rtb, "gl_by_account", return_value={
				"Checking - UTC": frappe._dict(root_type="Asset", prior=900, current=100),
				"Sales - UTC": frappe._dict(root_type="Income", prior=0, current=-650)}),
			mock.patch.object(rtb, "erp_vouchers", return_value={}),
			mock.patch.object(rtb, "stock_context", return_value=frappe._dict(stock=set(), exchange=set(), round_off=None)),
			mock.patch.object(frappe, "get_cached_value", return_value="USD")]
		for p in patches:
			p.start()
			self.addCleanup(p.stop)

	def test_trial_balance(self):
		result = rtb.check("US Test Co", as_of="2026-12-22", api=self.api, settings=self.settings)
		self.assertEqual((result["match"], result["mismatch"], result["period"]), (1, 1, (D(2026, 1, 1), D(2026, 12, 22))))
		sales = next(r for r in result["rows"] if r["qbo_id"] == "79")
		self.assertEqual((sales["quickbooks"], sales["erpnext"], sales["diff"]), (-700.0, -650.0, 50.0))
		self.assertTrue(any("#75" in c for c in sales["causes"]))
		self.assertEqual([c[1]["start_date"] for c in self.api.calls if c[0] == "reports/GeneralLedger"], ["2026-01-01",
			"2026-02-01", "2026-03-01", "2026-04-01", "2026-05-01", "2026-06-01", "2026-07-01", "2026-08-01",
			"2026-09-01", "2026-10-01", "2026-11-01", "2026-12-01"])  # drill-down of the difference only

	def test_one_general_ledger_request_a_month_for_all_differences(self):
		api = FakeAPI({**self.api.answers, "reports/TrialBalance": tb_report([("35", "Checking", "1000.00", ""),
			("79", "Sales", "", "700.00"), ("7", "Advertising", "40.00", "")])})
		with mock.patch.object(rtb, "erp_to_qbo", return_value={"Sales - UTC": "79"}):
			result = rtb.check("US Test Co", as_of="2026-12-22", api=api, settings=self.settings)
		self.assertGreaterEqual(result["mismatch"], 2)
		gl = [c[1] for c in api.calls if c[0] == "reports/GeneralLedger"]
		self.assertEqual(len(gl), 12)  # one a month, not one per account and month
		self.assertTrue(all(set(c["account"].split(",")) >= {"7", "79"} for c in gl))

	def test_profit_and_loss_without_documents(self):
		result = rtb.check("US Test Co", kind=rtb.PROFIT_AND_LOSS, from_date="2026-12-01", to_date="2026-12-22",
			show_documents=0, api=self.api, settings=self.settings)
		row = result["rows"][0]
		self.assertEqual((row["quickbooks"], row["erpnext"], row["diff"]), (-700.0, -650.0, 50.0))  # credits
		self.assertFalse(any(c[0] == "reports/GeneralLedger" for c in self.api.calls))

	def test_reconcile_section_survives_a_failure(self):
		with mock.patch.object(rtb, "check", side_effect=frappe.ValidationError("QuickBooks error 3200")):
			self.assertEqual(reconcile.trial_balance(self.api, "US Test Co", self.settings)["mismatch"], 1)


class TestReadOnly(unittest.TestCase):
	"""The whole check, report included, against this site's database: every
	query is a SELECT and QuickBooks only gets GET requests."""

	def test_no_writes(self):
		from quickbooks_connector.quickbooks_connector.report.quickbooks_trial_balance_check import (
			quickbooks_trial_balance_check as report,
		)

		company = frappe.db.get_value("Company", {}, "name") or "No Company"
		settings = SimpleNamespace(company=company, is_connected=1, get=lambda key, default=None: [])
		api = FakeAPI({"preferences": PREFS, "reports/TrialBalance": tb_report([("35", "Checking", "10.00", "")]),
			"reports/ProfitAndLoss": pl_report([("79", "Sales", "5.00")]), "reports/GeneralLedger": gl_report([
				("2026-12-01", "Deposit", "400", "", "10.00")])})
		statements = []
		real_sql = frappe.db.sql

		def recording_sql(query, *args, **kwargs):
			statements.append(str(query))
			return real_sql(query, *args, **kwargs)

		def no_write(*args, **kwargs):
			raise AssertionError("write to ERPNext")

		with mock.patch.object(frappe.db, "sql", side_effect=recording_sql), \
				mock.patch.object(frappe.db, "set_value", side_effect=no_write), \
				mock.patch.object(frappe.db, "commit", side_effect=no_write), \
				mock.patch("frappe.model.document.Document.save", side_effect=no_write), \
				mock.patch("frappe.model.document.Document.insert", side_effect=no_write), \
				mock.patch("quickbooks_connector.core.client.QuickBooksAPI", return_value=api), \
				mock.patch("quickbooks_connector.core.settings.get_settings", return_value=settings):
			tb = rtb.check(company, as_of="2026-12-22", api=api, settings=settings, show_zero=1)
			pl = rtb.check(company, kind=rtb.PROFIT_AND_LOSS, from_date="2026-12-01", to_date="2026-12-22", api=api,
				settings=settings)
			columns, data, message = report.execute({"company": company, "kind": "Trial Balance", "as_of": "2026-12-22",
				"show_documents": 1})
		self.assertTrue(statements)
		writes = [s for s in statements if s.strip().split(None, 1)[0].lower() not in ("select", "with", "show", "set")]
		self.assertEqual(writes, [])
		self.assertTrue(all(s.strip().lower().startswith("select") for s in statements
			if not s.strip().lower().startswith(("show", "set", "with"))))
		self.assertTrue(api.calls)
		self.assertTrue(tb["rows"] and pl["rows"] is not None)
		self.assertIn("Trial Balance", message)
		self.assertEqual({c["fieldname"] for c in columns} >= {"qbo_account", "quickbooks", "erpnext", "diff", "cause"}, True)
		self.assertTrue(any(row.get("indent") == 0 for row in data))
