"""Tests for nipoppy.console module."""

import io
import time

import pytest
import pytest_mock
from rich.logging import RichHandler
from rich.table import Table

import nipoppy.console as console_module
from nipoppy.console import _INDENT, CONSOLE_STDERR, CONSOLE_STDOUT, _Console, _Status
from nipoppy.exceptions import ExecutionError


@pytest.fixture
def console():
    """Fixture for Console instance."""
    return _Console(force_terminal=True, force_interactive=True)


def test_global_consoles():
    assert CONSOLE_STDOUT.stderr is False
    assert CONSOLE_STDOUT.indent == _INDENT
    assert CONSOLE_STDERR.stderr is True
    assert CONSOLE_STDERR.indent == _INDENT


@pytest.mark.no_xdist
def test_console_confirm(console: _Console, capsys: pytest.CaptureFixture):
    # check that no newline is added at the end of the prompt
    message = "test message"
    # use a prompt that has multiple lines
    console.confirm(
        "\n".join([message] * 2), kwargs_call={"stream": io.StringIO("y\n")}
    )
    captured = capsys.readouterr()
    assert all(
        [
            line.startswith(f"{' ' * _INDENT}{message}")
            for line in captured.out.splitlines()
        ]
    )
    assert not captured.out.endswith("\n")


@pytest.mark.parametrize(
    "is_interactive, is_terminal",
    [(True, False), (False, True)],
)
def test_console_confirm_no_tty(is_interactive: bool, is_terminal: bool):
    """Test that a non-interactive terminal raises an ExecutionError."""
    console = _Console(
        force_interactive=is_interactive,
        force_terminal=is_terminal,
    )

    with pytest.raises(ExecutionError, match="Non-interactive terminal detected."):
        console.confirm("test message")


@pytest.mark.no_xdist
def test_console_print(console: _Console, capsys: pytest.CaptureFixture):
    table = Table()
    table.add_column("Column 1")
    table.add_row("Row 1")
    console.print(table, with_indent=True)
    captured = capsys.readouterr()
    assert captured.out.startswith(" " * _INDENT)
    assert captured.out.endswith("\n")


@pytest.mark.no_xdist
def test_console_no_indent_in_log(logger, capsys: pytest.CaptureFixture):
    for handler in logger.handlers:
        if isinstance(handler, RichHandler):
            assert isinstance(handler.console, _Console)

    # check that no indent is added
    message = "test message"
    logger.info(message)
    captured = capsys.readouterr()
    assert not captured.out.startswith(" " * _INDENT)
    assert captured.out[_INDENT:].startswith(message)  # check alignment


def test_console_status(console: _Console):
    assert isinstance(console.status(""), _Status)


@pytest.mark.no_xdist
def test_status_context_manager(console: _Console, capsys: pytest.CaptureFixture):
    message = "test status"
    with _Status(message, console=console):
        time.sleep(0.1)

    captured = capsys.readouterr()
    assert f"{' ' * (_INDENT - 2)}{message}" in captured.out


@pytest.mark.no_xdist
def test_status_update(console: _Console, capsys: pytest.CaptureFixture):
    message = "test update"
    with console.status("tmp") as status:
        time.sleep(0.1)
        status.update(message)

    captured = capsys.readouterr()
    assert f"{' ' * (_INDENT - 2)}{message}" in captured.out


class _FakeTTY(io.StringIO):
    def isatty(self) -> bool:
        return True


class TestConfirmWithTimeout:
    @pytest.mark.parametrize(
        "is_interactive,is_terminal,is_tty",
        [
            (True, True, False),
            (True, False, True),
            (False, True, True),
        ],
    )
    def test_non_interactive_returns_none(
        self,
        is_interactive: bool,
        is_terminal: bool,
        is_tty: bool,
        mocker: pytest_mock.MockerFixture,
    ):
        """Non-interactive stdin/console returns None immediately without waiting."""
        console = _Console(
            force_interactive=is_interactive,
            force_terminal=is_terminal,
        )
        stdin = _FakeTTY("y\n") if is_tty else io.StringIO("y\n")
        mocker.patch.object(console_module.sys, "stdin", stdin)
        mocked_select = mocker.patch.object(console_module.select, "select")

        assert console.confirm_with_timeout("Continue?", timeout=5) is None
        mocked_select.assert_not_called()

    @pytest.mark.parametrize(
        "answer,default,expected",
        [
            ("y\n", False, True),
            ("YES\n", False, True),
            ("n\n", True, False),
            ("no\n", True, False),
            ("\n", False, False),
            ("\n", True, True),
            ("other\n", False, False),
        ],
    )
    def test_answer(
        self,
        console: _Console,
        mocker: pytest_mock.MockerFixture,
        answer: str,
        default: bool,
        expected: bool,
    ):
        """Interactive responses map to True, False, or default."""
        mocker.patch.object(console_module.sys, "stdin", _FakeTTY(answer))
        mocker.patch.object(
            console_module.select,
            "select",
            side_effect=lambda r, w, x, t: (r, [], []),
        )

        assert (
            console.confirm_with_timeout(
                "Continue?", timeout=5, default=default, preamble="Info"
            )
            is expected
        )

    def test_timeout_returns_none(
        self, console: _Console, mocker: pytest_mock.MockerFixture
    ):
        """No response within timeout returns None."""
        mocker.patch.object(console_module.sys, "stdin", _FakeTTY("y\n"))
        mocked_select = mocker.patch.object(
            console_module.select, "select", return_value=([], [], [])
        )

        assert console.confirm_with_timeout("Continue?", timeout=3) is None
        assert mocked_select.call_args.args[3] == 3

    def test_eof_returns_none(
        self, console: _Console, mocker: pytest_mock.MockerFixture
    ):
        """EOF on stdin returns None."""
        mocker.patch.object(console_module.sys, "stdin", _FakeTTY(""))
        mocker.patch.object(
            console_module.select,
            "select",
            side_effect=lambda r, w, x, t: (r, [], []),
        )

        assert console.confirm_with_timeout("Continue?", timeout=5) is None

    @pytest.mark.parametrize("failing_step", ["isatty", "select", "readline"])
    def test_unreadable_stdin_returns_none(
        self,
        console: _Console,
        mocker: pytest_mock.MockerFixture,
        failing_step: str,
    ):
        """Return None when checking, waiting on, or reading stdin fails."""
        fake_stdin = _FakeTTY("y\n")
        mocker.patch.object(console_module.sys, "stdin", fake_stdin)
        if failing_step == "isatty":
            mocker.patch.object(
                fake_stdin, "isatty", side_effect=ValueError("closed file")
            )
            mocked_select = mocker.patch.object(console_module.select, "select")
            assert console.confirm_with_timeout("Continue?", timeout=5) is None
            mocked_select.assert_not_called()
        elif failing_step == "select":
            mocker.patch.object(
                console_module.select, "select", side_effect=OSError("bad fd")
            )
            assert console.confirm_with_timeout("Continue?", timeout=5) is None
        else:
            mocker.patch.object(
                console_module.select,
                "select",
                side_effect=lambda r, w, x, t: (r, [], []),
            )
            mocker.patch.object(
                fake_stdin, "readline", side_effect=OSError("read error")
            )
            assert console.confirm_with_timeout("Continue?", timeout=5) is None
