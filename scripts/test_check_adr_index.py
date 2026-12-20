#!/usr/bin/env python3
"""Unit tests for scripts/check-adr-index.py."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parent / "check-adr-index.py"
SPEC = importlib.util.spec_from_file_location("check_adr_index", MODULE_PATH)
assert SPEC and SPEC.loader
adr_check = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = adr_check
SPEC.loader.exec_module(adr_check)


class CheckAdrIndexTests(unittest.TestCase):
    def _write_adr(self, adr_dir: Path, name: str, body: str) -> Path:
        p = adr_dir / name
        p.write_text(body, encoding="utf-8")
        return p

    def test_valid_adrs_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            adr_dir = root / "docs" / "adr"
            adr_dir.mkdir(parents=True)
            (root / "docs" / "ARCHITECTURE.md").write_text("# Arch\n", encoding="utf-8")

            self._write_adr(
                adr_dir,
                "ADR-001.md",
                "# ADR-001: First\n\n- **Status:** Superseded (2026-10-28)\n\nSuperseded by ADR-002.\n[Arch](../ARCHITECTURE.md#sec)\n",
            )
            self._write_adr(
                adr_dir,
                "ADR-002.md",
                "# ADR-002: Second\n\n- **Status:** Accepted (2026-10-29)\n\n[External](https://example.com)\n",
            )
            self._write_adr(
                adr_dir,
                "ADR-003.md",
                "# ADR-003: Third\n\n- **Status:** Proposed\n",
            )
            self._write_adr(
                adr_dir,
                "ADR-004.md",
                "# ADR-004: Fourth\n\n- **Status:** Deprecated\n",
            )

            self.assertEqual(adr_check.validate_adr_directory(adr_dir), [])
            self.assertEqual(adr_check.main(["--adr-dir", str(adr_dir)]), 0)

    def test_duplicate_number_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            adr_dir = Path(tmp)
            self._write_adr(adr_dir, "ADR-001.md", "# ADR-001: A\n- **Status:** Accepted\n")
            self._write_adr(adr_dir, "ADR-1.md", "# ADR-001: B\n- **Status:** Accepted\n")
            issues = adr_check.validate_adr_directory(adr_dir)
            self.assertTrue(any("Duplicate ADR number 001" in i.message for i in issues))
            self.assertEqual(adr_check.main(["--adr-dir", str(adr_dir)]), 1)

    def test_invalid_or_missing_status_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            adr_dir = Path(tmp)
            self._write_adr(adr_dir, "ADR-001.md", "# ADR-001: No status\n")
            self._write_adr(adr_dir, "ADR-002.md", "# ADR-002: Bad status\n- **Status:** Draft\n")
            issues = adr_check.validate_adr_directory(adr_dir)
            self.assertEqual(len(issues), 2)
            self.assertTrue(any("Missing Status header" in i.message for i in issues))
            self.assertTrue(any("Invalid Status 'Draft'" in i.message for i in issues))

    def test_superseded_without_superseding_adr_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            adr_dir = Path(tmp)
            self._write_adr(
                adr_dir,
                "ADR-002.md",
                "# ADR-002: Old\n- **Status:** Superseded\n\nNo replacement ADR mentioned.\n",
            )
            issues = adr_check.validate_adr_directory(adr_dir)
            self.assertEqual(len(issues), 1)
            self.assertIn("superseding ADR number", issues[0].message)

    def test_broken_relative_link_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            adr_dir = Path(tmp)
            self._write_adr(
                adr_dir,
                "ADR-005.md",
                "# ADR-005: Broken link\n- **Status:** Accepted\n\nSee [Missing](../DOES_NOT_EXIST.md).\n",
            )
            issues = adr_check.validate_adr_directory(adr_dir)
            self.assertEqual(len(issues), 1)
            self.assertIn("Broken relative link", issues[0].message)

    def test_missing_or_empty_directory_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            self.assertEqual(adr_check.main(["--adr-dir", str(tmp_dir)]), 1)
            self.assertEqual(adr_check.main(["--adr-dir", str(tmp_dir / "missing")]), 1)


if __name__ == "__main__":
    unittest.main()
