"""Shared fixtures for payload tests.

Everything that talks to QuickBooks or the database is mocked, so these
tests never call Intuit and never write to the site's database.
"""

from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from unittest import mock

import frappe


TAX_ACCOUNT = "VAT - TC"
FREIGHT_ACCOUNT = "Freight - TC"

QB_IDS = {
	("Customer", "quickbooks_id"): {"Cust A": "58"},
	("Supplier", "quickbooks_id"): {"Supp A": "41"},
	("Item", "quickbooks_id"): {"ITEM-1": "11", "ITEM-2": "12"},
	("Customer", "email_id"): {"Cust A": "cust@example.com"},
	("Account", "account_type"): {TAX_ACCOUNT: "Tax", FREIGHT_ACCOUNT: "Chargeable"},
}

EXPENSE_ACCOUNT_QB_ID = "77"


def make_settings(**overrides):
	"""A settings object that behaves like a Document for getattr(..., default).

	SimpleNamespace is used on purpose: like a frappe Document, a missing
	attribute falls back to the getattr default instead of returning None.
	"""
	values = dict(
		name="Quickbooks Setting",
		company="Test Co",
		realm_id_company_id="123",
		default_tax_code="12",
		default_country=None,
		is_connected=1,
	)
	values.update(overrides)
	return SimpleNamespace(**values)


def fake_get_value(doctype, filters=None, fieldname=None, *args, **kwargs):
	if doctype == "QuickBooks Entity Map":
		return None  # no earlier push of the document (api._earlier_push)
	if doctype == "Account" and fieldname == "quickbooks_id" and isinstance(filters, list):
		# expense account lookup used by the bill builders
		return EXPENSE_ACCOUNT_QB_ID
	if doctype in ("Sales Invoice", "Purchase Invoice") and fieldname == "quickbooks_id":
		return "900"  # QB id of the original (amended_from) document
	return QB_IDS.get((doctype, fieldname), {}).get(filters)


def tax_row(rate, amount, account=TAX_ACCOUNT, after_discount=None, charge_type="On Net Total"):
	return SimpleNamespace(
		rate=rate,
		tax_amount=amount,
		tax_amount_after_discount_amount=amount if after_discount is None else after_discount,
		account_head=account,
		charge_type=charge_type,
		description=account,
	)


def item_row(code="ITEM-1", qty=2, rate=50.0):
	return SimpleNamespace(
		item_code=code,
		item_name=f"{code} name",
		description=f"{code} description",
		qty=qty,
		rate=rate,
		amount=qty * rate,
	)


def _doc(**values):
	doc = SimpleNamespace(**values)
	# record db_set() calls on the doc itself so tests can assert them
	doc.db_set = lambda field, value=None, *a, **k: setattr(doc, field, value)
	return doc


def make_si(rate=20, items=None, extra_taxes=None, **overrides):
	items = items if items is not None else [item_row()]
	net = sum(i.amount for i in items)
	taxes = [tax_row(rate, round(net * rate / 100, 2))] if rate else []
	taxes += extra_taxes or []
	values = dict(
		name="SINV-0001",
		customer="Cust A",
		posting_date="2026-01-15",
		due_date="2026-02-14",
		items=items,
		taxes=taxes,
		total_taxes_and_charges=sum(t.tax_amount for t in taxes),
		customer_address=None,
		contact_email=None,
		payment_terms_template=None,
		quickbooks_id=None,
		is_return=0,
		amended_from=None,
		docstatus=1,
	)
	values.update(overrides)
	return _doc(**values)


def make_pi(rate=20, items=None, extra_taxes=None, **overrides):
	items = items if items is not None else [item_row()]
	net = sum(i.amount for i in items)
	taxes = [tax_row(rate, round(net * rate / 100, 2))] if rate else []
	taxes += extra_taxes or []
	values = dict(
		name="PINV-0001",
		supplier="Supp A",
		posting_date="2026-01-15",
		due_date="2026-02-14",
		items=items,
		taxes=taxes,
		total_taxes_and_charges=sum(t.tax_amount for t in taxes),
		quickbooks_id=None,
		is_return=0,
		amended_from=None,
		grand_total=net + sum(t.tax_amount for t in taxes),
		docstatus=1,
	)
	values.update(overrides)
	return _doc(**values)


def make_return(doc):
	"""Turn a sample invoice into a return (negative qty, amount and tax)."""
	for row in doc.items:
		row.qty = -row.qty
		row.amount = -row.amount
	for t in doc.taxes:
		t.tax_amount = -t.tax_amount
		t.tax_amount_after_discount_amount = -t.tax_amount_after_discount_amount
	doc.total_taxes_and_charges = -doc.total_taxes_and_charges
	doc.is_return = 1
	return doc


class Capture:
	"""Patches every outbound path and records the payloads that were sent."""

	def __init__(self, settings=None):
		self.settings = settings or make_settings()
		self.api_instance = mock.MagicMock()
		self.api_instance.settings = self.settings
		self.api_instance.get_api_endpoint.return_value = "https://qb.test/v3"
		self.api_instance.make_request.side_effect = self._make_request
		self.docs = {}
		# QuickBooks entities to return, by key; a list is consumed in order.
		self.responses = {}
		self._stack = ExitStack()

	def _next(self, key, default):
		value = self.responses.get(key)
		if isinstance(value, list):
			return value.pop(0) if value else default
		return value if value is not None else default

	def _make_request(self, endpoint, method="GET", data=None, params=None, **kwargs):
		update = bool((data or {}).get("Id"))
		if endpoint == "invoice":
			if update:  # amend, or the AST follow-up after a create
				return {"Invoice": self._next("invoice_update", None) or self._next("invoice", {"Id": "900"})}
			return {"Invoice": self._next("invoice", {"Id": "100"})}
		if endpoint == "salesreceipt":
			return {"SalesReceipt": self._next("salesreceipt", {"Id": "150", "SyncToken": "0"})}
		if endpoint == "bill":
			return {"Bill": {"Id": "900" if update else "101"}}
		if endpoint == "creditmemo":
			return {"CreditMemo": self._next("creditmemo", {"Id": "200"})}
		if endpoint == "vendorcredit":
			return {"VendorCredit": {"Id": "300"}}
		if endpoint == "purchase":
			return {"Purchase": self._next("purchase", {"Id": "400", "SyncToken": "0"})}
		if endpoint.startswith("purchase/"):
			return {"Purchase": self._next("purchase_get", {})}
		if endpoint.startswith("invoice/"):
			return {"Invoice": self._next("invoice_get", {"SyncToken": "4"})}
		if endpoint.startswith("bill/"):
			return {"Bill": {"SyncToken": "2"}}
		if endpoint.startswith("customer/"):
			return {"Customer": {"SyncToken": "3"}}
		if endpoint.startswith("item/"):
			return {"Item": {"Id": endpoint.split("/")[1], "ExpenseAccountRef": {"value": "80"}}}
		return {}

	def _get_doc(self, doctype, name=None, *args, **kwargs):
		return self.docs[(doctype, name)]

	def __enter__(self):
		p = self._stack.enter_context
		p(mock.patch("quickbooks_connector.core.settings.get_settings", return_value=self.settings))
		p(mock.patch("quickbooks_connector.core.client.QuickBooksAPI", return_value=self.api_instance))
		p(mock.patch("quickbooks_connector.core.oauth.get_valid_access_token", return_value="token"))
		self.log_action = p(mock.patch("quickbooks_connector.core.sync_log.log_action"))
		# the Entity Map has its own tests (test_entity_map)
		p(mock.patch("quickbooks_connector.core.entity_map.record"))
		p(mock.patch("quickbooks_connector.core.entity_map.set_status"))
		# Sync Issues have their own tests (test_sync_issues)
		p(mock.patch("quickbooks_connector.core.issues.record_failure"))
		p(mock.patch("quickbooks_connector.core.issues.resolve"))
		# applying a pushed credit to its original has its own tests (test_sandbox_complete)
		self.apply_pushed_credit = p(mock.patch("quickbooks_connector.payments.credits.apply_pushed_credit", return_value=None))
		p(mock.patch("quickbooks_connector.sales.invoice_push._mark_sales_invoice_sync_error"))
		p(mock.patch("quickbooks_connector.purchases.bill_push._mark_purchase_invoice_sync_error"))
		p(mock.patch("quickbooks_connector.purchases.bill_push._mark_purchase_invoice_sync_success"))
		# nothing may reach QuickBooks except through QuickBooksAPI.make_request
		p(mock.patch("quickbooks_connector.core.client.requests", side_effect=AssertionError("direct requests call")))
		p(mock.patch("quickbooks_connector.core.oauth.requests", side_effect=AssertionError("direct requests call")))
		p(mock.patch.object(frappe, "get_doc", side_effect=self._get_doc))
		p(mock.patch.object(frappe, "db", mock.MagicMock()))
		frappe.db.get_value.side_effect = fake_get_value
		return self

	def __exit__(self, *exc):
		return self._stack.__exit__(*exc)

	# -- helpers to read what was sent -------------------------------------

	def posted_all(self, endpoint):
		"""Payloads passed to QuickBooksAPI.make_request(endpoint, method='POST')."""
		return [
			kwargs["data"]
			for args, kwargs in self.api_instance.make_request.call_args_list
			if args and args[0] == endpoint and kwargs.get("method") == "POST"
		]

	def posted(self, endpoint):
		"""First payload POSTed to endpoint through QuickBooksAPI.make_request."""
		sent = self.posted_all(endpoint)
		if not sent:
			raise AssertionError(f"nothing POSTed to {endpoint}")
		return sent[0]


	def set_values(self, doctype, name):
		"""{field: value} written with frappe.db.set_value(doctype, name, ...)."""
		return {
			args[2]: args[3]
			for args, kwargs in frappe.db.set_value.call_args_list
			if args[:2] == (doctype, name)
		}


def run_builder(builder, doc, settings=None):
	"""Run one of the six payload builders on doc and return the payload sent."""
	from quickbooks_connector.purchases import bill_push as bill_push
	from quickbooks_connector.purchases import manual as purchase_manual
	from quickbooks_connector.sales import invoice_push as invoice_push
	from quickbooks_connector.sales import manual as sales_manual

	with Capture(settings) as cap:
		if builder == "invoice":
			invoice_push.create_qb_invoice_from_sales_invoice(doc)
			return cap.posted("invoice")
		if builder == "bill":
			bill_push.create_qb_bill_from_purchase_invoice(doc)
			return cap.posted("bill")

		doctype = "Sales Invoice" if builder in ("credit_memo", "amend_invoice") else "Purchase Invoice"
		cap.docs[(doctype, doc.name)] = doc
		fn, endpoint = {
			"credit_memo": (sales_manual.manual_create_credit_memo, "creditmemo"),
			"amend_invoice": (sales_manual.manual_amend_invoice, "invoice"),
			"vendor_credit": (purchase_manual.manual_create_vendor_credit, "vendorcredit"),
			"amend_bill": (purchase_manual.manual_amend_bill, "bill"),
		}[builder]
		result = fn(doc.name)
		if not result.get("success"):
			raise AssertionError(f"{builder} failed: {result.get('error')}")
		return cap.posted(endpoint)


def reset_controllers():
	"""Forget what this process cached while frappe.db was mocked.

	DocType controller classes:

	With frappe.db mocked, frappe.get_controller() reads "is_tree" as a
	truthy MagicMock and caches NestedSet as the class of whatever doctype
	it was asked for (e.g. QuickBooks Sync Issue), which breaks every later
	insert of that doctype in the same process. Every module that mocks
	frappe.db uses this as its tearDownModule.

	Also drops the Sync Issue "write again after rollback" list: when it was
	started under a mocked frappe.db, its after_commit / after_rollback
	callbacks went to the mock and never run, so it would never reset.

	And is_virtual_doctype (a site_cache): a MagicMock answer makes
	frappe.get_all() treat the doctype as virtual and return []."""
	from frappe.model.utils import is_virtual_doctype

	frappe.controllers.pop(frappe.local.site, None)
	is_virtual_doctype.clear_cache()
	from quickbooks_connector.core import issues as qb_issues

	setattr(frappe.local, qb_issues._PENDING, None)


SETTINGS_DOCTYPE = "Quickbooks Setting"
# Fields a test must never leave changed on the site. is_connected and the
# Datetime / token fields are left out: the site's own jobs change them.
SETTINGS_FIELDTYPES = ("Check", "Link", "Select", "Int")
SETTINGS_RUNTIME_FIELDS = ("is_connected",)


def settings_snapshot():
	"""
	The configuration values of every Quickbooks Setting row on the site.

	Returns:
		dict: {setting name: {fieldname: value}}.
	"""
	meta = frappe.get_meta(SETTINGS_DOCTYPE)
	fields = sorted({f.fieldname for f in meta.fields
		if f.fieldtype in SETTINGS_FIELDTYPES and f.fieldname not in SETTINGS_RUNTIME_FIELDS})
	rows = frappe.get_all(SETTINGS_DOCTYPE, fields=["name", *fields], order_by="name")
	return {row.pop("name"): dict(row) for row in rows}


@contextmanager
def preserve_settings():
	"""
	Save the Quickbooks Setting values before a block and put back every value
	the block changed, even when it fails. A test that has to write a setting
	on the real site does it inside this block.

	Returns:
		Iterator[dict]: The snapshot taken before the block.
	"""
	before = settings_snapshot()
	try:
		yield before
	finally:
		after = settings_snapshot()
		for name, values in before.items():
			changed = {k: v for k, v in values.items() if after.get(name, {}).get(k) != v}
			if changed:
				frappe.db.set_value(SETTINGS_DOCTYPE, name, changed, update_modified=False)
				frappe.db.commit()
				frappe.clear_document_cache(SETTINGS_DOCTYPE, name)
