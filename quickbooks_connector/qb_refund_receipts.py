# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Old import path, kept so existing references keep working.

The code moved to quickbooks_connector.sales.refund_receipts. This module is the same object under its old
name, so imports, hooks and test patches through either path see one module.
"""

import sys

from quickbooks_connector.sales import refund_receipts as _moved

sys.modules[__name__] = _moved
