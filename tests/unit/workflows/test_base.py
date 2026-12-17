"""Tests for the BaseWorkflow class."""

import logging
import subprocess
from pathlib import Path

import pytest
import pytest_mock

from nipoppy.constants import BUG_REPORT_URL, DISCORD_URL, TELEMETRY_ENV_VAR
from nipoppy.exceptions import NipoppyError, ReturnCode
from nipoppy.workflows.base import (
    BaseDatasetWorkflow,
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
        """Custom exception with its own return code."""

        code = 999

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
            (NipoppyError, NipoppyError.code),
            (ZenodoAPIError, ReturnCode.KNOWN_FAILURE),
            (MyCustomException, MyCustomException.code),
        ],
    )
    def test_handle_nipoppy_exception(
        self,
        workflow: BaseWorkflow,
        mocker: pytest_mock.MockerFixture,
        exception: Exception,
        return_code: int,
    ):
        """Test that run() handles exceptions correctly.

        NipoppyError and its subclasses should set the workflow return code to the
        exception's code. Other exceptions should set it to UNKNOWN_FAILURE.
        """
        mocker.patch.object(workflow, "run_main", side_effect=exception)
        with pytest.raises(exception):
            workflow.run()

        assert workflow.return_code == return_code

    @pytest.mark.parametrize("hint", ["", "This is a hint."])
    def test_log_exception_custom_hint(
        self,
        hint,
        workflow: BaseWorkflow,
        mocker: pytest_mock.MockerFixture,
        caplog: pytest.LogCaptureFixture,
    ):
        """Known NipoppyError should emit custom hint when provided."""
        mocker.patch.object(
            workflow,
            "run_main",
            side_effect=NipoppyError("Invalid project config", hint=hint),
        )
        with pytest.raises(NipoppyError):
            workflow.run()

        assert any(
            f"Troubleshooting: {hint}" in record.message for record in caplog.records
        )

    def test_log_exception_no_default_hint(
        self,
        workflow: BaseWorkflow,
        mocker: pytest_mock.MockerFixture,
        caplog: pytest.LogCaptureFixture,
    ):
        """Known NipoppyError without any hint should not emit a troubleshooting log."""
        mocker.patch.object(
            workflow,
            "run",
            side_effect=NipoppyError(),
        )
        with pytest.raises(NipoppyError):
            workflow.run()

        assert not any(
            "Troubleshooting:" in record.message for record in caplog.records
        )

    def test_log_exception_default_hint(
        self,
        workflow: BaseWorkflow,
        mocker: pytest_mock.MockerFixture,
        caplog: pytest.LogCaptureFixture,
    ):
        """Known NipoppyError should emit default hint when none provided."""
        default_hint = "This is a default hint."
        e = NipoppyError("Invalid project config", hint=None)
        e.default_hint = default_hint
        mocker.patch.object(workflow, "run_main", side_effect=e)
        with pytest.raises(NipoppyError):
            workflow.run()

        assert any(
            f"Troubleshooting: {default_hint}" in record.message
            for record in caplog.records
        )

    @pytest.mark.parametrize(
        "return_code",
        [(None), (ReturnCode.UNKNOWN_FAILURE), (ReturnCode.INVALID_ARGUMENT)],
    )
    @pytest.mark.parametrize("exception", [Exception, RuntimeError])
    def test_handle_unknown_exception(
        self,
        workflow: BaseWorkflow,
        mocker: pytest_mock.MockerFixture,
        exception,
        return_code,
        caplog: pytest.LogCaptureFixture,
    ):
        """Test that run() handles exceptions correctly.

        Unknown exception (Exception) should always set the return code to UNKNOWN_FAILURE.
        """

        def run_main():
            if return_code is None:
                raise exception
            else:
                raise exception(code=return_code)

        mocker.patch.object(workflow, "run_main", side_effect=run_main)
        with pytest.raises(Exception):
            workflow.run()

        # Exit code is always set to UNKNOWN_FAILURE for unknown exceptions
        assert workflow.return_code == ReturnCode.UNKNOWN_FAILURE
        assert any(BUG_REPORT_URL in record.message for record in caplog.records)
        assert any(DISCORD_URL in record.message for record in caplog.records)

    def test_handle_pydantic_validation_error(
        self,
        workflow: BaseWorkflow,
        mocker: pytest_mock.MockerFixture,
        caplog: pytest.LogCaptureFixture,
    ):
        """Test that run() handles pydantic ValidationError correctly."""
        from pydantic import BaseModel, ValidationError

        class MockedModel(BaseModel):
            field: int

        def run_main():
            MockedModel(field="invalid")  # will raise ValidationError

        mocker.patch.object(workflow, "run_main", side_effect=run_main)
        with pytest.raises(ValidationError):
            workflow.run()

        assert workflow.return_code == ReturnCode.INVALID_CONFIG
        assert any(
            "Troubleshooting:" in record.message
            and "Review your configuration fields and value types" in record.message
            for record in caplog.records
        )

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


class TestBaseWorkflowTelemetry:
    @pytest.mark.no_xdist
    @pytest.mark.parametrize(
        "telemetry,dry_run,expect_telemetry",
        [
            (True, False, True),
            (True, True, True),
            (False, False, False),
            (None, False, False),
        ],
    )
    def test_setup_telemetry_handler(
        self,
        workflow: BaseWorkflow,
        mocker: pytest_mock.MockerFixture,
        caplog: pytest.LogCaptureFixture,
        telemetry: bool | None,
        dry_run: bool,
        expect_telemetry: bool,
    ):
        """Initialize telemetry handler when telemetry=True (including dry runs)."""
        workflow.telemetry = telemetry
        workflow.dry_run = dry_run
        mocked_get_handler = mocker.patch(
            "nipoppy.workflows.base.get_telemetry_handler", return_value="handler"
        )

        workflow.run_setup()

        assert mocked_get_handler.called is expect_telemetry
        assert (workflow._telemetry is not None) is expect_telemetry
        assert f"Telemetry enabled: {expect_telemetry}" in caplog.text


class _DummyDatasetWorkflow(BaseDatasetWorkflow):
    def run_main(self):
        pass


class TestBaseDatasetWorkflowTelemetry:
    def _make_workflow(
        self,
        dpath_root: Path,
        mocker: pytest_mock.MockerFixture,
        *,
        dry_run: bool = False,
        telemetry: bool | None = None,
    ) -> _DummyDatasetWorkflow:
        workflow = _DummyDatasetWorkflow(
            dpath_root=dpath_root,
            name="dummy_dataset",
            dry_run=dry_run,
            telemetry=telemetry,
            _skip_logfile=True,
            _validate_layout=True,
        )
        mocker.patch.object(workflow.study.layout, "validate")
        return workflow

    @pytest.mark.no_xdist
    @pytest.mark.parametrize("answer", [True, False])
    def test_prompts_and_saves_dotenv(
        self,
        tmp_path: Path,
        answer: bool,
        monkeypatch: pytest.MonkeyPatch,
        mocker: pytest_mock.MockerFixture,
        caplog: pytest.LogCaptureFixture,
    ):
        """Missing/deleted .env re-prompts, writes study .env, and logs global hint."""
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        dpath_root = tmp_path / "study"
        dpath_root.mkdir()
        workflow = self._make_workflow(dpath_root, mocker, telemetry=None)
        mocker.patch(
            "nipoppy.workflows.base._prompt_for_telemetry_preference",
            return_value=answer,
        )
        mocked_get_handler = mocker.patch(
            "nipoppy.workflows.base.get_telemetry_handler", return_value="handler"
        )

        workflow.run_setup()

        line = f"{TELEMETRY_ENV_VAR}={int(answer)}"
        assert (dpath_root / ".env").read_text() == f"{line}\n"
        assert not (Path.home() / ".nipoppy" / ".env").exists()
        assert workflow.telemetry is answer
        assert mocked_get_handler.called is answer
        assert f"mkdir -p ~/.nipoppy && echo '{line}' >> ~/.nipoppy/.env" in caplog.text

    @pytest.mark.parametrize("telemetry", [True, False])
    def test_skips_prompt(
        self,
        tmp_path: Path,
        telemetry: bool,
        mocker: pytest_mock.MockerFixture,
    ):
        """Do not prompt or write .env when telemetry is already configured."""
        dpath_root = tmp_path / "study"
        dpath_root.mkdir()
        workflow = self._make_workflow(dpath_root, mocker, telemetry=telemetry)
        mocked_prompt = mocker.patch(
            "nipoppy.workflows.base._prompt_for_telemetry_preference"
        )
        mocker.patch(
            "nipoppy.workflows.base.get_telemetry_handler", return_value="handler"
        )

        workflow.run_setup()

        mocked_prompt.assert_not_called()
        assert not (dpath_root / ".env").exists()

    def test_dry_run_skips_dotenv_write(
        self,
        tmp_path: Path,
        mocker: pytest_mock.MockerFixture,
    ):
        """Dry run still prompts and tracks telemetry without writing study .env."""
        dpath_root = tmp_path / "study"
        dpath_root.mkdir()
        workflow = self._make_workflow(dpath_root, mocker, dry_run=True, telemetry=None)
        mocker.patch(
            "nipoppy.workflows.base._prompt_for_telemetry_preference",
            return_value=True,
        )
        mocked_get_handler = mocker.patch(
            "nipoppy.workflows.base.get_telemetry_handler", return_value="handler"
        )

        workflow.run_setup()

        mocked_get_handler.assert_called_once()
        assert not (dpath_root / ".env").exists()

    def test_no_response_skips_dotenv(
        self,
        tmp_path: Path,
        mocker: pytest_mock.MockerFixture,
    ):
        """Timeout or non-interactive prompt leaves .env absent and telemetry off."""
        dpath_root = tmp_path / "study"
        dpath_root.mkdir()
        workflow = self._make_workflow(dpath_root, mocker, telemetry=None)
        mocker.patch(
            "nipoppy.workflows.base._prompt_for_telemetry_preference",
            return_value=None,
        )
        mocked_get_handler = mocker.patch(
            "nipoppy.workflows.base.get_telemetry_handler"
        )

        workflow.run_setup()

        assert not (dpath_root / ".env").exists()
        mocked_get_handler.assert_not_called()

    def test_preserves_existing_dotenv_keys(
        self,
        tmp_path: Path,
        mocker: pytest_mock.MockerFixture,
    ):
        """Saving telemetry preference preserves unrelated keys in study .env."""
        dpath_root = tmp_path / "study"
        dpath_root.mkdir()
        fpath_dotenv = dpath_root / ".env"
        fpath_dotenv.write_text("OTHER_VAR=hello")
        workflow = self._make_workflow(dpath_root, mocker, telemetry=None)
        mocker.patch(
            "nipoppy.workflows.base._prompt_for_telemetry_preference",
            return_value=True,
        )
        mocker.patch(
            "nipoppy.workflows.base.get_telemetry_handler", return_value="handler"
        )

        workflow.run_setup()

        content = fpath_dotenv.read_text()
        assert "OTHER_VAR=hello" in content
        assert f"{TELEMETRY_ENV_VAR}=1" in content
