"""Unit tests for .github/scripts/auto_assign_reviewer.py."""

from __future__ import annotations

import importlib.util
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


class FakeClient:
    """In-memory stub implementing the subset of GitHubClient used in tests."""

    def __init__(
        self,
        *,
        prs: dict[int, dict[str, Any]] | None = None,
        open_prs: list[dict[str, Any]] | None = None,
        reviews: dict[int, list[dict[str, Any]]] | None = None,
        events: dict[int, list[dict[str, Any]]] | None = None,
        workflow_runs: list[dict[str, Any]] | None = None,
        statuses: list[dict[str, Any]] | None = None,
        post_error: Exception | None = None,
    ) -> None:
        self.prs = prs or {}
        self.open_prs = open_prs or []
        self.reviews = reviews or {}
        self.events = events or {}
        self.workflow_runs = workflow_runs or []
        self.statuses = statuses or []
        self.post_error = post_error
        self.post_calls: list[tuple[str, dict[str, Any]]] = []
        self.get_calls: list[tuple[str, dict[str, Any] | None]] = []

    def get_json(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        """Return stubbed JSON for a GET request."""
        self.get_calls.append((path, params))
        if path.startswith("/repos/nipoppy/nipoppy/pulls/"):
            pr_number = int(path.rsplit("/", 1)[-1])
            return self.prs[pr_number]
        raise AssertionError(f"Unexpected get_json path: {path}")

    def post_json(self, path: str, payload: dict[str, Any]) -> Any:
        """Record a stubbed POST request or raise configured error."""
        if self.post_error is not None:
            raise self.post_error
        self.post_calls.append((path, payload))
        return {}

    def paginate(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        items_key: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return stubbed items for a paginated endpoint."""
        self.get_calls.append((path, params))
        if path == "/repos/nipoppy/nipoppy/pulls":
            return list(self.open_prs)
        if path.endswith("/reviews"):
            pr_number = int(path.split("/")[-2])
            return list(self.reviews.get(pr_number, []))
        if path.endswith("/events"):
            pr_number = int(path.split("/")[-2])
            return list(self.events.get(pr_number, []))
        if path.endswith("/runs") and items_key == "workflow_runs":
            return list(self.workflow_runs)
        if path.endswith("/status") and items_key == "statuses":
            return list(self.statuses)
        raise AssertionError(f"Unexpected paginate path: {path}")


def _base_env(event_name: str, **overrides: str) -> dict[str, str]:
    env = {
        "GITHUB_REPOSITORY": "nipoppy/nipoppy",
        "GITHUB_EVENT_NAME": event_name,
        "REVIEWERS": "michellewang,mathdugre",
        "NUMBER_OF_REVIEWERS": "1",
        "TEST_WORKFLOW_FILE": "run_tests.yml",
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
        "user": {"login": author},
        "requested_reviewers": requested_reviewers or [],
        "requested_teams": requested_teams or [],
    }


def _passing_pre_commit() -> list[dict[str, Any]]:
    return [{"context": "pre-commit.ci - pr", "state": "success"}]


def _passing_run(run_id: int = 100) -> list[dict[str, Any]]:
    return [{"id": run_id, "status": "completed", "conclusion": "success"}]


def test_workflow_run_same_repo_assigns_when_pre_commit_passed():
    pr = _make_pr(10, author="mathdugre")
    read_client = FakeClient(prs={10: pr}, statuses=_passing_pre_commit())
    write_client = FakeClient()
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

    rc = mod.run(
        _base_env("workflow_run"),
        payload,
        read_client=read_client,
        write_client=write_client,
    )
    assert rc == 0
    assert write_client.post_calls == [
        (
            "/repos/nipoppy/nipoppy/pulls/10/requested_reviewers",
            {"reviewers": ["michellewang"]},
        )
    ]


@pytest.mark.parametrize(
    "statuses",
    [
        [],
        [{"context": "pre-commit.ci - pr", "state": "pending"}],
        [{"context": "pre-commit.ci - pr", "state": "failure"}],
        [{"context": "docs/readthedocs.org:nipoppy", "state": "success"}],
    ],
)
def test_workflow_run_skips_when_pre_commit_not_passed(statuses):
    pr = _make_pr(10, author="mathdugre")
    read_client = FakeClient(prs={10: pr}, statuses=statuses)
    write_client = FakeClient()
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

    rc = mod.run(
        _base_env("workflow_run"),
        payload,
        read_client=read_client,
        write_client=write_client,
    )
    assert rc == 0
    assert write_client.post_calls == []


def test_status_event_assigns_fork_pr_when_tests_passed():
    pr = _make_pr(20, head_sha="forksha", author="external-contributor")
    read_client = FakeClient(
        prs={20: pr},
        open_prs=[pr],
        workflow_runs=[
            {"id": 10, "status": "completed", "conclusion": "failure"},
            {"id": 12, "status": "completed", "conclusion": "success"},
        ],
    )
    write_client = FakeClient()
    payload = {
        "context": "pre-commit.ci - pr",
        "state": "success",
        "sha": "forksha",
    }

    rc = mod.run(
        _base_env("status"),
        payload,
        read_client=read_client,
        write_client=write_client,
    )
    assert rc == 0
    assert len(write_client.post_calls) == 1
    path, body = write_client.post_calls[0]
    assert path == "/repos/nipoppy/nipoppy/pulls/20/requested_reviewers"
    assert len(body["reviewers"]) == 1
    assert body["reviewers"][0] in {"michellewang", "mathdugre"}


def test_status_event_skips_when_tests_still_running():
    pr = _make_pr(21, head_sha="forksha", author="michellewang")
    read_client = FakeClient(
        prs={21: pr},
        open_prs=[pr],
        workflow_runs=[{"id": 50, "status": "in_progress", "conclusion": None}],
    )
    write_client = FakeClient()
    payload = {
        "context": "pre-commit.ci - pr",
        "state": "success",
        "sha": "forksha",
    }

    rc = mod.run(
        _base_env("status"),
        payload,
        read_client=read_client,
        write_client=write_client,
    )
    assert rc == 0
    assert write_client.post_calls == []


def test_workflow_run_fork_fallback_and_bot_review_ignored():
    pr = _make_pr(
        25,
        head_sha="forksha",
        title="[BUG] Wipe temp cache",
        author="forker",
        requested_reviewers=[{"login": "Copilot", "type": "Bot"}],
    )
    read_client = FakeClient(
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
    write_client = FakeClient()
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

    rc = mod.run(
        _base_env("workflow_run"),
        payload,
        read_client=read_client,
        write_client=write_client,
    )
    assert rc == 0
    assert len(write_client.post_calls) == 1


def test_pull_request_target_ready_for_review_requires_both_checks():
    pr = _make_pr(30, head_sha="sha30", author="michellewang")
    read_client = FakeClient(
        prs={30: pr},
        workflow_runs=_passing_run(),
        statuses=_passing_pre_commit(),
    )
    write_client = FakeClient()
    payload = {"action": "ready_for_review", "pull_request": {"number": 30}}

    rc = mod.run(
        _base_env("pull_request_target"),
        payload,
        read_client=read_client,
        write_client=write_client,
    )
    assert rc == 0
    assert write_client.post_calls == [
        (
            "/repos/nipoppy/nipoppy/pulls/30/requested_reviewers",
            {"reviewers": ["mathdugre"]},
        )
    ]

    # Missing pre-commit.ci blocks assignment even if tests pass
    read_client_no_pc = FakeClient(
        prs={30: pr}, workflow_runs=_passing_run(), statuses=[]
    )
    write_client_no_pc = FakeClient()
    rc = mod.run(
        _base_env("pull_request_target"),
        payload,
        read_client=read_client_no_pc,
        write_client=write_client_no_pc,
    )
    assert rc == 0
    assert write_client_no_pc.post_calls == []


def test_edited_title_requires_wip_word_boundary():
    pr = _make_pr(31, head_sha="sha31", title="[BUG] Fix gesture", author="mathdugre")
    read_client = FakeClient(
        prs={31: pr},
        workflow_runs=_passing_run(),
        statuses=_passing_pre_commit(),
    )
    write_client = FakeClient()

    # "swipe" contains "wip" as substring, must not trigger
    payload_non_wip = {
        "action": "edited",
        "changes": {"title": {"from": "[BUG] Fix swipe"}},
        "pull_request": {"number": 31},
    }
    assert (
        mod.run(
            _base_env("pull_request_target"),
            payload_non_wip,
            read_client=read_client,
            write_client=write_client,
        )
        == 0
    )
    assert write_client.post_calls == []

    # "[WIP]" removed must trigger
    payload_wip = {
        "action": "edited",
        "changes": {"title": {"from": "[WIP] Fix gesture"}},
        "pull_request": {"number": 31},
    }
    assert (
        mod.run(
            _base_env("pull_request_target"),
            payload_wip,
            read_client=read_client,
            write_client=write_client,
        )
        == 0
    )
    assert len(write_client.post_calls) == 1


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
                    "requested_reviewer": {
                        "login": "michellewang",
                        "type": "User",
                    },
                }
            ],
            "previously had a reviewer removed",
        ),
    ],
)
def test_skip_conditions(pr_kwargs, reviews, events, expected_log, capsys):
    pr = _make_pr(40, **pr_kwargs)
    read_client = FakeClient(
        prs={40: pr},
        reviews={40: reviews},
        events={40: events},
        statuses=_passing_pre_commit(),
    )
    write_client = FakeClient()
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

    rc = mod.run(
        _base_env("workflow_run"),
        payload,
        read_client=read_client,
        write_client=write_client,
    )
    assert rc == 0
    assert write_client.post_calls == []
    assert expected_log in capsys.readouterr().out


def test_422_emits_warning_without_failing(capsys):
    pr = _make_pr(50, author="mathdugre")
    read_client = FakeClient(prs={50: pr}, statuses=_passing_pre_commit())
    write_client = FakeClient(
        post_error=mod.GitHubAPIError(422, "Cannot request non-collaborator")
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

    rc = mod.run(
        _base_env("workflow_run"),
        payload,
        read_client=read_client,
        write_client=write_client,
    )
    assert rc == 0
    assert "::warning::" in capsys.readouterr().out


@pytest.mark.parametrize("bad_count", ["0", "-1", "1.5", "1abc", ""])
def test_invalid_number_of_reviewers_returns_error(bad_count, capsys):
    rc = mod.run(
        _base_env("status", NUMBER_OF_REVIEWERS=bad_count),
        {"context": "pre-commit.ci - pr", "state": "success", "sha": "abc"},
        read_client=FakeClient(),
        write_client=FakeClient(),
    )
    assert rc == 1
    assert "::error::" in capsys.readouterr().err


def test_github_client_rejects_cross_origin_url():
    client = mod.GitHubClient("secret-token")
    with pytest.raises(ValueError, match="untrusted URL"):
        client.request("GET", "https://evil.example.com/repos/nipoppy/nipoppy")


def test_github_client_pagination(monkeypatch):
    base = "https://api.github.com/repos/nipoppy/nipoppy/pulls?per_page=100&state=open"
    page2 = f"{base}&page=2"
    pages = {
        base: (
            [{"number": 1}],
            {"link": f'<{page2}>; rel="next", <{page2}>; rel="last"'},
        ),
        page2: ([{"number": 2}], {"link": f'<{base}>; rel="prev"'}),
    }

    client = mod.GitHubClient("token")
    monkeypatch.setattr(client, "request", lambda method, url, **kw: pages[url])
    result = client.paginate("/repos/nipoppy/nipoppy/pulls", params={"state": "open"})
    assert result == [{"number": 1}, {"number": 2}]


def test_github_client_request_success_and_http_error(monkeypatch):
    import io
    import json
    import urllib.error

    captured_req = {}

    class DummyResp:
        headers = {"X-Test": "1"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps({"ok": True}).encode("utf-8")

    def fake_urlopen(req, timeout=30):
        captured_req["req"] = req
        return DummyResp()

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
    client = mod.GitHubClient("tok123", api_url="https://API.GITHUB.COM")
    data, headers = client.request("GET", "https://api.github.com/repos/a/b")
    assert data == {"ok": True}
    assert headers == {"x-test": "1"}
    assert "Authorization" not in captured_req["req"].headers
    assert captured_req["req"].unredirected_hdrs["Authorization"] == "Bearer tok123"

    def fake_http_error(req, timeout=30):
        raise urllib.error.HTTPError(
            req.full_url,
            422,
            "Unprocessable Entity",
            {},
            io.BytesIO(b'{"message": "Review cannot be requested"}'),
        )

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_http_error)
    with pytest.raises(mod.GitHubAPIError, match="Review cannot be requested") as exc:
        client.request("POST", "https://api.github.com/repos/a/b", json_body={})
    assert exc.value.status == 422


def test_non_422_error_returns_nonzero_and_continues(capsys):
    pr1 = _make_pr(61, author="mathdugre")
    pr2 = _make_pr(62, author="michellewang")
    read_client = FakeClient(prs={61: pr1, 62: pr2}, statuses=_passing_pre_commit())

    class FlakyWriteClient(FakeClient):
        def post_json(self, path: str, payload: dict[str, Any]) -> Any:
            if "/61/" in path:
                raise mod.GitHubAPIError(500, "Internal error")
            return super().post_json(path, payload)

    write_client = FlakyWriteClient()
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

    rc = mod.run(
        _base_env("workflow_run"),
        payload,
        read_client=read_client,
        write_client=write_client,
    )
    assert rc == 1
    assert "::error::" in capsys.readouterr().err
    assert len(write_client.post_calls) == 1
    assert write_client.post_calls[0][0].endswith("/62/requested_reviewers")


def test_cross_repo_pr_filtered_and_status_no_match(capsys):
    pr = _make_pr(70, head_sha="forksha", author="forker")
    read_client = FakeClient(
        prs={70: pr}, open_prs=[pr], statuses=_passing_pre_commit()
    )
    write_client = FakeClient()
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
    assert (
        mod.run(
            _base_env("workflow_run"),
            payload,
            read_client=read_client,
            write_client=write_client,
        )
        == 0
    )
    assert write_client.post_calls[0][0].endswith("/70/requested_reviewers")

    # status event with no matching open PR
    read_client_empty = FakeClient(open_prs=[pr])
    write_client_empty = FakeClient()
    assert (
        mod.run(
            _base_env("status"),
            {"context": "pre-commit.ci - pr", "state": "success", "sha": "other"},
            read_client=read_client_empty,
            write_client=write_client_empty,
        )
        == 0
    )
    assert write_client_empty.post_calls == []
    assert "No matching open pull requests" in capsys.readouterr().out


def test_ready_for_review_skips_when_tests_missing_and_missing_tokens(capsys):
    pr = _make_pr(80, head_sha="sha80", author="michellewang")
    read_client = FakeClient(
        prs={80: pr}, workflow_runs=[], statuses=_passing_pre_commit()
    )
    write_client = FakeClient()
    rc = mod.run(
        _base_env("pull_request_target"),
        {"action": "ready_for_review", "pull_request": {"number": 80}},
        read_client=read_client,
        write_client=write_client,
    )
    assert rc == 0
    assert write_client.post_calls == []
    assert 'No "run_tests.yml" pull_request run found' in capsys.readouterr().out

    # Missing tokens
    assert (
        mod.run(
            _base_env("status"),
            {"context": "pre-commit.ci - pr", "state": "success", "sha": "x"},
        )
        == 1
    )
    assert (
        mod.run(
            _base_env("status", GITHUB_TOKEN="t"),
            {"context": "pre-commit.ci - pr", "state": "success", "sha": "x"},
        )
        == 1
    )

    # Annotation sanitization
    assert (
        mod._sanitize_annotation("100%\r\n::error::spoof")
        == "100%25%0D%0A::error::spoof"
    )
