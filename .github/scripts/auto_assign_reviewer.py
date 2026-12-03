#!/usr/bin/env python3
"""Automatically assign a reviewer to a PR when it is ready and checks pass.

Intended to be invoked from ``.github/workflows/auto_assign_reviewer.yml`` on
``workflow_run`` (``Run tests``), ``status`` (``pre-commit.ci - pr``), and
``pull_request_target`` (``ready_for_review`` / WIP removal ``edited``) events.
Uses Python standard library modules only so it runs without extra installs.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_API_URL = "https://api.github.com"
DEFAULT_PRE_COMMIT_CONTEXT = "pre-commit.ci - pr"
DEFAULT_TEST_WORKFLOW_FILE = "run_tests.yml"
MAINTAINER_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
NEXT_LINK_RE = re.compile(r'<([^>]+)>;\s*rel="next"')
POSITIVE_INT_RE = re.compile(r"^[1-9]\d*$")
WIP_RE = re.compile(r"\bWIP\b", re.IGNORECASE)


class GitHubAPIError(RuntimeError):
    """Error raised when a GitHub REST API request fails.

    Parameters
    ----------
    status : int
        HTTP status code returned by the API.
    message : str
        Error message from the API response.
    """

    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"GitHub API error {status}: {message}")
        self.status = status
        self.message = message


@dataclass(frozen=True)
class Config:
    """Configuration parsed from workflow environment variables."""

    owner: str
    repo: str
    event_name: str
    reviewers: tuple[str, ...]
    reviewer_logins: frozenset[str]
    number_of_reviewers: int
    test_workflow_file: str
    pre_commit_context: str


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


class GitHubClient:
    """Minimal GitHub REST API client built on ``urllib.request``.

    Parameters
    ----------
    token : str
        Bearer token used to authenticate API requests.
    api_url : str, optional
        Base URL of the GitHub REST API.
    timeout : int, optional
        Request timeout in seconds.
    """

    def __init__(
        self,
        token: str,
        api_url: str = DEFAULT_API_URL,
        timeout: int = 30,
    ) -> None:
        self.token = token
        self.api_url = api_url.rstrip("/")
        self._api_origin = self._origin(self.api_url)
        if not all(self._api_origin):
            raise ValueError(f"Invalid GitHub API URL: {api_url!r}")
        self.timeout = timeout

    @staticmethod
    def _origin(url: str) -> tuple[str, str]:
        parsed = urllib.parse.urlparse(url)
        return (parsed.scheme.lower(), parsed.netloc.lower())

    def _build_url(self, path: str, params: dict[str, Any] | None = None) -> str:
        url = f"{self.api_url}/{path.lstrip('/')}"
        if params:
            query = urllib.parse.urlencode(params)
            url = f"{url}?{query}"
        return url

    def request(
        self,
        method: str,
        url: str,
        *,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[Any, dict[str, str]]:
        """Send an HTTP request to the GitHub API and return decoded JSON.

        Parameters
        ----------
        method : str
            HTTP verb (e.g., ``"GET"``, ``"POST"``).
        url : str
            Absolute URL for the request.
        json_body : dict of str to Any, optional
            Optional JSON payload for write requests.

        Returns
        -------
        tuple[Any, dict[str, str]]
            Parsed JSON body and lowercased response headers.
        """
        if self._origin(url) != self._api_origin:
            raise ValueError(f"Refusing to send token to untrusted URL: {url}")

        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "nipoppy-auto-assign-reviewer",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        data: bytes | None = None
        if json_body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(json_body).encode("utf-8")

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        req.add_unredirected_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                parsed = json.loads(raw) if raw else None
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return parsed, resp_headers
        except urllib.error.HTTPError as err:
            raw_err = err.read().decode("utf-8", errors="replace")
            message = raw_err or str(err)
            try:
                err_payload = json.loads(raw_err)
                if isinstance(err_payload, dict) and err_payload.get("message"):
                    message = str(err_payload["message"])
            except json.JSONDecodeError:
                pass
            raise GitHubAPIError(err.code, message) from err

    def get_json(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        """Send a GET request and return the decoded JSON body."""
        data, _ = self.request("GET", self._build_url(path, params))
        return data

    def post_json(self, path: str, payload: dict[str, Any]) -> Any:
        """Send a POST request with a JSON payload and return decoded JSON."""
        data, _ = self.request("POST", self._build_url(path), json_body=payload)
        return data

    def paginate(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        items_key: str | None = None,
    ) -> list[dict[str, Any]]:
        """Collect all pages from a paginated GitHub REST endpoint.

        Parameters
        ----------
        path : str
            API path relative to ``api_url``.
        params : dict of str to Any, optional
            Query parameters; ``per_page=100`` is added by default.
        items_key : str, optional
            Dictionary key containing items when the endpoint wraps results
            in an object (e.g., ``"workflow_runs"`` or ``"statuses"``).

        Returns
        -------
        list of dict
            Concatenated items across all pages.
        """
        query = {"per_page": 100, **(params or {})}
        url: str | None = self._build_url(path, query)
        results: list[dict[str, Any]] = []

        while url:
            data, headers = self.request("GET", url)
            if items_key is not None:
                page_items = data.get(items_key, []) if isinstance(data, dict) else []
            else:
                page_items = data if isinstance(data, list) else []
            results.extend(page_items)

            link_header = headers.get("link", "")
            match = NEXT_LINK_RE.search(link_header)
            url = match.group(1) if match else None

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
    number_of_reviewers = int(raw_count)

    reviewers, reviewer_logins = parse_reviewers(env.get("REVIEWERS", ""))
    test_workflow_file = (
        env.get("TEST_WORKFLOW_FILE", DEFAULT_TEST_WORKFLOW_FILE).strip()
        or DEFAULT_TEST_WORKFLOW_FILE
    )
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
        number_of_reviewers=number_of_reviewers,
        test_workflow_file=test_workflow_file,
        pre_commit_context=pre_commit_context,
    )


def pick_reviewers(candidates: list[str], count: int) -> list[str]:
    """Randomly sample up to ``count`` reviewers without replacement."""
    sample_size = min(count, len(candidates))
    return secrets.SystemRandom().sample(candidates, sample_size)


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
        run = payload.get("workflow_run") or {}
        if run.get("event") != "pull_request" or run.get("conclusion") != "success":
            return (
                f'Workflow run event="{run.get("event")}", '
                f'conclusion="{run.get("conclusion")}"; skipping.'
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


def have_tests_passed(client: GitHubClient, config: Config, head_sha: str) -> bool:
    """Check whether the latest pull_request Run tests run succeeded."""
    workflow_id = _quote(config.test_workflow_file)
    path = (
        f"/repos/{_quote(config.owner)}/{_quote(config.repo)}"
        f"/actions/workflows/{workflow_id}/runs"
    )
    runs = client.paginate(
        path,
        params={"head_sha": head_sha, "event": "pull_request"},
        items_key="workflow_runs",
    )
    if not runs:
        log_info(
            f'No "{config.test_workflow_file}" pull_request run found for {head_sha}.'
        )
        return False

    latest_run = max(runs, key=lambda run: run["id"])
    if (
        latest_run.get("status") != "completed"
        or latest_run.get("conclusion") != "success"
    ):
        log_info(
            f'Latest "{config.test_workflow_file}" run (#{latest_run["id"]}) '
            f'for {head_sha} has status="{latest_run.get("status")}", '
            f'conclusion="{latest_run.get("conclusion")}".'
        )
        return False
    return True


def has_pre_commit_passed(client: GitHubClient, config: Config, head_sha: str) -> bool:
    """Check whether the pre-commit.ci commit status succeeded on head_sha."""
    path = (
        f"/repos/{_quote(config.owner)}/{_quote(config.repo)}"
        f"/commits/{_quote(head_sha)}/status"
    )
    statuses = client.paginate(path, items_key="statuses")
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


def resolve_candidate_pr_numbers(
    client: GitHubClient, config: Config, payload: dict[str, Any]
) -> list[int]:
    """Resolve open PR numbers associated with the triggering event."""
    if config.event_name == "pull_request_target":
        return [int(payload["pull_request"]["number"])]

    pulls_path = f"/repos/{_quote(config.owner)}/{_quote(config.repo)}/pulls"

    if config.event_name == "status":
        sha = payload.get("sha")
        if not sha:
            log_info("Status event is missing commit SHA; skipping.")
            return []
        open_prs = client.paginate(pulls_path, params={"state": "open"})
        return [
            int(pr["number"])
            for pr in open_prs
            if (pr.get("head") or {}).get("sha") == sha
        ]

    # workflow_run event
    run = payload["workflow_run"]
    repo_url = (payload.get("repository") or {}).get("url")
    pull_requests = run.get("pull_requests") or []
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
    head_owner = ((run.get("head_repository") or {}).get("owner") or {}).get("login")
    head_branch = run.get("head_branch")
    if not head_owner or not head_branch:
        log_info(
            f"Workflow run #{run.get('id')} has no associated PRs and "
            "missing head repository/branch info; skipping."
        )
        return []

    open_prs = client.paginate(
        pulls_path,
        params={"state": "open", "head": f"{head_owner}:{head_branch}"},
    )
    return [
        int(pr["number"])
        for pr in open_prs
        if (pr.get("head") or {}).get("sha") == run.get("head_sha")
    ]


def _expected_head_sha(config: Config, payload: dict[str, Any]) -> str | None:
    if config.event_name == "workflow_run":
        return (payload.get("workflow_run") or {}).get("head_sha")
    if config.event_name == "status":
        return payload.get("sha")
    return None


def _has_human_requested_reviewer(pr: dict[str, Any]) -> bool:
    has_user = any(
        reviewer.get("type") != "Bot"
        for reviewer in (pr.get("requested_reviewers") or [])
    )
    has_team = bool(pr.get("requested_teams"))
    return has_user or has_team


def _has_maintainer_review(
    client: GitHubClient,
    config: Config,
    pr_number: int,
    author_login: str | None,
) -> bool:
    path = (
        f"/repos/{_quote(config.owner)}/{_quote(config.repo)}/pulls/{pr_number}/reviews"
    )
    reviews = client.paginate(path)
    for review in reviews:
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
    client: GitHubClient, config: Config, pr_number: int
) -> bool:
    path = (
        f"/repos/{_quote(config.owner)}/{_quote(config.repo)}/issues/{pr_number}/events"
    )
    events = client.paginate(path)
    for event in events:
        if event.get("event") != "review_request_removed":
            continue
        if event.get("requested_team"):
            return True
        reviewer = event.get("requested_reviewer")
        if reviewer and reviewer.get("type") != "Bot":
            return True
    return False


def _all_required_checks_passed(
    client: GitHubClient, config: Config, pr_number: int, head_sha: str
) -> bool:
    if config.event_name != "workflow_run" and not have_tests_passed(
        client, config, head_sha
    ):
        log_info(f"PR #{pr_number} tests have not passed for {head_sha}; skipping.")
        return False

    if config.event_name != "status" and not has_pre_commit_passed(
        client, config, head_sha
    ):
        log_info(
            f'PR #{pr_number} "{config.pre_commit_context}" has not passed '
            f"for {head_sha}; skipping."
        )
        return False

    return True


def _check_pr_eligibility(
    read_client: GitHubClient,
    config: Config,
    payload: dict[str, Any],
    pr: dict[str, Any],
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

    if _has_human_requested_reviewer(pr):
        return f"PR #{pr_number} already has requested reviewer(s); skipping."

    author_login = ((pr.get("user") or {}).get("login") or "").lower() or None
    if _has_maintainer_review(read_client, config, pr_number, author_login):
        return f"PR #{pr_number} already has review(s); skipping."

    if _had_human_reviewer_removed(read_client, config, pr_number):
        return f"PR #{pr_number} previously had a reviewer removed; skipping."

    return None


def assign_reviewer_for_pr(
    read_client: GitHubClient,
    write_client: GitHubClient,
    config: Config,
    payload: dict[str, Any],
    pull_number: int,
) -> list[str]:
    """Check eligibility and request reviewer(s) for a single PR.

    Returns
    -------
    list of str
        Reviewer logins requested for the PR (empty if skipped).
    """
    pr_path = f"/repos/{_quote(config.owner)}/{_quote(config.repo)}/pulls/{pull_number}"
    pr = read_client.get_json(pr_path)
    pr_number = pr["number"]

    skip_reason = _check_pr_eligibility(read_client, config, payload, pr)
    if skip_reason:
        log_info(skip_reason)
        return []

    head_sha = (pr.get("head") or {}).get("sha", "")
    if not _all_required_checks_passed(read_client, config, pr_number, head_sha):
        return []

    author_login = ((pr.get("user") or {}).get("login") or "").lower() or None
    eligible = [
        reviewer for reviewer in config.reviewers if reviewer.lower() != author_login
    ]
    if not eligible:
        log_info(f"No eligible reviewers for PR #{pr_number}; skipping.")
        return []

    selected = pick_reviewers(eligible, config.number_of_reviewers)
    try:
        write_client.post_json(
            f"{pr_path}/requested_reviewers", {"reviewers": selected}
        )
        log_info(f"Requested reviewer(s) for PR #{pr_number}: {', '.join(selected)}")
        return selected
    except GitHubAPIError as err:
        if err.status == 422:
            log_warning(
                f"Could not request reviewer(s) [{', '.join(selected)}] "
                f"for PR #{pr_number}: {err.message}"
            )
            return []
        raise


def run(
    env: dict[str, str],
    payload: dict[str, Any],
    *,
    read_client: GitHubClient | None = None,
    write_client: GitHubClient | None = None,
) -> int:
    """Execute the auto-assign reviewer workflow logic.

    Parameters
    ----------
    env : dict of str to str
        Environment variable mapping.
    payload : dict of str to Any
        Parsed GitHub Actions event payload.
    read_client : GitHubClient, optional
        Client for read-only API calls (defaults to ``GITHUB_TOKEN``).
    write_client : GitHubClient, optional
        Client for requesting reviewers (defaults to ``APP_TOKEN``).

    Returns
    -------
    int
        Process exit code (``0`` on success, ``1`` on configuration error).
    """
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

    api_url = env.get("GITHUB_API_URL", "").strip() or DEFAULT_API_URL
    if read_client is None:
        github_token = env.get("GITHUB_TOKEN", "").strip()
        if not github_token:
            log_error("Missing GITHUB_TOKEN environment variable.")
            return 1
        read_client = GitHubClient(github_token, api_url=api_url)

    if write_client is None:
        app_token = env.get("APP_TOKEN", "").strip()
        if not app_token:
            log_error("Missing APP_TOKEN environment variable.")
            return 1
        write_client = GitHubClient(app_token, api_url=api_url)

    pr_numbers = resolve_candidate_pr_numbers(read_client, config, payload)
    if not pr_numbers:
        log_info("No matching open pull requests found.")
        return 0

    exit_code = 0
    for pull_number in pr_numbers:
        try:
            assign_reviewer_for_pr(
                read_client, write_client, config, payload, pull_number
            )
        except GitHubAPIError as err:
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
