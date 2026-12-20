#!/usr/bin/env python3
"""Static guard for Soroban instance storage and panic_with_error! rules in contracts/pact/src/."""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path


DEFAULT_SRC_DIR = Path(__file__).resolve().parent.parent / "contracts" / "pact" / "src"
ALLOWLISTED_INSTANCE_KEYS = re.compile(r"^&?\s*(?:crate::(?:storage::)?)?DataKey::Config$")
INSTANCE_SET_RE = re.compile(r"\.instance\s*\(\s*\)\s*\.set\s*\(")
PANIC_RE = re.compile(r"\bpanic\s*!\s*\(")
UNWRAP_RE = re.compile(r"\.\s*unwrap\s*\(")
EXPECT_RE = re.compile(r"\.\s*expect\s*\(")


@dataclass(frozen=True)
class Violation:
    file: Path
    line: int
    rule: str
    detail: str


def _mask_comments_and_strings(source: str) -> str:
    """Replace comments and string literals with spaces while preserving newlines."""
    out: list[str] = []
    i = 0
    n = len(source)
    while i < n:
        ch = source[i]
        # Line comment
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            i += 2
            while i < n and source[i] != "\n":
                out.append(" ")
                i += 1
            continue
        # Block comment
        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            out.append("  ")
            i += 2
            while i + 1 < n and not (source[i] == "*" and source[i + 1] == "/"):
                out.append("\n" if source[i] == "\n" else " ")
                i += 1
            if i + 1 < n:
                out.append("  ")
                i += 2
            continue
        # Raw string literal r#"..."# or r"..."
        if ch == "r" and i + 1 < n and (source[i + 1] == '"' or source[i + 1] == "#"):
            j = i + 1
            hashes = 0
            while j < n and source[j] == "#":
                hashes += 1
                j += 1
            if j < n and source[j] == '"':
                out.extend(" " * (j - i + 1))
                i = j + 1
                end_seq = '"' + ("#" * hashes)
                while i < n and not source.startswith(end_seq, i):
                    out.append("\n" if source[i] == "\n" else " ")
                    i += 1
                if i < n:
                    out.extend(" " * len(end_seq))
                    i += len(end_seq)
                continue
        # Regular string literal "..."
        if ch == '"':
            out.append(" ")
            i += 1
            while i < n:
                if source[i] == "\\" and i + 1 < n:
                    out.append("\n" if source[i + 1] == "\n" else "  ")
                    i += 2
                    continue
                if source[i] == '"':
                    out.append(" ")
                    i += 1
                    break
                out.append("\n" if source[i] == "\n" else " ")
                i += 1
            continue

        out.append(ch)
        i += 1
    return "".join(out)


def _strip_cfg_test_blocks(masked: str) -> str:
    """Replace #[cfg(test)] items/blocks with spaces while preserving line numbers."""
    chars = list(masked)
    for match in re.finditer(r"#\[\s*cfg\s*\(\s*test\s*\)\s*\]", masked):
        idx = match.end()
        n = len(chars)
        # Skip until either ';' (e.g. `mod test;`) or '{' (e.g. `mod tests { ... }`).
        while idx < n and chars[idx] not in "{;":
            idx += 1
        if idx >= n:
            continue
        if chars[idx] == ";":
            for k in range(match.start(), idx + 1):
                if chars[k] != "\n":
                    chars[k] = " "
            continue
        depth = 0
        while idx < n:
            if chars[idx] == "{":
                depth += 1
            elif chars[idx] == "}":
                depth -= 1
                if depth == 0:
                    for k in range(match.start(), idx + 1):
                        if chars[k] != "\n":
                            chars[k] = " "
                    break
            idx += 1
    return "".join(chars)


def _extract_first_call_arg(text: str, open_paren_idx: int) -> str:
    """Extract the first argument of a function call starting after '('."""
    depth = 1
    arg_chars: list[str] = []
    i = open_paren_idx + 1
    while i < len(text) and depth > 0:
        ch = text[i]
        if ch in "([{<":
            depth += 1
        elif ch in ")]}>":
            depth -= 1
            if depth == 0:
                break
        elif ch == "," and depth == 1:
            break
        arg_chars.append(ch)
        i += 1
    return " ".join("".join(arg_chars).split())


def scan_rust_source(path: Path, source: str) -> list[Violation]:
    """Scan a single non-test Rust source string for storage and panic violations."""
    masked = _mask_comments_and_strings(source)
    non_test = _strip_cfg_test_blocks(masked)
    violations: list[Violation] = []

    for match in INSTANCE_SET_RE.finditer(non_test):
        line_no = non_test.count("\n", 0, match.start()) + 1
        first_arg = _extract_first_call_arg(non_test, match.end() - 1)
        if not ALLOWLISTED_INSTANCE_KEYS.match(first_arg):
            violations.append(
                Violation(
                    file=path,
                    line=line_no,
                    rule="no-unbounded-instance-storage",
                    detail=f"instance().set() key `{first_arg}` is not allowlisted (only DataKey::Config)",
                )
            )

    for regex, rule, label in (
        (PANIC_RE, "panic-with-error-only", "panic!(...)"),
        (UNWRAP_RE, "panic-with-error-only", ".unwrap()"),
        (EXPECT_RE, "panic-with-error-only", ".expect(...)"),
    ):
        for match in regex.finditer(non_test):
            line_no = non_test.count("\n", 0, match.start()) + 1
            violations.append(
                Violation(
                    file=path,
                    line=line_no,
                    rule=rule,
                    detail=f"forbidden `{label}` in non-test contract source; use panic_with_error! or Result",
                )
            )

    return violations


def scan_directory(src_dir: Path) -> list[Violation]:
    if not src_dir.is_dir():
        raise FileNotFoundError(f"Source directory not found: {src_dir}")

    rs_files = sorted(
        p for p in src_dir.rglob("*.rs") if "test" not in p.relative_to(src_dir).parts
    )
    if not rs_files:
        raise ValueError(f"No non-test .rs files found in {src_dir}")

    violations: list[Violation] = []
    for path in rs_files:
        violations.extend(scan_rust_source(path, path.read_text(encoding="utf-8")))
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check contracts/pact/src/ for unbounded instance storage and panic!/unwrap/expect."
    )
    parser.add_argument(
        "--src-dir",
        type=Path,
        default=DEFAULT_SRC_DIR,
        help="Contract src directory to scan (default: contracts/pact/src)",
    )
    args = parser.parse_args(argv)

    try:
        violations = scan_directory(args.src_dir)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if violations:
        for v in violations:
            print(f"{v.file}:{v.line}: [{v.rule}] {v.detail}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
