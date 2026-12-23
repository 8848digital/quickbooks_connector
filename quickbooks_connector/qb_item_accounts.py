# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""Old import path, kept so existing references keep working.

The code moved to quickbooks_connector.masters.item_accounts. This module is the same object under its old
name, so imports, hooks and test patches through either path see one module.
"""

import sys

from quickbooks_connector.masters import item_accounts as _moved

sys.modules[__name__] = _moved
