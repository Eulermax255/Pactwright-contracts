#!/usr/bin/env python3
"""Extract #[contractimpl] entrypoint signatures from contracts/pact/src/lib.rs into a Markdown table."""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path


DEFAULT_LIB_PATH = Path(__file__).resolve().parent.parent / "contracts" / "pact" / "src" / "lib.rs"


@dataclass(frozen=True)
class Entrypoint:
    name: str
    args: tuple[str, ...]
    return_type: str


def _strip_comments(source: str) -> str:
    """Remove // line comments and /* ... */ block comments while preserving newlines."""
    out: list[str] = []
    i = 0
    n = len(source)
    in_string = False
    while i < n:
        ch = source[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(source[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue

        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and source[i + 1] == "/":
            i += 2
            while i < n and source[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and source[i + 1] == "*":
            i += 2
            while i + 1 < n and not (source[i] == "*" and source[i + 1] == "/"):
                if source[i] == "\n":
                    out.append("\n")
                i += 1
            if i + 1 >= n:
                raise ValueError("Unterminated block comment in Rust source")
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _find_matching_brace(text: str, open_idx: int) -> int:
    depth = 0
    in_string = False
    i = open_idx
    while i < len(text):
        ch = text[i]
        if in_string:
            if ch == "\\" and i + 1 < len(text):
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ValueError("Unbalanced braces in #[contractimpl] block")


def _find_matching_paren(text: str, open_idx: int) -> int:
    depth = 0
    i = open_idx
    while i < len(text):
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ValueError("Unbalanced parentheses in function signature")


def _split_top_level_commas(params_str: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    angle_depth = 0
    paren_depth = 0
    bracket_depth = 0
    for ch in params_str:
        if ch == "<":
            angle_depth += 1
        elif ch == ">":
            angle_depth = max(0, angle_depth - 1)
        elif ch == "(":
            paren_depth += 1
        elif ch == ")":
            paren_depth = max(0, paren_depth - 1)
        elif ch == "[":
            bracket_depth += 1
        elif ch == "]":
            bracket_depth = max(0, bracket_depth - 1)
        elif ch == "," and angle_depth == 0 and paren_depth == 0 and bracket_depth == 0:
            item = " ".join("".join(current).split())
            if item:
                parts.append(item)
            current = []
            continue
        current.append(ch)

    tail = " ".join("".join(current).split())
    if tail:
        parts.append(tail)
    return parts


def parse_contractimpl_entrypoints(source: str) -> list[Entrypoint]:
    """Parse all `pub fn` entrypoints inside `#[contractimpl]` blocks."""
    cleaned = _strip_comments(source)
    attr_matches = list(re.finditer(r"#\[\s*contractimpl\s*\]", cleaned))
    if not attr_matches:
        raise ValueError("No #[contractimpl] block found")

    entrypoints: list[Entrypoint] = []
    for attr_match in attr_matches:
        impl_match = re.search(r"\bimpl\b[^{]*\{", cleaned[attr_match.end() :])
        if not impl_match:
            raise ValueError("Expected `impl ... {` after #[contractimpl]")
        brace_open = attr_match.end() + impl_match.end() - 1
        brace_close = _find_matching_brace(cleaned, brace_open)
        body = cleaned[brace_open + 1 : brace_close]

        pos = 0
        while pos < len(body):
            fn_match = re.search(r"\bpub\s+fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", body[pos:])
            if not fn_match:
                break
            fn_name = fn_match.group(1)
            paren_open = pos + fn_match.end() - 1
            paren_close = _find_matching_paren(body, paren_open)
            raw_params = body[paren_open + 1 : paren_close]

            rest = body[paren_close + 1 :]
            body_open_match = re.search(r"\{", rest)
            if not body_open_match:
                raise ValueError(f"Expected function body '{{' for `{fn_name}`")
            header_tail = rest[: body_open_match.start()].strip()
            if header_tail.startswith("->"):
                ret_type = " ".join(header_tail[2:].split())
                if not ret_type:
                    raise ValueError(f"Empty return type after '->' for `{fn_name}`")
            elif header_tail == "":
                ret_type = "()"
            else:
                raise ValueError(f"Unexpected tokens in signature of `{fn_name}`: {header_tail}")

            parsed_params = _split_top_level_commas(raw_params)
            user_args = tuple(
                p
                for p in parsed_params
                if not re.match(r"^_?env\s*:\s*&?\s*Env$", p)
            )
            entrypoints.append(Entrypoint(name=fn_name, args=user_args, return_type=ret_type))

            fn_body_open = paren_close + 1 + body_open_match.start()
            fn_body_close = _find_matching_brace(body, fn_body_open)
            pos = fn_body_close + 1

    if not entrypoints:
        raise ValueError("No `pub fn` entrypoints found in #[contractimpl] block")
    return entrypoints


def format_markdown_table(entrypoints: list[Entrypoint]) -> str:
    """Render parsed entrypoints as a deterministic Markdown table."""
    lines = [
        "| Entrypoint | Arguments | Return Type |",
        "|---|---|---|",
    ]
    for ep in entrypoints:
        args_cell = ", ".join(f"`{a}`" for a in ep.args) if ep.args else "—"
        ret_cell = f"`{ep.return_type}`".replace("|", "\\|")
        lines.append(f"| `{ep.name}` | {args_cell} | {ret_cell} |")
    return "\n".join(lines) + "\n"


def generate_abi_summary(lib_path: Path) -> str:
    if not lib_path.is_file():
        raise FileNotFoundError(f"Contract source not found: {lib_path}")
    source = lib_path.read_text(encoding="utf-8")
    entrypoints = parse_contractimpl_entrypoints(source)
    return format_markdown_table(entrypoints)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate a Markdown ABI summary table from #[contractimpl] in lib.rs."
    )
    parser.add_argument(
        "--lib",
        type=Path,
        default=DEFAULT_LIB_PATH,
        help="Path to contract lib.rs (default: contracts/pact/src/lib.rs)",
    )
    parser.add_argument(
        "--check",
        type=Path,
        default=None,
        help="Verify that the given Markdown file matches the generated ABI summary.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Write the generated Markdown table to this file instead of stdout.",
    )
    args = parser.parse_args(argv)

    try:
        rendered = generate_abi_summary(args.lib)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.check is not None:
        if not args.check.is_file():
            print(f"error: check target not found: {args.check}", file=sys.stderr)
            return 1
        existing = args.check.read_text(encoding="utf-8")
        if existing != rendered:
            print(
                f"error: ABI summary in {args.check} is out of date; "
                "regenerate with scripts/export-abi-summary.py",
                file=sys.stderr,
            )
            return 1
        return 0

    if args.output is not None:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
