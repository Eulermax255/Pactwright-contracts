#!/usr/bin/env python3
"""Validate ADR numbering, Status headers, supersession references, and relative links."""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path


DEFAULT_ADR_DIR = Path(__file__).resolve().parent.parent / "docs" / "adr"
VALID_STATUSES = frozenset({"Accepted", "Superseded", "Proposed", "Deprecated"})
FILENAME_RE = re.compile(r"^ADR-(\d+)\.md$")
HEADING_RE = re.compile(r"^#\s+ADR-(\d+)\b", re.MULTILINE)
STATUS_RE = re.compile(r"^(?:-\s+)?\*\*Status:\*\*\s*([A-Za-z]+)\b|^Status:\s*([A-Za-z]+)\b", re.MULTILINE)
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
ADR_REF_RE = re.compile(r"\bADR-(\d+)\b")


@dataclass(frozen=True)
class AdrIssue:
    file: Path
    message: str


def validate_adr_directory(adr_dir: Path) -> list[AdrIssue]:
    """Validate all ADR-*.md files in `adr_dir` and return a list of issues."""
    if not adr_dir.is_dir():
        raise FileNotFoundError(f"ADR directory not found: {adr_dir}")

    adr_files = sorted(adr_dir.glob("ADR-*.md"))
    if not adr_files:
        raise ValueError(f"No ADR-*.md files found in {adr_dir}")

    issues: list[AdrIssue] = []
    seen_numbers: dict[int, Path] = {}

    for path in adr_files:
        fname_match = FILENAME_RE.match(path.name)
        if not fname_match:
            issues.append(AdrIssue(path, f"Invalid ADR filename format: {path.name}"))
            continue
        num = int(fname_match.group(1))
        if num in seen_numbers:
            issues.append(
                AdrIssue(path, f"Duplicate ADR number {num:03d} (already in {seen_numbers[num].name})")
            )
        else:
            seen_numbers[num] = path

        content = path.read_text(encoding="utf-8")

        heading_match = HEADING_RE.search(content)
        if heading_match and int(heading_match.group(1)) != num:
            issues.append(
                AdrIssue(
                    path,
                    f"Heading ADR-{heading_match.group(1)} does not match filename ADR-{num:03d}",
                )
            )

        status_match = STATUS_RE.search(content)
        if not status_match:
            issues.append(AdrIssue(path, "Missing Status header"))
            status = None
        else:
            status = status_match.group(1) or status_match.group(2)
            if status not in VALID_STATUSES:
                issues.append(
                    AdrIssue(
                        path,
                        f"Invalid Status '{status}'; expected one of {sorted(VALID_STATUSES)}",
                    )
                )

        if status == "Superseded":
            refs = {int(m.group(1)) for m in ADR_REF_RE.finditer(content)}
            superseding = refs - {num}
            if not superseding:
                issues.append(
                    AdrIssue(
                        path,
                        "Superseded ADR must reference the superseding ADR number (e.g., ADR-017)",
                    )
                )

        for link_match in LINK_RE.finditer(content):
            raw_target = link_match.group(1).strip()
            if not raw_target or raw_target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            rel_part = raw_target.split("#", 1)[0]
            if not rel_part:
                continue
            resolved = (path.parent / rel_part).resolve()
            if not resolved.exists():
                issues.append(AdrIssue(path, f"Broken relative link: {raw_target}"))

    return issues


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate ADR numbering, Status headers, supersession refs, and relative links."
    )
    parser.add_argument(
        "--adr-dir",
        type=Path,
        default=DEFAULT_ADR_DIR,
        help="Directory containing ADR-*.md files (default: docs/adr)",
    )
    args = parser.parse_args(argv)

    try:
        issues = validate_adr_directory(args.adr_dir)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if issues:
        for issue in issues:
            print(f"{issue.file}: {issue.message}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
