"""Unit tests for .github/scripts/auto_assign_reviewer.py."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPT_PATH = (
    Path(__file__).parents[2] / ".github" / "scripts" / "auto_assign_reviewer.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("auto_assign_reviewer", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mod = _load_module()

REPO_URL = "https://api.github.com/repos/nipoppy/nipoppy"


class FakeGh:
    """In-memory stub simulating ``gh`` CLI calls."""

    def __init__(
        self,
        *,
        prs: dict[int, dict[str, Any]] | None = None,
        pr_refreshes: dict[int, dict[str, Any]] | None = None,
        open_prs: list[dict[str, Any]] | None = None,
        reviews: dict[int, list[dict[str, Any]]] | None = None,
        events: dict[int, list[dict[str, Any]]] | None = None,
        required_checks: list[dict[str, Any]] | None = None,
        required_checks_error: tuple[int, str] | None = None,
        required_rules: list[dict[str, Any]] | None = None,
        statuses: list[dict[str, Any]] | None = None,
        post_errors: dict[int, tuple[int, str]] | None = None,
        resolve_error: tuple[int, str] | None = None,
    ) -> None:
        self.prs = prs or {}
        self.pr_refreshes = pr_refreshes or {}
        self._pr_get_counts: dict[int, int] = {}
        self.open_prs = open_prs or []
        self.reviews = reviews or {}
        self.events = events or {}
        self.required_checks = required_checks
        self.required_checks_error = required_checks_error
        self.required_rules = required_rules or []
        self.statuses = statuses or []
        self.post_errors = post_errors or {}
        self.resolve_error = resolve_error
        self.post_calls: list[tuple[str, dict[str, Any], str]] = []
        self.calls: list[tuple[list[str], str]] = []

    def _ok(self, args: list[str], data: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            ["gh", *args], 0, stdout=json.dumps(data), stderr=""
        )

    def _err(
        self, args: list[str], code: int, stderr: str
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            ["gh", *args], code, stdout="", stderr=stderr
        )

    def _handle_paginated(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        endpoint = args[3]
        path = endpoint.split("?", 1)[0]
        if path == "repos/nipoppy/nipoppy/pulls":
            if self.resolve_error is not None:
                return self._err(args, *self.resolve_error)
            return self._ok(args, [self.open_prs])
        if path.startswith("repos/nipoppy/nipoppy/rules/branches/"):
            return self._ok(args, [self.required_rules])
        if path.endswith("/reviews"):
            return self._ok(args, [self.reviews.get(int(path.split("/")[-2]), [])])
        if path.endswith("/events"):
            return self._ok(args, [self.events.get(int(path.split("/")[-2]), [])])
        if path.endswith("/status"):
            return self._ok(args, [{"statuses": self.statuses}])
        raise AssertionError(f"Unexpected paginated endpoint: {endpoint}")

    def _handle_get(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        endpoint = args[1]
        if endpoint.startswith("repos/nipoppy/nipoppy/pulls/"):
            pr_number = int(endpoint.rsplit("/", 1)[-1])
            count = self._pr_get_counts.get(pr_number, 0)
            self._pr_get_counts[pr_number] = count + 1
            if count > 0 and pr_number in self.pr_refreshes:
                return self._ok(args, self.pr_refreshes[pr_number])
            return self._ok(args, self.prs[pr_number])
        raise AssertionError(f"Unexpected api endpoint: {endpoint}")

    def __call__(
        self,
        args: list[str],
        *,
        token: str,
        input_data: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Dispatch stubbed ``gh`` commands."""
        self.calls.append((args, token))

        if args[:2] == ["pr", "checks"]:
            if self.required_checks_error is not None:
                return self._err(args, *self.required_checks_error)
            checks = (
                self.required_checks
                if self.required_checks is not None
                else _passing_required_checks()
            )
            return self._ok(args, checks)

        if args[:3] == ["api", "-X", "POST"]:
            endpoint = args[3]
            pr_number = int(endpoint.split("/")[-2])
            if pr_number in self.post_errors:
                return self._err(args, *self.post_errors[pr_number])
            self.post_calls.append((endpoint, json.loads(input_data or "{}"), token))
            return self._ok(args, {})

        if args[:3] == ["api", "--paginate", "--slurp"]:
            return self._handle_paginated(args)

        if args[0] == "api" and len(args) == 2:
            return self._handle_get(args)

        raise AssertionError(f"Unexpected gh command: {args}")


def _base_env(event_name: str, **overrides: str) -> dict[str, str]:
    env = {
        "GITHUB_REPOSITORY": "nipoppy/nipoppy",
        "GITHUB_EVENT_NAME": event_name,
        "GITHUB_TOKEN": "ghs_read_token",
        "APP_TOKEN": "ghs_app_token",
        "REVIEWERS": "michellewang,mathdugre",
        "NUMBER_OF_REVIEWERS": "1",
        "PRE_COMMIT_CONTEXT": "pre-commit.ci - pr",
    }
    env.update(overrides)
    return env


def _make_pr(
    number: int = 10,
    *,
    state: str = "open",
    draft: bool = False,
    title: str = "[ENH] Example change",
    head_sha: str = "abc123",
    base_ref: str = "main",
    author: str = "mathdugre",
    requested_reviewers: list[dict[str, Any]] | None = None,
    requested_teams: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "number": number,
        "state": state,
        "draft": draft,
        "title": title,
        "head": {"sha": head_sha},
        "base": {"ref": base_ref},
        "user": {"login": author},
        "requested_reviewers": requested_reviewers or [],
        "requested_teams": requested_teams or [],
    }


def _passing_pre_commit() -> list[dict[str, Any]]:
    return [{"context": "pre-commit.ci - pr", "state": "success"}]


def _passing_required_checks() -> list[dict[str, Any]]:
    return [
        {"name": "test (ubuntu-latest, 3.11)", "bucket": "pass", "state": "SUCCESS"},
        {"name": "test (ubuntu-latest, 3.14)", "bucket": "pass", "state": "SUCCESS"},
    ]


def test_workflow_run_assigns_even_when_non_required_job_cancelled():
    pr = _make_pr(10, author="mathdugre")
    gh = FakeGh(prs={10: pr}, statuses=_passing_pre_commit())
    payload = {
        "repository": {"url": REPO_URL},
        "workflow_run": {
            "id": 1,
            "event": "pull_request",
            "conclusion": "cancelled",
            "head_sha": "abc123",
            "pull_requests": [{"number": 10, "base": {"repo": {"url": REPO_URL}}}],
        },
    }

    assert mod.run(_base_env("workflow_run"), payload, runner=gh) == 0
    assert gh.post_calls == [
        (
            "repos/nipoppy/nipoppy/pulls/10/requested_reviewers",
            {"reviewers": ["michellewang"]},
            "ghs_app_token",
        )
    ]


@pytest.mark.parametrize(
    ("statuses", "expected_log"),
    [
        ([], 'No "pre-commit.ci - pr" commit status found'),
        (
            [{"context": "pre-commit.ci - pr", "state": "pending"}],
            'has state="pending"',
        ),
        (
            [{"context": "pre-commit.ci - pr", "state": "failure"}],
            'has state="failure"',
        ),
        (
            [{"context": "docs/readthedocs.org:nipoppy", "state": "success"}],
            'No "pre-commit.ci - pr" commit status found',
        ),
    ],
)
def test_workflow_run_skips_when_pre_commit_not_passed(statuses, expected_log, capsys):
    pr = _make_pr(10, author="mathdugre")
    gh = FakeGh(prs={10: pr}, statuses=statuses)
    payload = {
        "repository": {"url": REPO_URL},
        "workflow_run": {
            "id": 1,
            "event": "pull_request",
            "conclusion": "success",
            "head_sha": "abc123",
            "pull_requests": [{"number": 10, "base": {"repo": {"url": REPO_URL}}}],
        },
    }

    assert mod.run(_base_env("workflow_run"), payload, runner=gh) == 0
    assert gh.post_calls == []
    assert expected_log in capsys.readouterr().out


def test_status_event_assigns_fork_pr_when_required_checks_passed():
    pr = _make_pr(20, head_sha="forksha", author="external-contributor")
    gh = FakeGh(prs={20: pr}, open_prs=[pr])
    payload = {
        "context": "pre-commit.ci - pr",
        "state": "success",
        "sha": "forksha",
    }

    assert mod.run(_base_env("status"), payload, runner=gh) == 0
    assert len(gh.post_calls) == 1
    endpoint, body, token = gh.post_calls[0]
    assert endpoint == "repos/nipoppy/nipoppy/pulls/20/requested_reviewers"
    assert token == "ghs_app_token"
    assert len(body["reviewers"]) == 1
    assert body["reviewers"][0] in {"michellewang", "mathdugre"}


@pytest.mark.parametrize(
    ("required_checks", "required_checks_error", "expected_log"),
    [
        (
            [
                {
                    "name": "test (ubuntu-latest, 3.14)",
                    "bucket": "pending",
                    "state": "IN_PROGRESS",
                }
            ],
            None,
            "required checks not all passing",
        ),
        (
            [
                {
                    "name": "test (ubuntu-latest, 3.14)",
                    "bucket": "fail",
                    "state": "FAILURE",
                }
            ],
            None,
            "required checks not all passing",
        ),
        ([], None, "no required checks reported yet"),
        (
            None,
            (1, "no required checks reported on the fix/branch branch"),
            "no required checks reported yet",
        ),
    ],
)
def test_status_event_skips_when_required_checks_not_green(
    required_checks, required_checks_error, expected_log, capsys
):
    pr = _make_pr(21, head_sha="forksha", author="michellewang")
    gh = FakeGh(
        prs={21: pr},
        open_prs=[pr],
        required_checks=required_checks,
        required_checks_error=required_checks_error,
    )
    payload = {
        "context": "pre-commit.ci - pr",
        "state": "success",
        "sha": "forksha",
    }

    assert mod.run(_base_env("status"), payload, runner=gh) == 0
    assert gh.post_calls == []
    assert expected_log in capsys.readouterr().out


def test_workflow_run_fork_fallback_and_bot_review_ignored():
    pr = _make_pr(
        25,
        head_sha="forksha",
        title="[BUG] Wipe temp cache",
        author="forker",
        requested_reviewers=[{"login": "Copilot", "type": "Bot"}],
    )
    gh = FakeGh(
        prs={25: pr},
        open_prs=[pr],
        reviews={
            25: [
                {
                    "user": {"login": "Copilot", "type": "Bot"},
                    "author_association": "NONE",
                },
                {
                    "user": {"login": "forker", "type": "User"},
                    "author_association": "CONTRIBUTOR",
                },
                {
                    "user": {"login": "outsider", "type": "User"},
                    "author_association": "NONE",
                },
            ]
        },
        events={
            25: [
                {
                    "event": "review_request_removed",
                    "requested_reviewer": {"login": "Copilot", "type": "Bot"},
                }
            ]
        },
        statuses=_passing_pre_commit(),
    )
    payload = {
        "repository": {"url": REPO_URL},
        "workflow_run": {
            "id": 9,
            "event": "pull_request",
            "conclusion": "success",
            "head_sha": "forksha",
            "head_branch": "fix/cache",
            "head_repository": {"owner": {"login": "forker"}},
            "pull_requests": [],
        },
    }

    assert mod.run(_base_env("workflow_run"), payload, runner=gh) == 0
    assert len(gh.post_calls) == 1


def test_pull_request_target_ready_for_review_requires_both_checks():
    pr = _make_pr(30, head_sha="sha30", author="michellewang")
    gh = FakeGh(prs={30: pr}, statuses=_passing_pre_commit())
    payload = {"action": "ready_for_review", "pull_request": {"number": 30}}

    assert mod.run(_base_env("pull_request_target"), payload, runner=gh) == 0
    assert gh.post_calls == [
        (
            "repos/nipoppy/nipoppy/pulls/30/requested_reviewers",
            {"reviewers": ["mathdugre"]},
            "ghs_app_token",
        )
    ]

    gh_no_pc = FakeGh(prs={30: pr}, statuses=[])
    assert mod.run(_base_env("pull_request_target"), payload, runner=gh_no_pc) == 0
    assert gh_no_pc.post_calls == []


def test_edited_title_requires_wip_word_boundary():
    pr = _make_pr(31, head_sha="sha31", title="[BUG] Fix gesture", author="mathdugre")
    gh = FakeGh(prs={31: pr}, statuses=_passing_pre_commit())

    payload_non_wip = {
        "action": "edited",
        "changes": {"title": {"from": "[BUG] Fix swipe"}},
        "pull_request": {"number": 31},
    }
    assert mod.run(_base_env("pull_request_target"), payload_non_wip, runner=gh) == 0
    assert gh.post_calls == []

    payload_wip = {
        "action": "edited",
        "changes": {"title": {"from": "[WIP] Fix gesture"}},
        "pull_request": {"number": 31},
    }
    assert mod.run(_base_env("pull_request_target"), payload_wip, runner=gh) == 0
    assert len(gh.post_calls) == 1


@pytest.mark.parametrize(
    ("pr_kwargs", "reviews", "events", "expected_log"),
    [
        ({"draft": True}, [], [], "is a draft"),
        ({"state": "closed"}, [], [], "is not open"),
        ({"title": "[WIP] Still working"}, [], [], "title contains WIP"),
        ({"head_sha": "newer-sha"}, [], [], "does not match trigger SHA"),
        (
            {"requested_reviewers": [{"login": "michellewang", "type": "User"}]},
            [],
            [],
            "already has requested reviewer(s)",
        ),
        (
            {"requested_teams": [{"slug": "maintainers"}]},
            [],
            [],
            "already has requested reviewer(s)",
        ),
        (
            {},
            [
                {
                    "user": {"login": "blackpearl006", "type": "User"},
                    "author_association": "COLLABORATOR",
                }
            ],
            [],
            "already has review(s)",
        ),
        (
            {},
            [],
            [
                {
                    "event": "review_request_removed",
                    "requested_reviewer": {"login": "michellewang", "type": "User"},
                }
            ],
            "previously had a reviewer removed",
        ),
    ],
)
def test_skip_conditions(pr_kwargs, reviews, events, expected_log, capsys):
    pr = _make_pr(40, **pr_kwargs)
    gh = FakeGh(
        prs={40: pr},
        reviews={40: reviews},
        events={40: events},
        statuses=_passing_pre_commit(),
    )
    payload = {
        "repository": {"url": REPO_URL},
        "workflow_run": {
            "id": 1,
            "event": "pull_request",
            "conclusion": "success",
            "head_sha": "abc123",
            "pull_requests": [{"number": 40, "base": {"repo": {"url": REPO_URL}}}],
        },
    }

    assert mod.run(_base_env("workflow_run"), payload, runner=gh) == 0
    assert gh.post_calls == []
    assert expected_log in capsys.readouterr().out


def test_422_emits_warning_without_failing(capsys):
    pr = _make_pr(50, author="mathdugre")
    gh = FakeGh(
        prs={50: pr},
        statuses=_passing_pre_commit(),
        post_errors={50: (1, "gh: Review cannot be requested (HTTP 422)")},
    )
    payload = {
        "repository": {"url": REPO_URL},
        "workflow_run": {
            "id": 1,
            "event": "pull_request",
            "conclusion": "success",
            "head_sha": "abc123",
            "pull_requests": [{"number": 50, "base": {"repo": {"url": REPO_URL}}}],
        },
    }

    assert mod.run(_base_env("workflow_run"), payload, runner=gh) == 0
    assert "::warning::" in capsys.readouterr().out


def test_non_422_error_returns_nonzero_and_continues(capsys):
    pr1 = _make_pr(61, author="mathdugre")
    pr2 = _make_pr(62, author="michellewang")
    gh = FakeGh(
        prs={61: pr1, 62: pr2},
        statuses=_passing_pre_commit(),
        post_errors={61: (1, "gh: Internal Server Error (HTTP 500)")},
    )
    payload = {
        "repository": {"url": REPO_URL},
        "workflow_run": {
            "id": 1,
            "event": "pull_request",
            "conclusion": "success",
            "head_sha": "abc123",
            "pull_requests": [
                {"number": 61, "base": {"repo": {"url": REPO_URL}}},
                {"number": 62, "base": {"repo": {"url": REPO_URL}}},
            ],
        },
    }

    assert mod.run(_base_env("workflow_run"), payload, runner=gh) == 1
    assert "::error::" in capsys.readouterr().err
    assert len(gh.post_calls) == 1
    assert gh.post_calls[0][0].endswith("/62/requested_reviewers")


def test_cross_repo_pr_filtered_and_status_no_match(capsys):
    pr = _make_pr(70, head_sha="forksha", author="forker")
    gh = FakeGh(prs={70: pr}, open_prs=[pr], statuses=_passing_pre_commit())
    payload = {
        "repository": {"url": REPO_URL},
        "workflow_run": {
            "id": 7,
            "event": "pull_request",
            "conclusion": "success",
            "head_sha": "forksha",
            "head_branch": "fix/x",
            "head_repository": {"owner": {"login": "forker"}},
            "pull_requests": [
                {
                    "number": 999,
                    "base": {"repo": {"url": "https://api.github.com/repos/o/r"}},
                }
            ],
        },
    }
    assert mod.run(_base_env("workflow_run"), payload, runner=gh) == 0
    assert gh.post_calls[0][0].endswith("/70/requested_reviewers")

    gh_empty = FakeGh(open_prs=[pr])
    assert (
        mod.run(
            _base_env("status"),
            {"context": "pre-commit.ci - pr", "state": "success", "sha": "other"},
            runner=gh_empty,
        )
        == 0
    )
    assert gh_empty.post_calls == []
    assert "No matching open pull requests" in capsys.readouterr().out


@pytest.mark.parametrize("bad_count", ["0", "-1", "1.5", "1abc", ""])
def test_invalid_config_and_missing_tokens(bad_count, capsys):
    payload = {"context": "pre-commit.ci - pr", "state": "success", "sha": "abc"}
    assert mod.run(_base_env("status", NUMBER_OF_REVIEWERS=bad_count), payload) == 1
    assert "::error::" in capsys.readouterr().err

    assert mod.run(_base_env("status", GITHUB_TOKEN=""), payload) == 1
    assert mod.run(_base_env("status", APP_TOKEN=""), payload) == 1
    assert (
        mod._sanitize_annotation("100%\r\n::error::spoof")
        == "100%25%0D%0A::error::spoof"
    )


def test_build_docs_workflow_run_and_failure_conclusion_assign():
    pr = _make_pr(80, author="mathdugre")
    checks = [
        *_passing_required_checks(),
        {"name": "build-docs", "bucket": "skipping", "state": "SKIPPED"},
    ]
    rules = [
        {
            "type": "required_status_checks",
            "parameters": {
                "required_status_checks": [
                    {"context": "test (ubuntu-latest, 3.11)"},
                    {"context": "test (ubuntu-latest, 3.14)"},
                    {"context": "build-docs"},
                ]
            },
        }
    ]
    gh = FakeGh(
        prs={80: pr},
        required_checks=checks,
        required_rules=rules,
        statuses=_passing_pre_commit(),
    )
    payload = {
        "repository": {"url": REPO_URL},
        "workflow_run": {
            "id": 80,
            "path": ".github/workflows/build_docs.yml",
            "event": "pull_request",
            "conclusion": "failure",
            "head_sha": "abc123",
            "pull_requests": [{"number": 80, "base": {"repo": {"url": REPO_URL}}}],
        },
    }
    assert mod.run(_base_env("workflow_run"), payload, runner=gh) == 0
    assert len(gh.post_calls) == 1


def test_missing_unreported_required_check_blocks_assignment(capsys):
    pr = _make_pr(81, author="mathdugre")
    rules = [
        {
            "type": "required_status_checks",
            "parameters": {
                "required_status_checks": [
                    {"context": "test (ubuntu-latest, 3.11)"},
                    {"context": "test (ubuntu-latest, 3.14)"},
                    {"context": "build-docs"},
                ]
            },
        }
    ]
    gh = FakeGh(
        prs={81: pr},
        required_checks=_passing_required_checks(),
        required_rules=rules,
        statuses=_passing_pre_commit(),
    )
    payload = {"action": "ready_for_review", "pull_request": {"number": 81}}
    assert mod.run(_base_env("pull_request_target"), payload, runner=gh) == 0
    assert gh.post_calls == []
    assert "missing required check(s) (build-docs)" in capsys.readouterr().out


def test_cancel_bucket_blocks_and_checks_api_error_fails(capsys):
    pr = _make_pr(82, author="mathdugre")
    gh_cancel = FakeGh(
        prs={82: pr},
        required_checks=[
            {
                "name": "test (ubuntu-latest, 3.14)",
                "bucket": "cancel",
                "state": "CANCELLED",
            }
        ],
        statuses=_passing_pre_commit(),
    )
    payload = {"action": "ready_for_review", "pull_request": {"number": 82}}
    assert mod.run(_base_env("pull_request_target"), payload, runner=gh_cancel) == 0
    assert gh_cancel.post_calls == []
    assert "required checks not all passing" in capsys.readouterr().out

    gh_err = FakeGh(
        prs={82: pr},
        required_checks_error=(1, "gh: GraphQL error (HTTP 502)"),
        statuses=_passing_pre_commit(),
    )
    assert mod.run(_base_env("pull_request_target"), payload, runner=gh_err) == 1
    assert "::error::" in capsys.readouterr().err


def test_head_sha_change_mid_flight_skips(capsys):
    pr = _make_pr(83, head_sha="sha_old", author="mathdugre")
    refreshed = _make_pr(83, head_sha="sha_new", author="mathdugre")
    gh = FakeGh(
        prs={83: pr},
        pr_refreshes={83: refreshed},
        statuses=_passing_pre_commit(),
    )
    payload = {"action": "ready_for_review", "pull_request": {"number": 83}}
    assert mod.run(_base_env("pull_request_target"), payload, runner=gh) == 0
    assert gh.post_calls == []
    assert "head SHA changed during check lookup" in capsys.readouterr().out


def test_resolve_error_and_malformed_json_and_multipage_slurp(capsys):
    gh_resolve_err = FakeGh(resolve_error=(1, "gh: Bad Gateway (HTTP 502)"))
    assert (
        mod.run(
            _base_env("status"),
            {"context": "pre-commit.ci - pr", "state": "success", "sha": "abc"},
            runner=gh_resolve_err,
        )
        == 1
    )
    assert "::error::" in capsys.readouterr().err

    def bad_json_runner(args, *, token, input_data=None):
        return subprocess.CompletedProcess(["gh", *args], 0, stdout="{bad", stderr="")

    with pytest.raises(mod.GhError, match="Invalid JSON"):
        mod.gh_json(bad_json_runner, ["api", "repos/a/b"], token="t")

    def multipage_runner(args, *, token, input_data=None):
        if "status" in args[-1]:
            body = [
                {"statuses": [{"context": "a"}]},
                {"statuses": None},
                {"statuses": [{"context": "b"}]},
            ]
        else:
            body = [[{"number": 1}], [{"number": 2}]]
        return subprocess.CompletedProcess(
            ["gh", *args], 0, stdout=json.dumps(body), stderr=""
        )

    assert mod.gh_paginate(multipage_runner, "repos/a/b/pulls", token="t") == [
        {"number": 1},
        {"number": 2},
    ]
    assert mod.gh_paginate(
        multipage_runner, "repos/a/b/commits/x/status", token="t", items_key="statuses"
    ) == [{"context": "a"}, {"context": "b"}]
