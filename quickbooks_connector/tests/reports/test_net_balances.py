"""Net balance check (reconcile_net): totals per party and the item detail of a mismatch."""

import io
import unittest
from contextlib import redirect_stdout
from unittest import mock

from quickbooks_connector.reports import net_balances as reconcile_net

M = "quickbooks_connector.reports.net_balances"


class FakeAPI:
	"""Answers QuickBooks queries from a dict of entity -> rows."""

	def __init__(self, rows):
		"""
		Parameters:
			rows (dict, required): QuickBooks entity -> list of records.
		"""
		self.rows = rows

	def make_request(self, endpoint, params=None, **kwargs):
		"""
		Return the rows of the entity named in the query.

		Parameters:
			endpoint (str, required): Always "query" here.
			params (dict, optional): Holds the query.

		Returns:
			dict: A QueryResponse.
		"""
		entity = params["query"].split(" FROM ")[1].split(" ")[0]
		return {"QueryResponse": {entity: self.rows.get(entity, [])}}


def run_compare(api, erp_balances, erp_items):
	"""
	Run compare_net with ERPNext data stubbed; return (summary, printed text).

	Parameters:
		api (FakeAPI, required): QuickBooks data.
		erp_balances (dict, required): party doctype -> {(party, currency): balance}.
		erp_items (tuple, required): (items, labels) for the item detail.

	Returns:
		tuple: (summary dict, printed output).
	"""
	out = io.StringIO()
	with mock.patch(f"{M}.__erp_balances", side_effect=lambda company, doctype: erp_balances.get(doctype, {})), \
		mock.patch(f"{M}.__erp_items", return_value=erp_items), \
		mock.patch(f"{M}.__party_names", side_effect=lambda doctype, ids: {"58": "Cust A"} if doctype == "Customer" else {}), \
		redirect_stdout(out):
		summary = reconcile_net.compare_net(api, "US Test Co", "USD")
	return summary, out.getvalue()


class TestNetBalance(unittest.TestCase):
	def test_matching_net_balance_counts_as_match(self):
		# invoice 120 open, payment 95 unapplied: QuickBooks Balance 25 = ERPNext ledger 25
		api = FakeAPI({"Customer": [{"Id": "58", "DisplayName": "Cust A", "Balance": 25, "CurrencyRef": {"value": "USD"}}]})
		summary, text = run_compare(api, {"Customer": {("Cust A", "USD"): 25.0}}, ({}, {}))
		self.assertEqual((summary["Net Customers"]["match"], summary["Net Customers"]["mismatch"]), (1, 0))
		self.assertNotIn("journals, deductions", text)  # no item detail printed

	def test_mismatch_lists_only_the_items_that_differ(self):
		api = FakeAPI({
			"Customer": [{"Id": "58", "DisplayName": "Cust A", "Balance": 20, "CurrencyRef": {"value": "USD"}}],
			"Invoice": [{"Id": "11", "DocNumber": "1001", "Balance": 120}],
			"Payment": [{"Id": "902", "UnappliedAmt": 100}],
		})
		items = ({("Invoice", "11"): 120.0, ("Payment", "902"): -95.0}, {("Invoice", "11"): "SINV-1", ("Payment", "902"): "PE-1"})
		summary, text = run_compare(api, {"Customer": {("Cust A", "USD"): 25.0}}, items)
		self.assertEqual(summary["Net Customers"]["mismatch"], 1)
		self.assertIn("PE-1 / Payment 902: ERPNext -95.00, QuickBooks -100.00", text)
		self.assertNotIn("SINV-1", text)

	def test_party_only_in_one_system_is_a_mismatch(self):
		# ERPNext has a balance for a supplier QuickBooks shows at 0 (not returned: zero balances are skipped)
		api = FakeAPI({"Vendor": []})
		summary, text = run_compare(api, {"Supplier": {("Supp A", "EUR"): 40.0}}, ({("ERPNext", "PINV-9"): 40.0}, {("ERPNext", "PINV-9"): "PINV-9"}))
		self.assertEqual(summary["Net Vendors"]["mismatch"], 1)
		self.assertIn("PINV-9 / not in QuickBooks: ERPNext 40.00, QuickBooks 0.00", text)
