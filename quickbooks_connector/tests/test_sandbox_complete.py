"""Sandbox-complete phases: token lock, requestid, paid-document edits and
voids, purchase expenses, multi-currency, hardening. QuickBooks is mocked."""

import unittest
from types import SimpleNamespace
from unittest import mock

import frappe
import requests
from frappe.utils import add_to_date, now_datetime

from quickbooks_connector import api


def _ok(body):
	r = requests.Response()
	r.status_code = 200
	r._content = frappe.as_json(body).encode()
	return r


def _client():
	from quickbooks_connector.tests.utils import make_settings

	c = api.QuickBooksAPI.__new__(api.QuickBooksAPI)
	c.settings = make_settings(environment="Sandbox", api_endpoint_sandbox=None)
	c.max_retries, c.timeout = 3, 1
	return c


class TestRequestId(unittest.TestCase):
	def test_write_has_requestid_reused_on_retry(self):
		with mock.patch.object(api, "get_valid_access_token", return_value="t"), \
			mock.patch.object(api.requests, "request", side_effect=[requests.exceptions.ReadTimeout("slow"), _ok({"Invoice": {"Id": "1"}})]) as req, \
			mock.patch("time.sleep"):
			_client().make_request("invoice", method="POST", data={}, params={"minorversion": 75})
		ids = [c.kwargs["params"]["requestid"] for c in req.call_args_list]
		self.assertEqual(len(ids), 2)
		self.assertEqual(ids[0], ids[1])
		self.assertEqual(len(ids[0]), 32)

	def test_reads_have_no_requestid(self):
		with mock.patch.object(api, "get_valid_access_token", return_value="t"), \
			mock.patch.object(api.requests, "request", return_value=_ok({"Invoice": {}})) as req:
			_client().make_request("invoice/1", params={"minorversion": 75})
		self.assertNotIn("requestid", req.call_args.kwargs["params"])

	def test_each_write_gets_its_own_id(self):
		with mock.patch.object(api, "get_valid_access_token", return_value="t"), \
			mock.patch.object(api.requests, "request", return_value=_ok({"Invoice": {}})) as req:
			c = _client()
			c.make_request("invoice", method="POST", data={})
			c.make_request("invoice", method="POST", data={})
		a, b = [x.kwargs["params"]["requestid"] for x in req.call_args_list]
		self.assertNotEqual(a, b)

	def test_direct_post_helper(self):
		with mock.patch.object(api.requests, "post") as post:
			api.qbo_post("https://x/invoice?minorversion=75", json={})
		self.assertIn("requestid", post.call_args.kwargs["params"])


class TestTokenRefreshLock(unittest.TestCase):
	def _settings(self):
		return SimpleNamespace(name="QS", client_id="c", token_endpoint="https://oauth/x", access_token="***",
			get_password=lambda f: "secret")

	def test_skips_when_another_process_already_refreshed(self):
		fresh = frappe._dict(expiry=add_to_date(now_datetime(), minutes=50), access_token="new", refresh_token="r")
		with mock.patch.object(api, "get_settings", return_value=self._settings()), \
			mock.patch.object(api, "_latest_tokens", return_value=fresh), \
			mock.patch.object(api, "_cache_token") as cache, mock.patch.object(api.requests, "post") as post:
			result = api.refresh_tokens(force=False)
		post.assert_not_called()
		self.assertFalse(result["refreshed"])
		cache.assert_called_once()

	def test_refreshes_when_expired_and_stores_directly(self):
		old = frappe._dict(expiry=add_to_date(now_datetime(), minutes=-1), access_token="old", refresh_token="r1")
		with mock.patch.object(api, "get_settings", return_value=self._settings()), \
			mock.patch.object(api, "_latest_tokens", return_value=old), \
			mock.patch.object(api.requests, "post", return_value=_ok({"access_token": "a2", "refresh_token": "r2", "expires_in": 3600})) as post, \
			mock.patch.object(api, "_store_tokens") as store, mock.patch.object(api, "log_action"):
			result = api.refresh_tokens(force=False)
		self.assertTrue(result["refreshed"])
		self.assertEqual(post.call_args.kwargs["data"]["refresh_token"], "r1")
		store.assert_called_once()

	def test_lock_not_acquired(self):
		lock = mock.MagicMock()
		lock.acquire.return_value = False
		with mock.patch.object(frappe, "cache") as cache:
			cache.return_value.lock.return_value = lock
			result = api.refresh_tokens()
		self.assertFalse(result["success"])

	def test_cached_token_used_first(self):
		with mock.patch.object(api, "_cached_token", return_value="cached"), mock.patch.object(api, "get_settings") as gs:
			self.assertEqual(api.get_valid_access_token(), "cached")
		gs.assert_not_called()
