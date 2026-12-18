"""Tests for .github/scripts/validate_pr.py."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / ".github" / "scripts" / "validate_pr.py"
LABELER_PATH = REPO_ROOT / ".github" / "labeler.yml"
CONTRIBUTING_PATH = REPO_ROOT / "docs" / "source" / "other" / "contributing.md"


def _load_validate_pr_module():
    spec = importlib.util.spec_from_file_location("validate_pr", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


validate_pr = _load_validate_pr_module()

EXPECTED_PREFIXES = {
    "BUG",
    "DEP",
    "DOC",
    "ENH",
    "FIX",
    "MAINT",
    "MNT",
    "REL",
    "STY",
    "TST",
    "TYP",
}


def _mock_gh_response(mocker, stdout: str, returncode: int = 0, stderr: str = ""):
    completed = subprocess.CompletedProcess(
        args=["gh"], returncode=returncode, stdout=stdout, stderr=stderr
    )
    return mocker.patch.object(validate_pr.subprocess, "run", return_value=completed)


def test_loads_repo_labeler_prefixes():
    prefixes = validate_pr.load_allowed_prefixes(LABELER_PATH)
    assert prefixes == EXPECTED_PREFIXES


def test_contributing_guide_documents_all_labeler_prefixes():
    prefixes = validate_pr.load_allowed_prefixes(LABELER_PATH)
    contributing_text = CONTRIBUTING_PATH.read_text(encoding="utf-8")
    missing = [
        f"[{prefix}]"
        for prefix in sorted(prefixes)
        if f"`[{prefix}]`" not in contributing_text
    ]
    assert not missing, f"Missing prefixes in contributing.md: {missing}"


def test_ignores_yaml_comments_and_supports_single_quotes(tmp_path):
    labeler_file = tmp_path / "labeler.yml"
    labeler_file.write_text(
        "# \\[IGNORED\\]\n"
        '"Bug": "(\\\\[BUG\\\\]|\\\\[FIX\\\\])"  # \\[ALSO_IGNORED\\]\n'
        "'Enhancement': '\\[ENH\\]'\n",
        encoding="utf-8",
    )
    assert validate_pr.load_allowed_prefixes(labeler_file) == {"BUG", "FIX", "ENH"}


def test_raises_on_empty_labeler(tmp_path):
    labeler_file = tmp_path / "labeler.yml"
    labeler_file.write_text("# No regexes here\n", encoding="utf-8")
    with pytest.raises(ValueError, match="No allowed PR title prefixes found"):
        validate_pr.load_allowed_prefixes(labeler_file)


@pytest.mark.parametrize("prefix", sorted(EXPECTED_PREFIXES))
def test_valid_single_prefix(prefix):
    title = f"[{prefix}] Descriptive PR title"
    assert validate_pr.validate_pr_title(title, EXPECTED_PREFIXES) == []


@pytest.mark.parametrize(
    "title",
    [
        "[BUG][DOC] Freeze uv.lock during docs builds",
        "[BUG] [DOC] Freeze uv.lock during docs builds",
        "[MAINT] Update pysqa[sge] requirement from <1.2 to <1.3",
        "[ENH] Add `--flag` option",
        "[ENH] Reject [WIP] prefix in PR titles",
    ],
)
def test_valid_compound_and_special_titles(title):
    assert validate_pr.validate_pr_title(title, EXPECTED_PREFIXES) == []


@pytest.mark.parametrize(
    "title",
    [
        "[WIP] Work in progress",
        "[wip] Work in progress",
        "[WIP][ENH] Work in progress",
        "[ENH][WIP] Work in progress",
        "[ENH] [WIP] Work in progress",
    ],
)
def test_rejects_wip_titles(title):
    errors = validate_pr.validate_pr_title(title, EXPECTED_PREFIXES)
    assert any("[WIP]" in err for err in errors)


@pytest.mark.parametrize(
    "title",
    [
        "",
        "   ",
        "Fix bug without prefix",
        " [ENH] Leading space",
        "[] Empty brackets",
    ],
)
def test_rejects_missing_prefix(title):
    errors = validate_pr.validate_pr_title(title, EXPECTED_PREFIXES)
    assert any("must start with an allowed bracketed prefix" in err for err in errors)


@pytest.mark.parametrize(
    "title",
    [
        "[API] Breaking change",
        "[BENCH] Add benchmark",
        "[BLD] Update build",
        "[CI] Update workflow",
        "[DEV] Update dev tool",
        "[NEP] Proposal",
        "[REV] Revert commit",
        "[TEST] Add test",
        "[enh] Lowercase prefix",
        "[BUG][TEST] Compound with invalid prefix",
        "[BUG] [TEST] Spaced compound with invalid prefix",
    ],
)
def test_rejects_unsupported_prefix(title):
    errors = validate_pr.validate_pr_title(title, EXPECTED_PREFIXES)
    assert any("unsupported prefix" in err for err in errors)


@pytest.mark.parametrize(
    "title",
    [
        "[ENH]Missing space",
        "[BUG][DOC]Missing space",
    ],
)
def test_rejects_missing_space_after_prefix(title):
    errors = validate_pr.validate_pr_title(title, EXPECTED_PREFIXES)
    assert any("separated from the description by a space" in err for err in errors)


@pytest.mark.parametrize(
    "title",
    [
        "[ENH]",
        "[ENH]   ",
        "[BUG][DOC]",
        "[BUG] [DOC]",
        "[BUG] [DOC]   ",
    ],
)
def test_rejects_missing_description(title):
    errors = validate_pr.validate_pr_title(title, EXPECTED_PREFIXES)
    assert any("non-empty description" in err for err in errors)


def test_passes_when_closing_issue_present(mocker, capsys):
    payload = {
        "data": {
            "repository": {
                "pullRequest": {
                    "closingIssuesReferences": {
                        "totalCount": 1,
                        "nodes": [
                            {
                                "number": 1333,
                                "url": "https://github.com/nipoppy/nipoppy/issues/1333",
                            }
                        ],
                    }
                }
            }
        }
    }
    mock_run = _mock_gh_response(mocker, json.dumps(payload))
    mock_sleep = mocker.patch.object(validate_pr.time, "sleep")

    exit_code = validate_pr.run_linked_issue_check("nipoppy/nipoppy", 1334)
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "#1333" in out
    mock_run.assert_called_once()
    mock_sleep.assert_not_called()

    cmd = mock_run.call_args.args[0]
    assert ["-F", "number=1334"] == cmd[cmd.index("-F") : cmd.index("-F") + 2]


def test_passes_when_total_count_positive_with_empty_nodes(mocker, capsys):
    payload = {
        "data": {
            "repository": {
                "pullRequest": {
                    "closingIssuesReferences": {
                        "totalCount": 1,
                        "nodes": [None],
                    }
                }
            }
        }
    }
    _mock_gh_response(mocker, json.dumps(payload))
    assert (
        validate_pr.run_linked_issue_check(
            "nipoppy/nipoppy", 1334, attempts=1, retry_delay=0
        )
        == 0
    )
    assert "Found 1 linked closing issue(s)." in capsys.readouterr().out


def test_retries_when_closing_issue_appears_on_second_attempt(mocker, capsys):
    empty_payload = {
        "data": {
            "repository": {
                "pullRequest": {
                    "closingIssuesReferences": {"totalCount": 0, "nodes": []}
                }
            }
        }
    }
    found_payload = {
        "data": {
            "repository": {
                "pullRequest": {
                    "closingIssuesReferences": {
                        "totalCount": 1,
                        "nodes": [
                            {
                                "number": 1333,
                                "url": "https://github.com/nipoppy/nipoppy/issues/1333",
                            }
                        ],
                    }
                }
            }
        }
    }
    mock_run = mocker.patch.object(
        validate_pr.subprocess,
        "run",
        side_effect=[
            subprocess.CompletedProcess(
                args=["gh"], returncode=0, stdout=json.dumps(empty_payload), stderr=""
            ),
            subprocess.CompletedProcess(
                args=["gh"], returncode=0, stdout=json.dumps(found_payload), stderr=""
            ),
        ],
    )
    mock_sleep = mocker.patch.object(validate_pr.time, "sleep")

    exit_code = validate_pr.run_linked_issue_check(
        "nipoppy/nipoppy", 1334, attempts=3, retry_delay=2.0
    )
    assert exit_code == 0
    assert mock_run.call_count == 2
    mock_sleep.assert_called_once_with(2.0)
    out = capsys.readouterr().out
    assert "retrying in 2s" in out
    assert "#1333" in out


def test_fails_when_no_closing_issue_after_retries(mocker, capsys):
    payload = {
        "data": {
            "repository": {
                "pullRequest": {
                    "closingIssuesReferences": {
                        "totalCount": 0,
                        "nodes": [],
                    }
                }
            }
        }
    }
    mock_run = _mock_gh_response(mocker, json.dumps(payload))
    mock_sleep = mocker.patch.object(validate_pr.time, "sleep")

    assert (
        validate_pr.run_linked_issue_check(
            "nipoppy/nipoppy", 1334, attempts=3, retry_delay=1.5
        )
        == 1
    )
    assert mock_run.call_count == 3
    assert mock_sleep.call_count == 2
    assert "must link to at least one issue to close" in capsys.readouterr().out


def test_fails_on_gh_error(mocker, capsys):
    _mock_gh_response(mocker, "", returncode=1, stderr="auth failed")
    assert validate_pr.run_linked_issue_check("nipoppy/nipoppy", 1334) == 1
    assert "auth failed" in capsys.readouterr().out


def test_fails_on_invalid_json_output(mocker, capsys):
    _mock_gh_response(mocker, "not-json")
    assert validate_pr.run_linked_issue_check("nipoppy/nipoppy", 1334) == 1
    assert "::error::" in capsys.readouterr().out


def test_fails_on_subprocess_timeout(mocker, capsys):
    mocker.patch.object(
        validate_pr.subprocess,
        "run",
        side_effect=subprocess.TimeoutExpired(cmd=["gh"], timeout=30),
    )
    assert validate_pr.run_linked_issue_check("nipoppy/nipoppy", 1334) == 1
    assert "::error::" in capsys.readouterr().out


def test_fails_on_missing_gh_binary(mocker, capsys):
    mocker.patch.object(
        validate_pr.subprocess,
        "run",
        side_effect=FileNotFoundError("No such file or directory: 'gh'"),
    )
    assert validate_pr.run_linked_issue_check("nipoppy/nipoppy", 1334) == 1
    assert "::error::" in capsys.readouterr().out


def test_fails_on_graphql_errors(mocker, capsys):
    payload = {"errors": [{"message": "Something went wrong"}]}
    _mock_gh_response(mocker, json.dumps(payload))
    assert validate_pr.run_linked_issue_check("nipoppy/nipoppy", 1334) == 1
    assert "Something went wrong" in capsys.readouterr().out


def test_fails_when_repository_is_null(mocker, capsys):
    payload = {"data": {"repository": None}}
    _mock_gh_response(mocker, json.dumps(payload))
    assert validate_pr.run_linked_issue_check("nipoppy/nipoppy", 1334) == 1
    assert "not found" in capsys.readouterr().out


def test_fails_when_pr_not_found(mocker, capsys):
    payload = {"data": {"repository": {"pullRequest": None}}}
    _mock_gh_response(mocker, json.dumps(payload))
    assert validate_pr.run_linked_issue_check("nipoppy/nipoppy", 999999) == 1
    assert "not found" in capsys.readouterr().out


@pytest.mark.parametrize("repo", [None, "", "invalid", "/nipoppy", "nipoppy/", "a/b/c"])
def test_fails_on_invalid_repo(repo):
    assert validate_pr.run_linked_issue_check(repo, 1334) == 1


@pytest.mark.parametrize("pr_number", [None, "", "   ", "abc", 0, -1, True])
def test_fails_on_invalid_pr_number(pr_number):
    assert validate_pr.run_linked_issue_check("nipoppy/nipoppy", pr_number) == 1


def test_title_cli_reads_env_and_ignores_malformed_pr_number(monkeypatch, capsys):
    monkeypatch.setenv("PR_TITLE", "[ENH] Automate checklist")
    monkeypatch.setenv("PR_NUMBER", "not-an-int")
    exit_code = validate_pr.main(["title", "--labeler-config", str(LABELER_PATH)])
    assert exit_code == 0
    assert "PR title is valid" in capsys.readouterr().out


def test_title_cli_missing_title_fails(monkeypatch, capsys):
    monkeypatch.delenv("PR_TITLE", raising=False)
    exit_code = validate_pr.main(["title", "--labeler-config", str(LABELER_PATH)])
    assert exit_code == 1
    assert "PR_TITLE" in capsys.readouterr().out


def test_linked_issue_cli_handles_malformed_pr_number_env(monkeypatch, capsys):
    monkeypatch.setenv("REPO", "nipoppy/nipoppy")
    monkeypatch.setenv("PR_NUMBER", "abc")
    exit_code = validate_pr.main(["linked-issue"])
    assert exit_code == 1
    assert "positive integer" in capsys.readouterr().out


def test_linked_issue_cli_reads_env(monkeypatch, mocker):
    monkeypatch.setenv("REPO", "nipoppy/nipoppy")
    monkeypatch.setenv("PR_NUMBER", "1332")
    payload = {
        "data": {
            "repository": {
                "pullRequest": {
                    "closingIssuesReferences": {
                        "totalCount": 1,
                        "nodes": [{"number": 1331, "url": "https://example.com/1331"}],
                    }
                }
            }
        }
    }
    _mock_gh_response(mocker, json.dumps(payload))
    assert validate_pr.main(["linked-issue"]) == 0
