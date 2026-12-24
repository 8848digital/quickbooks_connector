# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""The one old dotted path that must stay: the OAuth redirect URI registered
with Intuit is /api/method/quickbooks_connector.api.oauth_callback.

The code is in core/oauth.py. Everything else that was here moved to the
sub-packages in #99, and the old paths were removed in #102."""

from quickbooks_connector.core.oauth import oauth_callback  # noqa: F401
