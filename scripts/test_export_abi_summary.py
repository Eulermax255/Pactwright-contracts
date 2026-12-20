#!/usr/bin/env python3
"""Unit tests for scripts/export-abi-summary.py."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parent / "export-abi-summary.py"
SPEC = importlib.util.spec_from_file_location("export_abi_summary", MODULE_PATH)
assert SPEC and SPEC.loader
export_abi = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = export_abi
SPEC.loader.exec_module(export_abi)


class ExportAbiSummaryTests(unittest.TestCase):
    def test_parses_real_pact_lib_rs(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        lib_rs = repo_root / "contracts" / "pact" / "src" / "lib.rs"
        summary = export_abi.generate_abi_summary(lib_rs)

        expected_entrypoints = [
            "`__constructor`",
            "`set_verifier`",
            "`open`",
            "`record_verdict`",
            "`settle`",
            "`close_meter`",
            "`release`",
            "`get_pact`",
            "`get_config`",
            "`extend_pact_ttl`",
        ]
        for ep in expected_entrypoints:
            self.assertIn(ep, summary)

        self.assertIn("`Result<BytesN<32>, Error>`", summary)
        self.assertIn("`Result<Pact, Error>`", summary)
        self.assertIn("`get_config` | — | `Result<Config, Error>`", summary)

    def test_multiline_signatures_and_generic_results(self) -> None:
        sample = """
        use soroban_sdk::{contract, contractimpl, BytesN, Env};

        #[contract]
        pub struct Sample;

        #[contractimpl]
        impl Sample {
            pub fn multi(
                env: Env,
                id: BytesN<32>,
                // inline comment with comma, ignored
                pair: (u32, BytesN<64>),
            ) -> Result<
                BytesN<32>,
                Error,
            > {
                Ok(id)
            }
        }
        """
        entrypoints = export_abi.parse_contractimpl_entrypoints(sample)
        self.assertEqual(len(entrypoints), 1)
        ep = entrypoints[0]
        self.assertEqual(ep.name, "multi")
        self.assertEqual(ep.args, ("id: BytesN<32>", "pair: (u32, BytesN<64>)"))
        self.assertEqual(ep.return_type, "Result< BytesN<32>, Error, >")

    def test_check_mode_passes_and_fails_closed_on_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            lib_file = tmp_dir / "lib.rs"
            lib_file.write_text(
                "#[contractimpl]\nimpl Foo {\n    pub fn ping(env: Env) -> Result<(), Error> { Ok(()) }\n}\n",
                encoding="utf-8",
            )
            out_file = tmp_dir / "abi.md"
            rc = export_abi.main(["--lib", str(lib_file), "--output", str(out_file)])
            self.assertEqual(rc, 0)

            rc_ok = export_abi.main(["--lib", str(lib_file), "--check", str(out_file)])
            self.assertEqual(rc_ok, 0)

            out_file.write_text("stale content\n", encoding="utf-8")
            rc_drift = export_abi.main(["--lib", str(lib_file), "--check", str(out_file)])
            self.assertEqual(rc_drift, 1)

            rc_missing = export_abi.main(["--lib", str(lib_file), "--check", str(tmp_dir / "missing.md")])
            self.assertEqual(rc_missing, 1)

    def test_negative_invalid_inputs_fail_closed(self) -> None:
        with self.assertRaises(ValueError):
            export_abi.parse_contractimpl_entrypoints("pub fn no_contractimpl() {}")

        with self.assertRaises(ValueError):
            export_abi.parse_contractimpl_entrypoints("#[contractimpl]\nimpl Empty {}")

        with self.assertRaises(ValueError):
            export_abi.parse_contractimpl_entrypoints("#[contractimpl]\nimpl Unbalanced { pub fn a() {")

        with tempfile.TemporaryDirectory() as tmp:
            rc = export_abi.main(["--lib", str(Path(tmp) / "nonexistent.rs")])
            self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
