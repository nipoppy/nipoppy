"""Tests for the BaseWorkflow class."""

import logging
import subprocess
import sys
from pathlib import Path

import pytest
import pytest_mock
from pydantic import ValidationError

from nipoppy.env import BUG_REPORT_URL, DISCORD_URL
from nipoppy.exceptions import NipoppyError, ReturnCode
from nipoppy.workflows.base import (
    BaseWorkflow,
    LogPrefix,
    _log_command,
    _run_command,
)
from nipoppy.zenodo_api import ZenodoAPIError


@pytest.fixture()
def workflow():
    class DummyWorkflow(BaseWorkflow):
        def run_main(self):
            pass

    workflow = DummyWorkflow(name="my_workflow")

    return workflow


def test_abstract_class():
    with pytest.raises(TypeError, match="Can't instantiate abstract class"):
        BaseWorkflow(None, None)


def test_init(workflow: BaseWorkflow):
    assert workflow.name == "my_workflow"
    assert workflow.return_code is None


@pytest.mark.parametrize("command", ["echo x", "echo y"])
@pytest.mark.no_xdist
def test_log_command(command, caplog: pytest.LogCaptureFixture):
    _log_command(command)
    assert caplog.records
    record = caplog.records[-1]
    assert record.levelno == logging.INFO
    assert record.message.startswith(LogPrefix.RUN)
    assert command in record.message


class TestRun:
    class MyCustomException(NipoppyError):
        """Custom exception with its own return code and default hint."""

        code = 999
        default_hint = "This is a default hint."

    def test_run(self, workflow: BaseWorkflow):
        """Test that run() completes without error."""
        assert workflow.run() is None

    def test_run_resets_return_code(
        self, workflow: BaseWorkflow, mocker: pytest_mock.MockerFixture
    ):
        """Test that return code of a failed run does not carry over to the next."""
        mocker.patch.object(workflow, "run_main", side_effect=self.MyCustomException)
        with pytest.raises(self.MyCustomException):
            workflow.run()
        assert workflow.return_code == self.MyCustomException.code

        mocker.patch.object(workflow, "run_main", side_effect=None)
        workflow.run()
        assert workflow.return_code == ReturnCode.SUCCESS

    @pytest.mark.parametrize(
        "exception,return_code",
        [
            (NipoppyError(), NipoppyError.code),
            (ZenodoAPIError(), ReturnCode.KNOWN_FAILURE),
            (MyCustomException(), MyCustomException.code),
            (ValidationError("Error title", []), ReturnCode.INVALID_CONFIG),
        ],
    )
    def test_handle_known_exception(
        self,
        workflow: BaseWorkflow,
        mocker: pytest_mock.MockerFixture,
        exception: Exception,
        return_code: int,
    ):
        """Test that run() handles exceptions correctly.

        Known exceptions should set the workflow return code to the exception's code.
        """
        mocker.patch.object(workflow, "run_main", side_effect=exception)
        with pytest.raises(type(exception)):
            workflow.run()

        assert workflow.return_code == return_code

    @pytest.mark.parametrize(
        "exception,expected_hint",
        [
            (NipoppyError(hint=""), ""),
            (NipoppyError(hint="This is a hint."), "This is a hint."),
            (MyCustomException(), MyCustomException.default_hint),
            (MyCustomException(hint="Custom hint."), "Custom hint."),
            (
                ValidationError("Error title", []),
                "Review your configuration fields and value types.",
            ),
        ],
    )
    def test_log_exception_hint(
        self,
        exception: Exception,
        expected_hint: str,
        workflow: BaseWorkflow,
        mocker: pytest_mock.MockerFixture,
        caplog: pytest.LogCaptureFixture,
    ):
        """Known exceptions with a hint should emit a troubleshooting log."""
        mocker.patch.object(workflow, "run_main", side_effect=exception)
        with pytest.raises(type(exception)):
            workflow.run()

        assert any(
            f"Troubleshooting: {expected_hint}" in record.message
            for record in caplog.records
        )

    def test_log_exception_no_default_hint(
        self,
        workflow: BaseWorkflow,
        mocker: pytest_mock.MockerFixture,
        caplog: pytest.LogCaptureFixture,
    ):
        """Known NipoppyError without any hint should not emit a troubleshooting log."""
        mocker.patch.object(workflow, "run_main", side_effect=NipoppyError())
        with pytest.raises(NipoppyError):
            workflow.run()

        assert caplog.records
        assert not any(
            "Troubleshooting:" in record.message for record in caplog.records
        )

    @pytest.mark.parametrize("exception", [Exception, RuntimeError])
    def test_handle_unknown_exception(
        self,
        workflow: BaseWorkflow,
        mocker: pytest_mock.MockerFixture,
        exception: type[Exception],
        caplog: pytest.LogCaptureFixture,
    ):
        """Test that run() handles unknown exceptions correctly.

        Unknown exceptions should always set the return code to UNKNOWN_FAILURE.
        """
        mocker.patch.object(workflow, "run_main", side_effect=exception)
        with pytest.raises(exception):
            workflow.run()

        # Exit code is always set to UNKNOWN_FAILURE for unknown exceptions
        assert workflow.return_code == ReturnCode.UNKNOWN_FAILURE
        assert any(BUG_REPORT_URL in record.message for record in caplog.records)
        assert any(DISCORD_URL in record.message for record in caplog.records)

    @pytest.mark.parametrize("method", ["run_setup", "run_main", "run_cleanup"])
    def test_run_exception(
        self, workflow: BaseWorkflow, method: str, mocker: pytest_mock.MockerFixture
    ):
        """Test that an exception raised in any workflow step sets the return code."""
        mocker.patch.object(workflow, method, side_effect=self.MyCustomException)

        with pytest.raises(self.MyCustomException):
            workflow.run()

        assert workflow.return_code == self.MyCustomException.code


class TestRunAndExit:
    def test_run_and_exit_no_exception(self, workflow: BaseWorkflow):
        """run_and_exit() exits with SUCCESS when no exception occurs."""
        with pytest.raises(SystemExit) as exc_info:
            workflow.run_and_exit()

        assert exc_info.value.code == ReturnCode.SUCCESS

    def test_run_and_exit_exception(
        self, workflow: BaseWorkflow, mocker: pytest_mock.MockerFixture
    ):
        """run_and_exit() exits with the workflow return code on error."""
        mocker.patch.object(workflow, "run_main", side_effect=RuntimeError)

        with pytest.raises(SystemExit) as exc_info:
            workflow.run_and_exit()

        assert exc_info.value.code == ReturnCode.UNKNOWN_FAILURE


# TODO we might want to move these tests to a separate test file or reorganize them
# Previously, were using the BaseWorkflow.run_command method, which has been extracted
# to a standalone function. The tests have been adapted accordingly.
@pytest.mark.no_xdist
def test_log_command_no_markup(caplog: pytest.LogCaptureFixture):
    # message with closing tag
    message = "[/]"

    # this should not raise a rich markup error
    _run_command(["echo", message])
    assert message in caplog.text


def test_run_command(tmp_path: Path):
    fpath = tmp_path / "test.txt"
    process = _run_command(["touch", fpath])
    assert process.returncode == 0
    assert fpath.exists()


def test_run_command_single_string(tmp_path: Path):
    fpath = tmp_path / "test.txt"
    process = _run_command(f"touch {fpath}", shell=True)
    assert process.returncode == 0
    assert fpath.exists()


def test_run_command_dry_run(tmp_path: Path):
    fpath = tmp_path / "test.txt"
    command = _run_command(["touch", fpath], dry_run=True)
    assert command == f"touch {fpath}"
    assert not fpath.exists()


def test_run_command_check():
    with pytest.raises(subprocess.CalledProcessError):
        _run_command(["which", "probably_fake_command"], check=True)


@pytest.mark.no_xdist
def test_run_command_no_markup(caplog: pytest.LogCaptureFixture, tmp_path: Path):
    # text with closing tag
    text = "[/]"

    # this should not raise a rich markup error
    fpath_txt = tmp_path / "test.txt"
    fpath_txt.write_text(text)
    _run_command(["cat", fpath_txt])
    assert text in caplog.text


@pytest.mark.no_xdist
def test_run_command_quiet(caplog: pytest.LogCaptureFixture):
    message = "This should be printed"
    _run_command(["echo", message], quiet=True)
    assert LogPrefix.RUN not in caplog.text
    assert message in caplog.text


@pytest.mark.parametrize(
    "host_val,custom_env,expected",
    [
        (None, None, "1"),
        ("", None, None),
        (None, {"FOO": "bar"}, "1"),
        (None, {"TQDM_DISABLE": ""}, None),
    ],
)
@pytest.mark.no_xdist
def test_run_command_tqdm_disable(
    host_val: str | None,
    custom_env: dict[str, str] | None,
    expected: str | None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    monkeypatch.delenv("FOO", raising=False)
    if host_val is None:
        monkeypatch.delenv("TQDM_DISABLE", raising=False)
    else:
        monkeypatch.setenv("TQDM_DISABLE", host_val)

    original_env = None if custom_env is None else dict(custom_env)
    _run_command(
        [
            sys.executable,
            "-c",
            (
                "import os; "
                "print(repr((os.environ.get('FOO'), os.environ.get('TQDM_DISABLE'))))"
            ),
        ],
        env=custom_env,
    )
    expected_foo = custom_env.get("FOO") if custom_env else None
    assert f"{LogPrefix.RUN_STDOUT} {(expected_foo, expected)!r}" in caplog.text
    assert custom_env == original_env
