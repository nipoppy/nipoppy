"""Tests for the BaseWorkflow class."""

import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import pytest_mock
from pydantic import ValidationError
from pytest_mock import MockerFixture

from nipoppy.env import BUG_REPORT_URL, DISCORD_URL
from nipoppy.exceptions import NipoppyError, ReturnCode
from nipoppy.workflows.base import (
    _MAX_CAPTURED_OUTPUT_LINES,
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
def test_run_command_check_captures_stdout_and_stderr(caplog: pytest.LogCaptureFixture):
    script = (
        "import sys; "
        "print('stdout error line'); "
        "print('stderr error line', file=sys.stderr); "
        "sys.exit(1)"
    )
    with pytest.raises(subprocess.CalledProcessError) as exc_info:
        _run_command([sys.executable, "-c", script], check=True)

    assert exc_info.value.returncode == 1
    assert "stdout error line" in exc_info.value.stdout
    assert "stderr error line" in exc_info.value.stderr
    assert f"{LogPrefix.RUN_STDOUT} stdout error line" in caplog.text
    assert f"{LogPrefix.RUN_STDERR} stderr error line" in caplog.text


def test_run_command_check_bounds_captured_output():
    total_lines = _MAX_CAPTURED_OUTPUT_LINES + 200
    script = (
        "import sys; "
        f"[(print(f'out-{{i}}'), print(f'err-{{i}}', file=sys.stderr)) "
        f"for i in range({total_lines})]; "
        "sys.exit(1)"
    )
    with pytest.raises(subprocess.CalledProcessError) as exc_info:
        _run_command([sys.executable, "-c", script], check=True)

    assert exc_info.value.returncode == 1
    stdout_lines = exc_info.value.stdout.splitlines()
    stderr_lines = exc_info.value.stderr.splitlines()
    assert len(stdout_lines) == _MAX_CAPTURED_OUTPUT_LINES
    assert len(stderr_lines) == _MAX_CAPTURED_OUTPUT_LINES
    assert stdout_lines[-1] == f"out-{total_lines - 1}"
    assert stderr_lines[-1] == f"err-{total_lines - 1}"


@pytest.mark.no_xdist
def test_run_command_check_false(caplog: pytest.LogCaptureFixture):
    script = (
        "import sys; "
        "print('check false stdout'); "
        "print('check false stderr', file=sys.stderr); "
        "sys.exit(2)"
    )
    process = _run_command([sys.executable, "-c", script], check=False)
    assert process.returncode == 2
    assert f"{LogPrefix.RUN_STDOUT} check false stdout" in caplog.text
    assert f"{LogPrefix.RUN_STDERR} check false stderr" in caplog.text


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


@pytest.fixture()
def spawned_processes(mocker: MockerFixture):
    """Track processes spawned by _run_command and kill any left running."""
    spawned: list[subprocess.Popen] = []
    real_popen = subprocess.Popen

    def tracking_popen(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        spawned.append(proc)
        return proc

    mocker.patch("nipoppy.workflows.base.subprocess.Popen", side_effect=tracking_popen)
    yield spawned
    for proc in spawned:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def _run_with_watchdog(
    func,
    spawned_processes: list[subprocess.Popen],
    timeout: float = 15.0,
):
    """Run `func()` in a daemon thread; on timeout kill spawned children and fail."""
    result: list = []
    error: list[BaseException] = []

    def target():
        try:
            result.append(func())
        except BaseException as exc:
            error.append(exc)

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    worker.join(timeout=timeout)
    if worker.is_alive():
        for proc in spawned_processes:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        worker.join(timeout=2.0)
        pytest.fail(f"_run_command deadlocked (exceeded {timeout}s)")
    if error:
        raise error[0]
    return result[0]


@pytest.mark.no_xdist
def test_run_command_large_stderr_no_deadlock(
    caplog: pytest.LogCaptureFixture,
    spawned_processes: list[subprocess.Popen],
):
    """Ensure _run_command does not deadlock when child writes >256 KB to streams."""
    n_lines = 300
    script = (
        "import sys\n"
        f"for _ in range({n_lines}):\n"
        "    sys.stderr.write('E' * 1023 + '\\n')\n"
        "    sys.stderr.flush()\n"
        "    sys.stdout.write('O' * 1023 + '\\n')\n"
        "    sys.stdout.flush()\n"
    )
    process = _run_with_watchdog(
        lambda: _run_command([sys.executable, "-c", script]),
        spawned_processes,
    )
    assert process.returncode == 0
    assert process.stdout.closed
    assert process.stderr.closed

    stdout_records = [
        r for r in caplog.records if r.message.startswith(LogPrefix.RUN_STDOUT)
    ]
    stderr_records = [
        r for r in caplog.records if r.message.startswith(LogPrefix.RUN_STDERR)
    ]
    assert len(stdout_records) == n_lines
    assert len(stderr_records) == n_lines
    assert all(r.levelno == logging.INFO for r in stdout_records)
    assert all(r.levelno == logging.ERROR for r in stderr_records)


@pytest.mark.no_xdist
def test_run_command_non_utf8_large_stderr_no_deadlock(
    caplog: pytest.LogCaptureFixture,
    spawned_processes: list[subprocess.Popen],
):
    """Ensure non-UTF-8 bytes in stderr do not crash the reader thread and deadlock."""
    n_lines = 300
    script = (
        "import sys\n"
        "sys.stderr.buffer.write(b'invalid:\\xff\\xfe\\n')\n"
        f"sys.stderr.buffer.write((b'E' * 1023 + b'\\n') * {n_lines})\n"
        "sys.stderr.buffer.flush()\n"
        "sys.stdout.write('stdout_done\\n')\n"
        "sys.stdout.flush()\n"
    )
    process = _run_with_watchdog(
        lambda: _run_command([sys.executable, "-c", script]),
        spawned_processes,
    )
    assert process.returncode == 0
    assert process.stdout.closed
    assert process.stderr.closed
    assert f"{LogPrefix.RUN_STDOUT} stdout_done" in caplog.text
    stderr_records = [
        r for r in caplog.records if r.message.startswith(LogPrefix.RUN_STDERR)
    ]
    assert len(stderr_records) == n_lines + 1
    assert any("\ufffd" in r.message for r in stderr_records)


def test_run_command_strict_encoding_error_propagates_without_deadlock(
    spawned_processes: list[subprocess.Popen],
):
    """Ensure explicit errors='strict' propagates decode error and cleans up child."""
    script = (
        "import sys, time\n"
        "sys.stderr.buffer.write(b'\\xff\\xfe\\n')\n"
        "sys.stderr.buffer.flush()\n"
        "time.sleep(30)\n"
    )
    with pytest.raises(UnicodeDecodeError):
        _run_with_watchdog(
            lambda: _run_command(
                [sys.executable, "-c", script], quiet=True, errors="strict"
            ),
            spawned_processes,
            timeout=10.0,
        )

    assert len(spawned_processes) == 1
    assert spawned_processes[0].poll() is not None
    assert spawned_processes[0].stdout.closed
    assert spawned_processes[0].stderr.closed


def test_run_command_reader_exception_propagates_and_kills_child(
    mocker: MockerFixture,
    spawned_processes: list[subprocess.Popen],
):
    """Ensure exceptions in stream reader threads terminate the child and propagate."""
    mocker.patch(
        "nipoppy.workflows.base.logger.log",
        side_effect=RuntimeError("logger failure"),
    )
    script = (
        "import sys, time\n"
        "sys.stderr.write('trigger_error\\n')\n"
        "sys.stderr.flush()\n"
        "time.sleep(30)\n"
    )
    with pytest.raises(RuntimeError, match="logger failure"):
        _run_with_watchdog(
            lambda: _run_command([sys.executable, "-c", script], quiet=True),
            spawned_processes,
            timeout=10.0,
        )

    assert len(spawned_processes) == 1
    assert spawned_processes[0].poll() is not None
    assert spawned_processes[0].stdout.closed
    assert spawned_processes[0].stderr.closed


@pytest.mark.no_xdist
def test_run_command_keyboard_interrupt_terminates_child_and_closes_pipes(
    mocker: MockerFixture,
    spawned_processes: list[subprocess.Popen],
):
    """Ensure KeyboardInterrupt terminates/reaps child and closes both pipes."""
    # Runs on the main thread (not _run_with_watchdog) so SIGINT delivers KeyboardInterrupt.
    real_log = logging.getLogger("nipoppy").log
    interrupted = threading.Event()

    def trigger_interrupt(*args, **kwargs):
        real_log(*args, **kwargs)
        if not interrupted.is_set() and "ready" in str(kwargs.get("msg", "")):
            interrupted.set()
            os.kill(os.getpid(), signal.SIGINT)

    mocker.patch("nipoppy.workflows.base.logger.log", side_effect=trigger_interrupt)
    script = (
        "import sys, time\n"
        "sys.stdout.write('ready\\n')\n"
        "sys.stdout.flush()\n"
        "time.sleep(30)\n"
    )
    start = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        _run_command([sys.executable, "-c", script], quiet=True)

    assert time.monotonic() - start < 5.0
    assert len(spawned_processes) == 1
    assert spawned_processes[0].poll() is not None
    assert spawned_processes[0].stdout.closed
    assert spawned_processes[0].stderr.closed


@pytest.mark.xfail(
    strict=True,
    raises=pytest.fail.Exception,
    reason=(
        "process.kill() only kills the direct child; a grandchild holding pipes "
        "open deadlocks ThreadPoolExecutor shutdown"
    ),
)
def test_run_command_grandchild_holding_pipe_deadlocks_on_error(
    tmp_path: Path,
    spawned_processes: list[subprocess.Popen],
):
    """Known deadlock when a grandchild keeps pipes open after direct child is killed."""
    pid_file = tmp_path / "grandchild.pid"
    # Spawn a sleeping grandchild that inherits stdout/stderr, record its PID for
    # cleanup, then emit invalid UTF-8 so _run_command kills only the direct child.
    script = (
        "import pathlib, subprocess, sys, time\n"
        "gc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(gc.pid))\n"
        "sys.stderr.buffer.write(b'\\xff\\xfe\\n')\n"
        "sys.stderr.buffer.flush()\n"
        "time.sleep(60)\n"
    )
    try:
        with pytest.raises(UnicodeDecodeError):
            _run_with_watchdog(
                lambda: _run_command(
                    [sys.executable, "-c", script], quiet=True, errors="strict"
                ),
                spawned_processes,
                timeout=1.5,
            )
    finally:
        if pid_file.exists():
            try:
                os.kill(int(pid_file.read_text().strip()), signal.SIGKILL)
            except ProcessLookupError:
                pass
