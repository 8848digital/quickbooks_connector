"""Phase 0 bug-fix tests (docs/TWO_WAY_SYNC_PLAN.md §1.5). QuickBooks is mocked."""

import pathlib
import re
import unittest

from quickbooks_connector.qb_constants import MINOR_VERSION

PACKAGE = pathlib.Path(__file__).resolve().parents[1]


class TestMinorVersion(unittest.TestCase):
	def test_constant_is_75(self):
		self.assertEqual(MINOR_VERSION, 75)

	def test_no_hard_coded_minorversion(self):
		pattern = re.compile(r"""minorversion["']?\s*[:=]\s*["']?\d""")
		offenders = []
		for path in PACKAGE.glob("*.py"):
			for no, line in enumerate(path.read_text().splitlines(), 1):
				if pattern.search(line):
					offenders.append(f"{path.name}:{no}: {line.strip()}")
		self.assertEqual(offenders, [], "use qb_constants.MINOR_VERSION")
