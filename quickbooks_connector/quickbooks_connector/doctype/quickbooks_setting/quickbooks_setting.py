# Copyright (c) 2026, sms and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class QuickbooksSetting(Document):
	"""QuickBooks connection and sync settings."""

	def validate(self):
		"""Sync Classes / Sync Locations need QuickBooks tracking on (qb_classes)."""
		from quickbooks_connector.masters import classes as qb_classes

		qb_classes.validate_settings(self)

	def on_update(self):
		"""Sync Locations on: make the accounting dimension (qb_classes)."""
		from quickbooks_connector.masters import classes as qb_classes

		qb_classes.on_settings_update(self)
