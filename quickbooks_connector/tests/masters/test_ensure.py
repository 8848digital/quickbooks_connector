"""Tests for qb_masters.py (two-way master data). QuickBooks and the database
are mocked: nothing is sent to Intuit and nothing is written to the site."""

import re
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest import mock

import frappe

from quickbooks_connector.core import address as qb_address
from quickbooks_connector.masters import ensure as qb_masters
from quickbooks_connector.core import client as core_client
from quickbooks_connector.purchases import bill_push as bill_push
from quickbooks_connector.sales import invoice_push as invoice_push
from quickbooks_connector.tests.utils import Capture, item_row, make_pi, make_settings, make_si

M = "quickbooks_connector.masters.ensure"

QB_ACCOUNTS = [
	{"Id": "6", "Name": "Refunds", "AccountSubType": "DiscountsRefundsGiven"},
	{"Id": "1", "Name": "Services", "AccountSubType": "ServiceFeeIncome"},
	{"Id": "79", "Name": "Sales of Product Income", "AccountSubType": "SalesOfProductIncome"},
	{"Id": "80", "Name": "Cost of Goods Sold", "AccountSubType": "SuppliesMaterialsCogs"},
]


class FakeQB:
	"""QuickBooksAPI stand-in: answers queries from `records`, records POSTs."""

	def __init__(self, settings=None, records=None, create_error=None):
		self.settings = settings or make_settings()
		self.records = records or {}  # entity -> list of rows
		self.create_error = create_error
		self.queries, self.posts = [], []
		self._next_id = 500

	def make_request(self, endpoint, method="GET", data=None, params=None, **kwargs):
		if endpoint == "query":
			sql = params["query"]
			self.queries.append(sql)
			entity = re.search(r"FROM (\w+)", sql).group(1)
			rows = self.records.get(entity, [])
			match = re.search(r"WHERE (\w+) = '((?:[^'\\]|\\.)*)'", sql)
			if match and entity != "Account":
				field, value = match.group(1), match.group(2).replace("\\'", "'")
				rows = [r for r in rows if r.get(field) == value]
			return {"QueryResponse": {entity: rows} if rows else {}}
		if method == "POST":
			self.posts.append((endpoint, data))
			if self.create_error:
				frappe.throw(self.create_error)
			entity = {"customer": "Customer", "vendor": "Vendor", "item": "Item"}.get(endpoint)
			if entity:
				self._next_id += 1
				return {entity: {"Id": str(self._next_id), **data}}
			return {endpoint.capitalize(): {"Id": "100"}}
		return {}


class FakeDB:
	"""Stateful frappe.db: set_value() is visible to later get_value() calls."""

	def __init__(self, docs):
		self.docs = docs  # (doctype, name) -> SimpleNamespace
		self.set_calls = []

	def get_value(self, doctype, filters=None, fieldname=None, *args, **kwargs):
		if isinstance(filters, str):
			doc = self.docs.get((doctype, filters))
			return getattr(doc, fieldname, None) if doc else None
		if isinstance(filters, dict):
			for (dt, name), doc in self.docs.items():
				if dt == doctype and all(self._match(doc, name, k, v) for k, v in filters.items()):
					return name
		return None

	@staticmethod
	def _match(doc, name, key, cond):
		value = name if key == "name" else getattr(doc, key, None)
		if isinstance(cond, list):
			op, arg = cond
			if op == "!=":
				return value != arg
			if op == "is":
				return bool(value) == (arg == "set")
		return value == cond

	def set_value(self, doctype, name, field, value, *args, **kwargs):
		self.set_calls.append((doctype, name, field, value))
		if (doctype, name) in self.docs:  # the pushed invoice itself is not a master here (#31 writes its id)
			setattr(self.docs[(doctype, name)], field, value)


def customer(name="New Cust", **kw):
	values = dict(
		name=name, customer_name=name, customer_type="Company", email_id=None, mobile_no=None,
		customer_primary_address=None, quickbooks_id=None,
	)
	values.update(kw)
	return SimpleNamespace(get=lambda k, d=None: values.get(k, d), **values)


def supplier(name="New Supp", **kw):
	values = dict(
		name=name, supplier_name=name, supplier_type="Company", email_id=None, mobile_no=None,
		supplier_primary_address=None, quickbooks_id=None,
	)
	values.update(kw)
	return SimpleNamespace(get=lambda k, d=None: values.get(k, d), **values)


def item(code="NEW-1", **kw):
	values = dict(
		name=code, item_code=code, item_name=f"{code} name", description=None, is_stock_item=0,
		is_sales_item=1, is_purchase_item=1, disabled=0, quickbooks_id=None,
	)
	values.update(kw)
	return SimpleNamespace(get=lambda k, d=None: values.get(k, d), **values)


class MasterHarness:
	def __init__(self, docs=(), settings=None, records=None, create_error=None, income_id=None):
		self.income_id = income_id
		self.settings = settings or make_settings()
		self.qb = FakeQB(self.settings, records or {"Account": QB_ACCOUNTS}, create_error)
		self.db = FakeDB({(d.doctype, d.name): d for d in docs})
		self._stack = ExitStack()

	def __enter__(self):
		p = self._stack.enter_context
		p(mock.patch.object(frappe, "db", mock.MagicMock()))
		frappe.db.get_value.side_effect = self.db.get_value
		frappe.db.set_value.side_effect = self.db.set_value
		p(mock.patch.object(frappe, "get_doc", side_effect=lambda dt, name=None, *a, **k: self.db.docs[(dt, name)]))
		p(mock.patch("quickbooks_connector.core.settings.get_settings", return_value=self.settings))
		p(mock.patch("quickbooks_connector.core.client.QuickBooksAPI", return_value=self.qb))
		p(mock.patch("quickbooks_connector.purchases.bill_lines.get_qb_expense_account_id", return_value=None))
		self.log = p(mock.patch(f"{M}._log"))
		p(mock.patch(f"{M}._primary_bill_addr", return_value={}))
		# the item's ERPNext income account has no QuickBooks account: the setting / first income account
		p(mock.patch("quickbooks_connector.masters.item_accounts.qbo_income_id", return_value=self.income_id))
		return self

	def __exit__(self, *exc):
		return self._stack.__exit__(*exc)


def _with_doctype(doc, doctype):
	doc.doctype = doctype
	return doc


def C(*a, **k):
	return _with_doctype(customer(*a, **k), "Customer")


def S(*a, **k):
	return _with_doctype(supplier(*a, **k), "Supplier")


def I(*a, **k):
	return _with_doctype(item(*a, **k), "Item")


class TestNames(unittest.TestCase):
	def test_colon_replaced(self):
		# "a:b" would make QuickBooks create parent "a" with sub-item "b"
		self.assertEqual(qb_masters.qb_name("Parts: Bolts"), "Parts- Bolts")

	def test_whitespace_flattened_and_truncated(self):
		self.assertEqual(qb_masters.qb_name("  A \t B\nC  "), "A B C")
		self.assertEqual(len(qb_masters.qb_name("x" * 300)), 100)
		self.assertEqual(qb_masters.qb_name(None), "")

	def test_quote(self):
		self.assertEqual(qb_masters._quote("Amy's"), "Amy\\'s")


class TestAutoCreateSetting(unittest.TestCase):
	def test_default_on(self):
		self.assertTrue(qb_masters.auto_create_enabled(make_settings()))
		self.assertTrue(qb_masters.auto_create_enabled(make_settings(auto_create_masters=None)))

	def test_off(self):
		self.assertFalse(qb_masters.auto_create_enabled(make_settings(auto_create_masters=0)))
		self.assertFalse(qb_masters.auto_create_enabled(make_settings(auto_create_masters="0")))


class TestEnsureMaster(unittest.TestCase):
	def test_existing_id_makes_no_call(self):
		with MasterHarness([C(quickbooks_id="58")]) as h:
			self.assertEqual(qb_masters.ensure_master("Customer", "New Cust"), "58")
		self.assertEqual(h.qb.queries + h.qb.posts, [])

	def test_links_same_named_record(self):
		records = {"Customer": [{"Id": "7", "DisplayName": "New Cust"}]}
		with MasterHarness([C()], records=records) as h:
			self.assertEqual(qb_masters.ensure_master("Customer", "New Cust"), "7")
		self.assertEqual(h.qb.posts, [])
		self.assertEqual(h.db.set_calls, [("Customer", "New Cust", "quickbooks_id", "7")])
		self.assertEqual(h.log.call_args[0][0], "Customer Linked in QuickBooks")

	def test_query_escapes_apostrophe(self):
		records = {"Customer": [{"Id": "1", "DisplayName": "Amy's Bird Sanctuary"}]}
		with MasterHarness([C("Amy's Bird Sanctuary")], records=records) as h:
			self.assertEqual(qb_masters.ensure_master("Customer", "Amy's Bird Sanctuary"), "1")
		self.assertIn("DisplayName = 'Amy\\'s Bird Sanctuary'", h.qb.queries[0])

	def test_refuses_id_linked_to_another_record(self):
		records = {"Customer": [{"Id": "7", "DisplayName": "New Cust"}]}
		other = C("Other", customer_name="New Cust", quickbooks_id="7")
		with MasterHarness([C(), other], records=records) as h:
			with self.assertRaises(frappe.ValidationError) as ctx:
				qb_masters.ensure_master("Customer", "New Cust")
		self.assertIn("already linked to Customer Other", str(ctx.exception))
		self.assertEqual(h.db.set_calls, [])

	def test_creates_customer(self):
		cust = C(email_id="a@b.com", mobile_no="555")
		with MasterHarness([cust]) as h:
			qb_id = qb_masters.ensure_master("Customer", "New Cust")
		endpoint, payload = h.qb.posts[0]
		self.assertEqual(endpoint, "customer")
		self.assertEqual(payload["DisplayName"], "New Cust")
		self.assertEqual(payload["CompanyName"], "New Cust")
		self.assertEqual(payload["PrimaryEmailAddr"], {"Address": "a@b.com"})
		self.assertEqual(payload["PrimaryPhone"], {"FreeFormNumber": "555"})
		self.assertEqual(cust.quickbooks_id, qb_id)
		self.assertEqual(h.log.call_args[0][0], "Customer Created in QuickBooks")

	def test_individual_has_no_company_name(self):
		with MasterHarness([C(customer_type="Individual")]) as h:
			qb_masters.ensure_master("Customer", "New Cust")
		self.assertNotIn("CompanyName", h.qb.posts[0][1])

	def test_creates_vendor(self):
		with MasterHarness([S()]) as h:
			qb_masters.ensure_master("Supplier", "New Supp")
		self.assertEqual(h.qb.posts[0][0], "vendor")
		self.assertIn("FROM Vendor WHERE DisplayName = 'New Supp'", h.qb.queries[0])

	def test_duplicate_name_across_entities(self):
		# QuickBooks DisplayName is unique across customers, vendors and employees
		error = "QuickBooks error 6240: Duplicate Name Exists Error - The name supplied already exists."
		with MasterHarness([C()], create_error=error) as h:
			with self.assertRaises(frappe.ValidationError) as ctx:
				qb_masters.ensure_master("Customer", "New Cust")
		self.assertIn("already used by another QuickBooks customer, vendor or employee", str(ctx.exception))
		self.assertEqual(h.db.set_calls, [])

	def test_other_errors_propagate(self):
		with MasterHarness([C()], create_error="QuickBooks error 2020: Required param missing") as h:
			with self.assertRaises(frappe.ValidationError) as ctx:
				qb_masters.ensure_master("Customer", "New Cust")
		self.assertIn("2020", str(ctx.exception))


class TestItemPayload(unittest.TestCase):
	def _create(self, doc, settings=None, records=None):
		with MasterHarness([doc], settings=settings, records=records) as h:
			qb_masters.ensure_master("Item", doc.name)
		return h.qb.posts[0][1]

	def test_service_item(self):
		payload = self._create(I(description="<p>Hourly <b>work</b></p>"))
		self.assertEqual(payload["Name"], "NEW-1")
		self.assertEqual(payload["Type"], "Service")
		self.assertEqual(payload["Description"], "NEW-1 name")  # decision: item_name is the description
		self.assertTrue(payload["Active"])

	def test_stock_item_is_non_inventory(self):
		# ERPNext owns stock: QuickBooks must not track a second quantity
		self.assertEqual(self._create(I(is_stock_item=1))["Type"], "NonInventory")

	def test_description_falls_back_to_item_name(self):
		self.assertEqual(self._create(I())["Description"], "NEW-1 name")

	def test_accounts_auto_picked(self):
		payload = self._create(I())
		self.assertEqual(payload["IncomeAccountRef"], {"value": "79"})  # Sales of Product Income
		self.assertEqual(payload["ExpenseAccountRef"], {"value": "80"})  # COGS

	def test_accounts_from_settings(self):
		settings = make_settings(qb_item_income_account="1", qb_item_expense_account="12")
		payload = self._create(I(), settings=settings)
		self.assertEqual(payload["IncomeAccountRef"], {"value": "1"})
		self.assertEqual(payload["ExpenseAccountRef"], {"value": "12"})

	def test_sales_only_item(self):
		payload = self._create(I(is_purchase_item=0))
		self.assertIn("IncomeAccountRef", payload)
		self.assertNotIn("ExpenseAccountRef", payload)

	def test_purchase_only_item(self):
		payload = self._create(I(is_sales_item=0))
		self.assertNotIn("IncomeAccountRef", payload)
		self.assertIn("ExpenseAccountRef", payload)

	def test_no_income_account_in_quickbooks(self):
		with MasterHarness([I()], records={"Account": []}):
			with self.assertRaises(frappe.ValidationError):
				qb_masters.ensure_master("Item", "NEW-1")

	def test_prefers_top_level_item_when_linking(self):
		records = {
			"Account": QB_ACCOUNTS,
			"Item": [
				{"Id": "7", "Name": "Installation", "FullyQualifiedName": "Services:Installation"},
				{"Id": "9", "Name": "Installation", "FullyQualifiedName": "Installation"},
			],
		}
		with MasterHarness([I("Installation")], records=records):
			self.assertEqual(qb_masters.ensure_master("Item", "Installation"), "9")


class TestItemIncomeAccount(unittest.TestCase):
	"""#91: a new item made in ERPNext takes the QuickBooks account of its ERPNext income account."""

	def test_mapped_income_account_is_sent(self):
		with MasterHarness([I()], income_id="1150040002") as h:
			qb_masters.ensure_master("Item", "NEW-1")
		self.assertEqual(h.qb.posts[0][1]["IncomeAccountRef"], {"value": "1150040002"})

	def test_charge_item_keeps_the_default_rule(self):
		doc = I("ERPNext charge - Freight")
		with mock.patch("quickbooks_connector.masters.item_accounts.qbo_income_id", return_value="1150040002") as mapped:
			api = SimpleNamespace(settings=make_settings(company="US Test Co"))
			with mock.patch.object(qb_masters, "income_account_id", return_value="79"):
				self.assertEqual(qb_masters.item_income_id(doc, api), "79")
		mapped.assert_not_called()


class TestDocumentMasters(unittest.TestCase):
	def test_sales_invoice_masters(self):
		si = make_si(customer="New Cust", items=[item_row("NEW-1"), item_row("NEW-2"), item_row("NEW-1")])
		docs = [C(), I("NEW-1"), I("NEW-2")]
		with MasterHarness(docs) as h:
			qb_masters.ensure_sales_masters(si)
		# one customer, each distinct item once
		self.assertEqual([e for e, _ in h.qb.posts], ["customer", "item", "item"])

	def test_purchase_invoice_masters(self):
		pi = make_pi(supplier="New Supp", items=[item_row("NEW-1")])
		with MasterHarness([S(), I("NEW-1")]) as h:
			qb_masters.ensure_purchase_masters(pi)
		self.assertEqual([e for e, _ in h.qb.posts], ["vendor", "item"])

	def test_setting_off_does_nothing(self):
		si = make_si(customer="New Cust", items=[item_row("NEW-1")])
		with MasterHarness([C(), I("NEW-1")], settings=make_settings(auto_create_masters=0)) as h:
			qb_masters.ensure_sales_masters(si)
		self.assertEqual(h.qb.queries + h.qb.posts, [])


class TestInvoicePushCreatesMasters(unittest.TestCase):
	"""End to end through create_qb_invoice_from_sales_invoice / bill builder."""

	def _run(self, doc, docs, builder):
		state = FakeDB({(d.doctype, d.name): d for d in docs})
		cap = Capture()
		qb = FakeQB(cap.settings, {"Account": QB_ACCOUNTS})
		# masters go through the fake QuickBooks; invoices / bills through Capture
		cap.api_instance.make_request.side_effect = lambda ep, *a, **k: (
			qb.make_request(ep, *a, **k) if ep in ("query", "customer", "vendor", "item") else cap._make_request(ep, *a, **k)
		)

		def get_value(doctype, filters=None, fieldname=None, *a, **k):
			if doctype in ("Customer", "Supplier", "Item"):
				return state.get_value(doctype, filters, fieldname)
			return api_fake_get_value(doctype, filters, fieldname, *a, **k)

		from quickbooks_connector.tests.utils import fake_get_value as api_fake_get_value

		with cap:
			frappe.db.get_value.side_effect = get_value
			frappe.db.set_value.side_effect = state.set_value
			with mock.patch.object(frappe, "get_doc", side_effect=lambda dt, name=None, *a, **k: state.docs[(dt, name)]), \
				mock.patch(f"{M}._log"), mock.patch(f"{M}._primary_bill_addr", return_value={}), \
				mock.patch("quickbooks_connector.masters.item_accounts.qbo_income_id", return_value=None):
				builder(doc)
		return cap, qb

	def test_sales_invoice_creates_customer_and_item_first(self):
		si = make_si(customer="New Cust", items=[item_row("NEW-1")])
		cap, qb = self._run(si, [C(), I("NEW-1")], invoice_push.create_qb_invoice_from_sales_invoice)
		self.assertEqual([e for e, _ in qb.posts], ["customer", "item"])
		invoice = cap.posted("invoice")
		self.assertEqual(invoice["CustomerRef"], {"value": "501"})
		self.assertEqual(invoice["Line"][0]["SalesItemLineDetail"]["ItemRef"], {"value": "502"})

	def test_bill_creates_vendor_first(self):
		pi = make_pi(supplier="New Supp", items=[item_row("NEW-1")])
		cap, qb = self._run(pi, [S(), I("NEW-1")], bill_push.create_qb_bill_from_purchase_invoice)
		self.assertEqual([e for e, _ in qb.posts], ["vendor", "item"])
		self.assertEqual(cap.posted("bill")["VendorRef"], {"value": "501"})

	def test_failure_marks_invoice_and_stops(self):
		si = make_si(customer="New Cust", items=[item_row("NEW-1")])
		state = FakeDB({("Customer", "New Cust"): C()})
		with Capture() as cap:
			cap.api_instance.make_request.side_effect = FakeQB(
				cap.settings, {}, create_error="QuickBooks error 6240: Duplicate Name Exists Error"
			).make_request
			frappe.db.get_value.side_effect = state.get_value
			with mock.patch.object(frappe, "get_doc", side_effect=lambda dt, name=None, *a, **k: state.docs[(dt, name)]), \
				mock.patch(f"{M}._log"), mock.patch(f"{M}._primary_bill_addr", return_value={}), \
				mock.patch("quickbooks_connector.masters.item_accounts.qbo_income_id", return_value=None):
				with self.assertRaises(frappe.ValidationError):
					invoice_push.create_qb_invoice_from_sales_invoice(si)
			marked = invoice_push._mark_sales_invoice_sync_error.call_args[0][1]
		self.assertIn("already used by another QuickBooks", marked)
		self.assertEqual(cap.posted_all("invoice"), [])


class TestPushMissing(unittest.TestCase):
	def test_continues_after_a_failure(self):
		calls = []

		def ensure(doctype, name, api=None):
			calls.append(name)
			if name == "Bad":
				frappe.throw("boom")
			return "1"

		with mock.patch(f"{M}.unlinked_names", side_effect=lambda dt: ["Good", "Bad", "Good2"] if dt == "Customer" else []), \
			mock.patch(f"{M}.ensure_master", side_effect=ensure), \
			mock.patch.object(frappe, "db", mock.MagicMock()), mock.patch.object(frappe, "clear_messages"):
			summary = qb_masters.push_missing(("Customer", "Item"), api=object())
		self.assertEqual(calls, ["Good", "Bad", "Good2"])
		self.assertEqual(summary["Customer"]["synced"], 2)
		self.assertEqual(summary["Customer"]["failed"], 1)
		self.assertEqual(summary["Customer"]["errors"][0]["name"], "Bad")
		self.assertEqual(summary["Item"], {"synced": 0, "failed": 0, "errors": []})


class TestFindUnlinked(unittest.TestCase):
	def test_filters(self):
		with mock.patch.object(frappe, "db", mock.MagicMock()):
			frappe.db.get_value.return_value = "SKU001"
			self.assertEqual(qb_masters.find_unlinked("Item", "SKU001"), "SKU001")
			args = frappe.db.get_value.call_args[0]
		self.assertEqual(args[1], {"item_code": "SKU001", "quickbooks_id": ["is", "not set"]})

	def test_empty_name(self):
		self.assertIsNone(qb_masters.find_unlinked("Customer", ""))


class TestFaultMessage(unittest.TestCase):
	def test_parses_fault(self):
		body = (
			'{"Fault":{"Error":[{"Message":"Duplicate Name Exists Error",'
			'"Detail":"The name supplied already exists. : Id=4","code":"6240"}],"type":"ValidationFault"}}'
		)
		self.assertEqual(
			core_client.qb_fault_message(body),
			"QuickBooks error 6240: Duplicate Name Exists Error - The name supplied already exists. : Id=4",
		)

	def test_parses_lower_case_fault(self):
		# GET of a deleted Transfer (sandbox, 16 Dec)
		body = ('{"fault":{"error":[{"message":"Object Not Found","detail":"Object Not Found : Something you\'re trying '
			'to use has been made inactive.","code":"610","element":""}],"type":"ValidationFault"}}')
		self.assertEqual(core_client._fault_codes(body), {"610"})
		self.assertTrue(core_client.qb_fault_message(body).startswith("QuickBooks error 610: Object Not Found - Object Not Found"))

	def test_not_a_fault(self):
		self.assertIsNone(core_client.qb_fault_message("<html>502</html>"))
		self.assertIsNone(core_client.qb_fault_message(""))
		self.assertIsNone(core_client.qb_fault_message('{"ok": 1}'))

	def test_http_error_keeps_body(self):
		# requests.Response is falsy for 4xx: the body used to be dropped.
		import requests

		response = requests.Response()
		response.status_code = 400
		response._content = b'{"Fault":{"Error":[{"Message":"Bad","code":"2020"}]}}'
		error = requests.exceptions.HTTPError("400 Client Error", response=response)
		client = core_client.QuickBooksAPI.__new__(core_client.QuickBooksAPI)
		client.settings = make_settings(environment="Sandbox", api_endpoint_sandbox=None)
		client.max_retries, client.timeout = 0, 1
		with mock.patch("quickbooks_connector.core.oauth.get_valid_access_token", return_value="t"), \
			mock.patch("quickbooks_connector.core.client.requests.request", side_effect=error), \
			mock.patch.object(frappe, "log_error"):
			with self.assertRaises(frappe.ValidationError) as ctx:
				client.make_request("item", method="POST", data={})
		self.assertEqual(str(ctx.exception), "QuickBooks error 2020: Bad")


class TestBillAddr(unittest.TestCase):
	def test_us_state_code(self):
		addr = {"address_line1": "1 Main St", "city": "Austin", "state": "Texas", "pincode": "78701", "country": "United States"}
		self.assertEqual(
			qb_address.bill_addr(addr, make_settings(qb_region="US")),
			{"Line1": "1 Main St", "City": "Austin", "PostalCode": "78701", "Country": "United States", "CountrySubDivisionCode": "TX"},
		)

	def test_empty(self):
		self.assertEqual(qb_address.bill_addr(None, make_settings()), {})
		self.assertEqual(qb_address.bill_addr({"address_line1": None}, make_settings()), {})


def tearDownModule():
	from quickbooks_connector.tests.utils import reset_controllers

	reset_controllers()
