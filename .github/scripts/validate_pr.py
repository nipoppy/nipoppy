#!/usr/bin/env python3
"""Validate pull request title prefixes and linked closing issues."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_LABELER_PATH = Path(".github/labeler.yml")
DEFAULT_LINKED_ISSUE_ATTEMPTS = 3
DEFAULT_LINKED_ISSUE_RETRY_DELAY = 3.0
GH_API_TIMEOUT_SECONDS = 30

PREFIX_PATTERN = re.compile(r"\\{1,2}\[([A-Z]+)\\{1,2}\]")
LEADING_PREFIXES_PATTERN = re.compile(
    r"^(?P<prefix_block>(?:\[[^\[\]]+\] *)+)(?P<description>.*)$"
)
BRACKETED_TOKEN_PATTERN = re.compile(r"\[([^\[\]]+)\]")

CLOSING_ISSUES_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      closingIssuesReferences(first: 10) {
        totalCount
        nodes {
          number
          url
        }
      }
    }
  }
}
""".strip()


def _strip_yaml_comment(line: str) -> str:
    """Remove trailing unquoted YAML comments from a line."""
    in_single = False
    in_double = False
    escaped = False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
            continue
        if char == "\\" and in_double:
            escaped = True
            continue
        if char == "'" and not in_double:
            in_single = not in_single
        elif char == '"' and not in_single:
            in_double = not in_double
        elif char == "#" and not in_single and not in_double:
            if index == 0 or line[index - 1].isspace():
                return line[:index]
    return line


def load_allowed_prefixes(labeler_path: Path = DEFAULT_LABELER_PATH) -> set[str]:
    """Extract allowed uppercase bracketed prefixes from ``.github/labeler.yml``."""
    content = labeler_path.read_text(encoding="utf-8")
    prefixes: set[str] = set()
    for raw_line in content.splitlines():
        line = _strip_yaml_comment(raw_line).strip()
        if not line:
            continue
        prefixes.update(PREFIX_PATTERN.findall(line))
    if not prefixes:
        raise ValueError(f"No allowed PR title prefixes found in {labeler_path}")
    return prefixes


def format_allowed_prefixes(allowed_prefixes: set[str]) -> str:
    """Format allowed prefixes as a comma-separated bracketed list."""
    return ", ".join(f"[{prefix}]" for prefix in sorted(allowed_prefixes))


def validate_pr_title(title: str, allowed_prefixes: set[str]) -> list[str]:
    """Validate a PR title against allowed prefixes and return any error messages."""
    formatted_allowed = format_allowed_prefixes(allowed_prefixes)
    errors: list[str] = []

    match = LEADING_PREFIXES_PATTERN.match(title)
    if not match:
        errors.append(
            "PR title must start with an allowed bracketed prefix followed by a "
            f"space and description (e.g. '[ENH] Add feature'). "
            f"Allowed prefixes (from .github/labeler.yml): {formatted_allowed}."
        )
        return errors

    prefix_block = match.group("prefix_block")
    description = match.group("description")
    tokens = BRACKETED_TOKEN_PATTERN.findall(prefix_block)

    if any(token.upper() == "WIP" for token in tokens):
        errors.append(
            "PR title must not use the '[WIP]' prefix. "
            "Remove '[WIP]' and use an allowed prefix before merging."
        )

    unsupported = [
        token
        for token in tokens
        if token not in allowed_prefixes and token.upper() != "WIP"
    ]
    if unsupported:
        formatted_invalid = ", ".join(f"[{token}]" for token in unsupported)
        errors.append(
            f"PR title contains unsupported prefix(es): {formatted_invalid}. "
            f"Allowed prefixes (from .github/labeler.yml): {formatted_allowed}."
        )

    if not description.strip():
        errors.append(
            "PR title must include a non-empty description after the prefix "
            "(e.g. '[ENH] Add feature')."
        )
    elif not prefix_block.endswith(" "):
        errors.append(
            "PR title prefix must be separated from the description by a space "
            "(e.g. '[ENH] Add feature')."
        )

    return errors


def parse_positive_int(raw_value: str | int | None, field_name: str) -> int:
    """Parse a strictly positive integer or raise ``ValueError``."""
    if raw_value is None or isinstance(raw_value, bool):
        raise ValueError(f"{field_name} must be a positive integer.")
    if isinstance(raw_value, int):
        value = raw_value
    else:
        stripped = raw_value.strip()
        if not stripped:
            raise ValueError(f"{field_name} must be a positive integer.")
        try:
            value = int(stripped)
        except ValueError as exc:
            raise ValueError(
                f"{field_name} must be a positive integer, got: {raw_value!r}"
            ) from exc
    if value <= 0:
        raise ValueError(f"{field_name} must be a positive integer, got: {raw_value!r}")
    return value


def fetch_closing_issues(repo: str, pr_number: int) -> tuple[int, list[dict]]:
    """Query GitHub GraphQL API for issues closed by a pull request."""
    parts = repo.split("/")
    if len(parts) != 2 or not all(parts):
        raise ValueError(f"Expected REPO in 'owner/name' format, got: {repo!r}")
    owner, name = parts

    cmd = [
        "gh",
        "api",
        "graphql",
        "-f",
        f"owner={owner}",
        "-f",
        f"name={name}",
        "-F",
        f"number={pr_number}",
        "-f",
        f"query={CLOSING_ISSUES_QUERY}",
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
        timeout=GH_API_TIMEOUT_SECONDS,
    )
    if result.returncode != 0:
        details = result.stderr.strip() or result.stdout.strip() or "unknown error"
        raise RuntimeError(
            f"Failed to query GitHub GraphQL API for {repo}#{pr_number}: {details}"
        )

    payload = json.loads(result.stdout)
    if payload.get("errors"):
        raise RuntimeError(
            f"GitHub GraphQL API returned errors: {json.dumps(payload['errors'])}"
        )

    repo_data = (payload.get("data") or {}).get("repository") or {}
    pr_data = repo_data.get("pullRequest")
    if pr_data is None:
        raise RuntimeError(f"Pull request {repo}#{pr_number} not found.")

    closing = pr_data.get("closingIssuesReferences") or {}
    total_count = int(closing.get("totalCount") or 0)
    nodes = [node for node in (closing.get("nodes") or []) if node is not None]
    return total_count, nodes


def run_title_check(title: str | None, labeler_path: Path) -> int:
    """Run the PR title check and return a process exit code."""
    if title is None:
        print("::error::PR_TITLE environment variable or --title must be set.")
        return 1

    try:
        allowed_prefixes = load_allowed_prefixes(labeler_path)
    except (OSError, ValueError) as exc:
        print(f"::error::{exc}")
        return 1

    errors = validate_pr_title(title, allowed_prefixes)
    if errors:
        for error in errors:
            print(f"::error::{error}")
        return 1

    print(f"PR title is valid: {title}")
    return 0


def run_linked_issue_check(
    repo: str | None,
    pr_number: str | int | None,
    *,
    attempts: int = DEFAULT_LINKED_ISSUE_ATTEMPTS,
    retry_delay: float = DEFAULT_LINKED_ISSUE_RETRY_DELAY,
) -> int:
    """Run the linked closing issue check and return a process exit code."""
    if not repo:
        print("::error::REPO environment variable or --repo must be set.")
        return 1

    try:
        parsed_pr_number = parse_positive_int(
            pr_number, "PR_NUMBER environment variable or --pr-number"
        )
    except ValueError as exc:
        print(f"::error::{exc}")
        return 1

    max_attempts = max(1, attempts)
    total_count = 0
    nodes: list[dict] = []

    for attempt in range(1, max_attempts + 1):
        try:
            total_count, nodes = fetch_closing_issues(repo, parsed_pr_number)
        except (
            RuntimeError,
            ValueError,
            json.JSONDecodeError,
            OSError,
            subprocess.SubprocessError,
        ) as exc:
            print(f"::error::{exc}")
            return 1

        if total_count >= 1:
            break

        if attempt < max_attempts and retry_delay > 0:
            print(
                f"No linked closing issues found yet "
                f"(attempt {attempt}/{max_attempts}); "
                f"retrying in {retry_delay:g}s..."
            )
            time.sleep(retry_delay)

    if total_count < 1:
        print(
            "::error::Pull request must link to at least one issue to close "
            "(e.g. include 'Closes #<issue-number>' in the PR description; "
            "if you linked an issue via the Development sidebar, edit the PR "
            "description to re-trigger this check or ask a maintainer to re-run it)."
        )
        return 1

    formatted_nodes = ", ".join(
        f"#{node['number']} ({node['url']})" for node in nodes if "number" in node
    )
    if formatted_nodes:
        print(f"Found {total_count} linked closing issue(s): {formatted_nodes}")
    else:
        print(f"Found {total_count} linked closing issue(s).")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    title_parser = subparsers.add_parser("title", help="Validate PR title prefix.")
    title_parser.add_argument(
        "--title",
        default=os.environ.get("PR_TITLE"),
        help="PR title to validate (defaults to PR_TITLE env var).",
    )
    title_parser.add_argument(
        "--labeler-config",
        type=Path,
        default=DEFAULT_LABELER_PATH,
        help="Path to labeler.yml (defaults to .github/labeler.yml).",
    )

    issue_parser = subparsers.add_parser(
        "linked-issue", help="Validate that the PR links to a closing issue."
    )
    issue_parser.add_argument(
        "--repo",
        default=os.environ.get("REPO"),
        help="Repository in 'owner/name' format (defaults to REPO env var).",
    )
    issue_parser.add_argument(
        "--pr-number",
        default=os.environ.get("PR_NUMBER"),
        help="Pull request number (defaults to PR_NUMBER env var).",
    )
    issue_parser.add_argument(
        "--attempts",
        type=int,
        default=DEFAULT_LINKED_ISSUE_ATTEMPTS,
        help="Maximum GraphQL query attempts before failing.",
    )
    issue_parser.add_argument(
        "--retry-delay",
        type=float,
        default=DEFAULT_LINKED_ISSUE_RETRY_DELAY,
        help="Seconds to wait between retries when no closing issue is found yet.",
    )

    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Entry point for CLI execution."""
    args = parse_args(argv)
    if args.command == "title":
        return run_title_check(args.title, args.labeler_config)
    return run_linked_issue_check(
        args.repo,
        args.pr_number,
        attempts=args.attempts,
        retry_delay=args.retry_delay,
    )


if __name__ == "__main__":
    sys.exit(main())
