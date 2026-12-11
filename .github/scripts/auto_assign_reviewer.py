#!/usr/bin/env python3
"""Automatically assign a reviewer to a PR when it is ready and checks pass.

Invoked from ``.github/workflows/auto_assign_reviewer.yml`` on ``workflow_run``
(``Run tests``, ``Build documentation``), ``status`` (``pre-commit.ci - pr``),
and ``pull_request_target`` (``ready_for_review`` / WIP-removal ``edited``)
events. Uses Python standard library modules and the GitHub CLI (``gh``) only.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

DEFAULT_PRE_COMMIT_CONTEXT = "pre-commit.ci - pr"
MAINTAINER_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
PASSING_BUCKETS = frozenset({"pass", "skipping"})
POSITIVE_INT_RE = re.compile(r"^[1-9]\d*$")
WIP_RE = re.compile(r"\bWIP\b", re.IGNORECASE)

GhRunner = Callable[..., subprocess.CompletedProcess[str]]


class GhError(RuntimeError):
    """Error raised when a ``gh`` CLI invocation fails."""

    def __init__(self, returncode: int, stderr: str) -> None:
        message = stderr.strip() or f"gh exited with status {returncode}"
        super().__init__(message)
        self.returncode = returncode
        self.stderr = message


@dataclass(frozen=True)
class Config:
    """Configuration parsed from workflow environment variables."""

    owner: str
    repo: str
    event_name: str
    reviewers: tuple[str, ...]
    reviewer_logins: frozenset[str]
    number_of_reviewers: int
    pre_commit_context: str

    @property
    def full_repo(self) -> str:
        """Return ``owner/repo``."""
        return f"{self.owner}/{self.repo}"


def _sanitize_annotation(message: str) -> str:
    """Escape characters that can break GitHub Actions workflow commands."""
    return message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def log_info(message: str) -> None:
    """Write an informational log message to stdout."""
    print(message)


def log_warning(message: str) -> None:
    """Emit a GitHub Actions warning annotation."""
    print(f"::warning::{_sanitize_annotation(message)}")


def log_error(message: str) -> None:
    """Emit a GitHub Actions error annotation to stderr."""
    print(f"::error::{_sanitize_annotation(message)}", file=sys.stderr)


def default_gh_runner(
    args: list[str], *, token: str, input_data: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Execute ``gh`` with ``GH_TOKEN`` set to ``token``."""
    env = {**os.environ, "GH_TOKEN": token}
    return subprocess.run(
        ["gh", *args],
        input=input_data,
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )


def gh_json(
    runner: GhRunner,
    args: list[str],
    *,
    token: str,
    input_data: str | None = None,
) -> Any:
    """Run a ``gh`` command and parse its JSON stdout."""
    proc = runner(args, token=token, input_data=input_data)
    if proc.returncode != 0:
        raise GhError(proc.returncode, proc.stderr)
    if not proc.stdout.strip():
        return None
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as err:
        raise GhError(proc.returncode, f"Invalid JSON from gh: {err}") from err


def gh_paginate(
    runner: GhRunner,
    endpoint: str,
    *,
    token: str,
    items_key: str | None = None,
) -> list[dict[str, Any]]:
    """Fetch all pages from a GitHub REST endpoint via ``gh api --paginate``."""
    pages = gh_json(runner, ["api", "--paginate", "--slurp", endpoint], token=token)
    results: list[dict[str, Any]] = []
    for page in pages or []:
        if items_key is not None:
            if isinstance(page, dict):
                results.extend(page.get(items_key) or [])
        elif isinstance(page, list):
            results.extend(page)
    return results


def parse_reviewers(raw: str) -> tuple[tuple[str, ...], frozenset[str]]:
    """Parse a comma-separated reviewer list with case-insensitive dedup."""
    reviewers: list[str] = []
    seen: set[str] = set()
    for entry in raw.split(","):
        name = entry.strip()
        if not name:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        reviewers.append(name)
    return tuple(reviewers), frozenset(seen)


def load_config(env: dict[str, str]) -> Config:
    """Parse and validate workflow configuration from environment variables."""
    repository = env.get("GITHUB_REPOSITORY", "")
    if "/" not in repository:
        raise ValueError(
            f'Invalid GITHUB_REPOSITORY: "{repository}" (expected "owner/repo").'
        )
    owner, repo = repository.split("/", 1)

    event_name = env.get("GITHUB_EVENT_NAME", "").strip()
    if not event_name:
        raise ValueError("Missing GITHUB_EVENT_NAME environment variable.")

    raw_count = env.get("NUMBER_OF_REVIEWERS", "1").strip()
    if not POSITIVE_INT_RE.match(raw_count):
        raise ValueError(
            f'Invalid NUMBER_OF_REVIEWERS: "{raw_count}" (expected a positive integer).'
        )

    reviewers, reviewer_logins = parse_reviewers(env.get("REVIEWERS", ""))
    pre_commit_context = (
        env.get("PRE_COMMIT_CONTEXT", DEFAULT_PRE_COMMIT_CONTEXT).strip()
        or DEFAULT_PRE_COMMIT_CONTEXT
    )

    return Config(
        owner=owner,
        repo=repo,
        event_name=event_name,
        reviewers=reviewers,
        reviewer_logins=reviewer_logins,
        number_of_reviewers=int(raw_count),
        pre_commit_context=pre_commit_context,
    )


def should_skip_event(config: Config, payload: dict[str, Any]) -> str | None:
    """Return a skip reason if the triggering event itself does not qualify."""
    if config.event_name == "pull_request_target":
        if payload.get("action") == "edited":
            old_title = ((payload.get("changes") or {}).get("title") or {}).get(
                "from"
            ) or ""
            if not WIP_RE.search(old_title):
                return "PR title edit did not remove a WIP marker; skipping."
        return None

    if config.event_name == "workflow_run":
        run_obj = payload.get("workflow_run") or {}
        if (
            run_obj.get("event") != "pull_request"
            or run_obj.get("conclusion") == "skipped"
        ):
            return (
                f'Workflow run event="{run_obj.get("event")}", '
                f'conclusion="{run_obj.get("conclusion")}"; skipping.'
            )
        return None

    if config.event_name == "status":
        if (
            payload.get("context") != config.pre_commit_context
            or payload.get("state") != "success"
        ):
            return (
                f'Status context="{payload.get("context")}", '
                f'state="{payload.get("state")}"; skipping.'
            )
        return None

    return f'Unsupported event "{config.event_name}"; skipping.'


def _quote(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def resolve_candidate_pr_numbers(
    runner: GhRunner, config: Config, payload: dict[str, Any], token: str
) -> list[int]:
    """Resolve open PR numbers associated with the triggering event."""
    if config.event_name == "pull_request_target":
        return [int(payload["pull_request"]["number"])]

    repo_prefix = f"repos/{_quote(config.owner)}/{_quote(config.repo)}"

    if config.event_name == "status":
        sha = payload.get("sha")
        if not sha:
            log_info("Status event is missing commit SHA; skipping.")
            return []
        open_prs = gh_paginate(
            runner, f"{repo_prefix}/pulls?state=open&per_page=100", token=token
        )
        return [
            int(pr["number"])
            for pr in open_prs
            if (pr.get("head") or {}).get("sha") == sha
        ]

    run_obj = payload["workflow_run"]
    repo_url = (payload.get("repository") or {}).get("url")
    pull_requests = run_obj.get("pull_requests") or []
    if pull_requests:
        same_repo_numbers = list(
            dict.fromkeys(
                int(pr["number"])
                for pr in pull_requests
                if not repo_url
                or not ((pr.get("base") or {}).get("repo") or {}).get("url")
                or pr["base"]["repo"]["url"] == repo_url
            )
        )
        if same_repo_numbers:
            return same_repo_numbers

    # GitHub leaves workflow_run.pull_requests empty for fork PRs.
    head_owner = ((run_obj.get("head_repository") or {}).get("owner") or {}).get(
        "login"
    )
    head_branch = run_obj.get("head_branch")
    if not head_owner or not head_branch:
        log_info(
            f"Workflow run #{run_obj.get('id')} has no associated PRs and "
            "missing head repository/branch info; skipping."
        )
        return []

    head_query = urllib.parse.urlencode(
        {"state": "open", "head": f"{head_owner}:{head_branch}", "per_page": 100}
    )
    open_prs = gh_paginate(runner, f"{repo_prefix}/pulls?{head_query}", token=token)
    return [
        int(pr["number"])
        for pr in open_prs
        if (pr.get("head") or {}).get("sha") == run_obj.get("head_sha")
    ]


def expected_required_contexts(
    runner: GhRunner, config: Config, base_ref: str, token: str
) -> set[str]:
    """Return required status check contexts from repository rulesets."""
    if not base_ref:
        return set()
    endpoint = (
        f"repos/{_quote(config.owner)}/{_quote(config.repo)}"
        f"/rules/branches/{_quote(base_ref)}?per_page=100"
    )
    rules = gh_paginate(runner, endpoint, token=token)
    contexts: set[str] = set()
    for rule in rules:
        if not isinstance(rule, dict) or rule.get("type") != "required_status_checks":
            continue
        params = rule.get("parameters") or {}
        for check in params.get("required_status_checks") or []:
            context = check.get("context")
            if context:
                contexts.add(context)
    return contexts


def required_checks_passed(
    runner: GhRunner, config: Config, pr_number: int, base_ref: str, token: str
) -> bool:
    """Return True if all branch-protection required checks pass for the PR."""
    proc = runner(
        [
            "pr",
            "checks",
            str(pr_number),
            "--repo",
            config.full_repo,
            "--required",
            "--json",
            "name,bucket,state",
        ],
        token=token,
    )
    if proc.returncode != 0:
        if "no checks reported" in proc.stderr.lower() or (
            "no required checks reported" in proc.stderr.lower()
        ):
            log_info(f"PR #{pr_number} has no required checks reported yet; skipping.")
            return False
        raise GhError(proc.returncode, proc.stderr)

    try:
        checks = json.loads(proc.stdout) if proc.stdout.strip() else []
    except json.JSONDecodeError as err:
        raise GhError(proc.returncode, f"Invalid JSON from gh: {err}") from err
    if not checks:
        log_info(f"PR #{pr_number} has no required checks reported yet; skipping.")
        return False

    expected = expected_required_contexts(runner, config, base_ref, token)
    reported_names = {c.get("name") for c in checks}
    missing = sorted(expected - reported_names)
    if missing:
        log_info(
            f"PR #{pr_number} missing required check(s) "
            f"({', '.join(missing)}); skipping."
        )
        return False

    not_passing = [
        f"{c.get('name')}={c.get('state')}"
        for c in checks
        if c.get("bucket") not in PASSING_BUCKETS
    ]
    if not_passing:
        log_info(
            f"PR #{pr_number} required checks not all passing "
            f"({', '.join(not_passing)}); skipping."
        )
        return False
    return True


def pre_commit_passed(
    runner: GhRunner, config: Config, head_sha: str, token: str
) -> bool:
    """Return True if the pre-commit.ci commit status succeeded on head_sha."""
    endpoint = (
        f"repos/{_quote(config.owner)}/{_quote(config.repo)}"
        f"/commits/{_quote(head_sha)}/status?per_page=100"
    )
    statuses = gh_paginate(runner, endpoint, token=token, items_key="statuses")
    matching = [
        status
        for status in statuses
        if status.get("context") == config.pre_commit_context
    ]
    if not matching:
        log_info(
            f'No "{config.pre_commit_context}" commit status found for {head_sha}.'
        )
        return False

    state = matching[0].get("state")
    if state != "success":
        log_info(
            f'Commit status "{config.pre_commit_context}" for {head_sha} '
            f'has state="{state}".'
        )
        return False
    return True


def _expected_head_sha(config: Config, payload: dict[str, Any]) -> str | None:
    if config.event_name == "workflow_run":
        return (payload.get("workflow_run") or {}).get("head_sha")
    if config.event_name == "status":
        return payload.get("sha")
    return None


def _has_maintainer_review(
    runner: GhRunner,
    config: Config,
    pr_number: int,
    author_login: str | None,
    token: str,
) -> bool:
    endpoint = (
        f"repos/{_quote(config.owner)}/{_quote(config.repo)}"
        f"/pulls/{pr_number}/reviews?per_page=100"
    )
    for review in gh_paginate(runner, endpoint, token=token):
        user = review.get("user")
        if not user or user.get("type") == "Bot":
            continue
        login = (user.get("login") or "").lower()
        if not login or login == author_login:
            continue
        if (
            login in config.reviewer_logins
            or review.get("author_association") in MAINTAINER_ASSOCIATIONS
        ):
            return True
    return False


def _had_human_reviewer_removed(
    runner: GhRunner, config: Config, pr_number: int, token: str
) -> bool:
    endpoint = (
        f"repos/{_quote(config.owner)}/{_quote(config.repo)}"
        f"/issues/{pr_number}/events?per_page=100"
    )
    for event in gh_paginate(runner, endpoint, token=token):
        if event.get("event") != "review_request_removed":
            continue
        if event.get("requested_team"):
            return True
        reviewer = event.get("requested_reviewer")
        if reviewer and reviewer.get("type") != "Bot":
            return True
    return False


def _check_pr_eligibility(
    runner: GhRunner,
    config: Config,
    payload: dict[str, Any],
    pr: dict[str, Any],
    token: str,
) -> str | None:
    """Return a skip reason if the PR is not eligible for assignment."""
    pr_number = pr["number"]
    if pr.get("state") != "open":
        return f'PR #{pr_number} is not open (state="{pr.get("state")}"); skipping.'

    head_sha = (pr.get("head") or {}).get("sha", "")
    expected_sha = _expected_head_sha(config, payload)
    if expected_sha and head_sha != expected_sha:
        return (
            f"PR #{pr_number} head SHA ({head_sha}) does not match "
            f"trigger SHA ({expected_sha}); skipping."
        )

    if pr.get("draft"):
        return f"PR #{pr_number} is a draft; skipping."

    if WIP_RE.search(pr.get("title") or ""):
        return f"PR #{pr_number} title contains WIP; skipping."

    has_human_req = any(
        reviewer.get("type") != "Bot"
        for reviewer in (pr.get("requested_reviewers") or [])
    ) or bool(pr.get("requested_teams"))
    if has_human_req:
        return f"PR #{pr_number} already has requested reviewer(s); skipping."

    author_login = ((pr.get("user") or {}).get("login") or "").lower() or None
    if _has_maintainer_review(runner, config, pr_number, author_login, token):
        return f"PR #{pr_number} already has review(s); skipping."

    if _had_human_reviewer_removed(runner, config, pr_number, token):
        return f"PR #{pr_number} previously had a reviewer removed; skipping."

    return None


def assign_reviewer_for_pr(
    runner: GhRunner,
    config: Config,
    payload: dict[str, Any],
    pull_number: int,
    *,
    read_token: str,
    write_token: str,
) -> list[str]:
    """Check eligibility and request reviewer(s) for a single PR."""
    pr_endpoint = (
        f"repos/{_quote(config.owner)}/{_quote(config.repo)}/pulls/{pull_number}"
    )
    pr = gh_json(runner, ["api", pr_endpoint], token=read_token)
    pr_number = pr["number"]

    skip_reason = _check_pr_eligibility(runner, config, payload, pr, read_token)
    if skip_reason:
        log_info(skip_reason)
        return []

    head_sha = (pr.get("head") or {}).get("sha", "")
    base_ref = (pr.get("base") or {}).get("ref", "")
    if not required_checks_passed(runner, config, pr_number, base_ref, read_token):
        return []

    # Re-verify head SHA to avoid mixing checks from a newer commit with pre-commit.
    refreshed_pr = gh_json(runner, ["api", pr_endpoint], token=read_token)
    if (refreshed_pr.get("head") or {}).get("sha") != head_sha:
        log_info(f"PR #{pr_number} head SHA changed during check lookup; skipping.")
        return []

    if config.event_name != "status" and not pre_commit_passed(
        runner, config, head_sha, read_token
    ):
        log_info(
            f'PR #{pr_number} "{config.pre_commit_context}" has not passed '
            f"for {head_sha}; skipping."
        )
        return []

    author_login = ((pr.get("user") or {}).get("login") or "").lower() or None
    eligible = [r for r in config.reviewers if r.lower() != author_login]
    if not eligible:
        log_info(f"No eligible reviewers for PR #{pr_number}; skipping.")
        return []

    selected = secrets.SystemRandom().sample(
        eligible, min(config.number_of_reviewers, len(eligible))
    )
    try:
        gh_json(
            runner,
            ["api", "-X", "POST", f"{pr_endpoint}/requested_reviewers", "--input", "-"],
            token=write_token,
            input_data=json.dumps({"reviewers": selected}),
        )
        log_info(f"Requested reviewer(s) for PR #{pr_number}: {', '.join(selected)}")
        return selected
    except GhError as err:
        if "HTTP 422" in err.stderr:
            log_warning(
                f"Could not request reviewer(s) [{', '.join(selected)}] "
                f"for PR #{pr_number}: {err.stderr}"
            )
            return []
        raise


def run(
    env: dict[str, str],
    payload: dict[str, Any],
    *,
    runner: GhRunner = default_gh_runner,
) -> int:
    """Execute the auto-assign reviewer workflow logic."""
    try:
        config = load_config(env)
    except ValueError as err:
        log_error(str(err))
        return 1

    skip_reason = should_skip_event(config, payload)
    if skip_reason:
        log_info(skip_reason)
        return 0

    if not config.reviewers:
        log_info("No reviewers configured; skipping.")
        return 0

    read_token = env.get("GITHUB_TOKEN", "").strip()
    if not read_token:
        log_error("Missing GITHUB_TOKEN environment variable.")
        return 1

    write_token = env.get("APP_TOKEN", "").strip()
    if not write_token:
        log_error("Missing APP_TOKEN environment variable.")
        return 1

    try:
        pr_numbers = resolve_candidate_pr_numbers(runner, config, payload, read_token)
    except GhError as err:
        log_error(f"Failed resolving candidate PRs: {err}")
        return 1
    if not pr_numbers:
        log_info("No matching open pull requests found.")
        return 0

    exit_code = 0
    for pull_number in pr_numbers:
        try:
            assign_reviewer_for_pr(
                runner,
                config,
                payload,
                pull_number,
                read_token=read_token,
                write_token=write_token,
            )
        except GhError as err:
            log_error(f"Failed processing PR #{pull_number}: {err}")
            exit_code = 1
    return exit_code


def main() -> int:
    """CLI entry point for GitHub Actions."""
    event_path = os.environ.get("GITHUB_EVENT_PATH", "").strip()
    if not event_path:
        log_error("Missing GITHUB_EVENT_PATH environment variable.")
        return 1

    payload = json.loads(Path(event_path).read_text(encoding="utf-8"))
    return run(dict(os.environ), payload)


if __name__ == "__main__":
    raise SystemExit(main())
