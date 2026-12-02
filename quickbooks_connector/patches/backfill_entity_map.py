"""Fill the QuickBooks Entity Map from the quickbooks_id fields already set."""


def execute():
	from quickbooks_connector.qb_entity_map import run_backfill

	run_backfill()
