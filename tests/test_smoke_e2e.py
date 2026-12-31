"""Unit wrapper around tools/smoke_e2e.py full-stack loopback smoke suite."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import smoke_e2e


class SmokeE2ETests(unittest.TestCase):
    def test_full_stack_smoke_e2e(self) -> None:
        res = smoke_e2e.run_smoke()
        failed = [item for item in res["details"] if not item["ok"]]
        self.assertTrue(res["ok"], f"Smoke E2E failed: {failed}")
        self.assertGreaterEqual(res["checks"], 15)
        self.assertEqual(res["passed"], res["checks"])


if __name__ == "__main__":
    unittest.main()
