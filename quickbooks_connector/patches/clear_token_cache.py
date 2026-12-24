"""Earlier versions kept the QuickBooks access and refresh tokens in Redis.
Tokens now live only in the Quickbooks Setting Password fields: remove them
from Redis."""


def execute():
	from quickbooks_connector.core.oauth import clear_legacy_token_cache

	clear_legacy_token_cache()
