#!/usr/bin/env python3
"""Unit tests for scripts/check-no-unbounded-storage.py."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parent / "check-no-unbounded-storage.py"
SPEC = importlib.util.spec_from_file_location("check_no_unbounded_storage", MODULE_PATH)
assert SPEC and SPEC.loader
guard = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = guard
SPEC.loader.exec_module(guard)


class CheckNoUnboundedStorageTests(unittest.TestCase):
    def test_passes_on_real_contract_source(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        src_dir = repo_root / "contracts" / "pact" / "src"
        violations = guard.scan_directory(src_dir)
        self.assertEqual(violations, [])

    def test_allows_config_instance_set_and_ignores_comments_and_cfg_test(self) -> None:
        sample = """
        // env.storage().instance().set(&DataKey::Pact(id), &pact);
        /* some_val.unwrap(); panic!("in block comment"); */
        pub fn write_config(env: &Env, config: &Config) {
            env.storage().instance().set(&DataKey::Config, config);
            let msg = "do not .unwrap() in string";
        }

        #[cfg(test)]
        mod tests {
            fn helper() {
                env.storage().instance().set(&DataKey::Pact(id), &pact);
                let x = Some(1).unwrap();
                let y = Some(2).expect("ok");
                panic!("test failure");
            }
        }
        """
        violations = guard.scan_rust_source(Path("sample.rs"), sample)
        self.assertEqual(violations, [])

    def test_flags_non_config_instance_set_and_panics(self) -> None:
        bad = """
        pub fn bad_fn(env: &Env, id: BytesN<32>, pact: &Pact) {
            env.storage().instance().set(&DataKey::Pact(id), pact);
            let a = Some(1).unwrap();
            let b = Some(2).expect("boom");
            panic!("bad");
        }
        """
        violations = guard.scan_rust_source(Path("bad.rs"), bad)
        rules = [v.rule for v in violations]
        self.assertEqual(len(violations), 4)
        self.assertEqual(rules.count("no-unbounded-instance-storage"), 1)
        self.assertEqual(rules.count("panic-with-error-only"), 3)

    def test_negative_missing_or_empty_directory_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            self.assertEqual(guard.main(["--src-dir", str(tmp_dir)]), 1)
            self.assertEqual(guard.main(["--src-dir", str(tmp_dir / "missing")]), 1)


if __name__ == "__main__":
    unittest.main()
