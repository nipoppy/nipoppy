"""Unit tests for Boutiques runner functions."""

import json
import subprocess

import pytest
import pytest_mock

from nipoppy.exceptions import ExecutionError
from nipoppy.workflows.services.boutiques import (
    WRITABLE_TMPFS_HINT,
    run_bosh_launch,
    run_bosh_simulate,
)


@pytest.fixture
def bosh_descriptor():
    """Fixture for a Boutiques descriptor."""
    return {
        "name": "test_app",
        "tool-version": "1.0",
        "command-line": "test_app [INPUT]",
        "inputs": [
            {
                "id": "input_file",
                "name": "Input File",
                "type": "File",
                "value-key": "[INPUT]",
            }
        ],
    }


@pytest.fixture
def invocation():
    """Fixture for a Boutiques invocation."""
    return {"input_file": "/path/to/input.txt"}


@pytest.mark.parametrize(
    "bosh_func,subcommand",
    [
        (run_bosh_launch, "launch"),
        (run_bosh_simulate, "simulate"),
    ],
)
def test_run_bosh(
    bosh_func,
    subcommand,
    bosh_descriptor,
    invocation,
    mocker: pytest_mock.MockerFixture,
):
    """Test that a Boutiques launch or simulate command can be executed."""
    mock_run_command = mocker.Mock()

    exit_code = bosh_func(
        invocation_str=json.dumps(invocation),
        descriptor_str=json.dumps(bosh_descriptor),
        run_command=mock_run_command,
    )

    assert exit_code == 0
    mock_run_command.assert_called_once()
    args, _ = mock_run_command.call_args
    command = args[0]
    assert subcommand in command


@pytest.mark.parametrize(
    "bosh_func,error_msg",
    [
        (run_bosh_launch, "Pipeline execution failed"),
        (run_bosh_simulate, "Pipeline simulation failed"),
    ],
)
def test_run_bosh_func_capture_error(
    bosh_func,
    error_msg,
    bosh_descriptor,
    invocation,
    mocker: pytest_mock.MockerFixture,
):
    """Test that a Boutiques launch command captures errors correctly."""
    mocked_run_command = mocker.patch(
        "nipoppy.workflows.base._run_command",
        side_effect=subprocess.CalledProcessError(
            returncode=1,
            cmd=["bosh", "exec", "launch"],
        ),
    )

    with pytest.raises(ExecutionError, match=error_msg):
        bosh_func(
            invocation_str=json.dumps(invocation),
            descriptor_str=json.dumps(bosh_descriptor),
            run_command=mocked_run_command,
        )

    mocked_run_command.assert_called_once()


def test_bosh_simulate_log(
    bosh_descriptor,
    invocation,
    caplog: pytest.LogCaptureFixture,
    mocker: pytest_mock.MockerFixture,
):
    """Test that a Boutiques simulate command logs the command."""
    mocked_run_command = mocker.patch("nipoppy.workflows.base._run_command")
    run_bosh_simulate(
        invocation_str=json.dumps(invocation),
        descriptor_str=json.dumps(bosh_descriptor),
        run_command=mocked_run_command,
    )
    assert "Additional launch options:" in caplog.text


@pytest.mark.parametrize(
    "stdout,stderr,launch_args",
    [
        (
            "mktemp: failed to create file via template '/tmp/x.XXX': "
            "Read-only file system",
            "",
            ["--force-apptainer"],
        ),
        (
            "",
            "mktemp: failed to create file via template '/tmp/x.XXX': "
            "Read-only file system",
            ["--force-singularity"],
        ),
        (
            "mktemp: failed to create file via template '/tmp/x.XXX'",
            "Error: Read-only file system",
            None,
        ),
        (
            b"Failed to create file via template '/tmp/x.XXX': read-only file system",
            None,
            ["--container-opts=--cleanenv"],
        ),
    ],
)
def test_run_bosh_launch_writable_tmpfs_hint(
    stdout,
    stderr,
    launch_args,
    bosh_descriptor,
    invocation,
    mocker: pytest_mock.MockerFixture,
):
    """Suggest --writable-tmpfs when container output has read-only template errors."""
    called_process_error = subprocess.CalledProcessError(
        returncode=1,
        cmd=["bosh", "exec", "launch"],
        output=stdout,
        stderr=stderr,
    )
    mocked_run_command = mocker.Mock(side_effect=called_process_error)

    with pytest.raises(ExecutionError) as exc_info:
        run_bosh_launch(
            invocation_str=json.dumps(invocation),
            descriptor_str=json.dumps(bosh_descriptor),
            bosh_exec_launch_args=launch_args,
            run_command=mocked_run_command,
        )

    assert exc_info.value.__cause__ is called_process_error
    assert exc_info.value.troubleshooting_hint == WRITABLE_TMPFS_HINT


@pytest.mark.parametrize(
    "stdout,stderr,launch_args",
    [
        ("mktemp: failed to create file via template '/tmp/x.XXX'", "", None),
        ("", "OSError: Read-only file system", None),
        (None, None, None),
        (
            "failed to create file via template: Read-only file system",
            "",
            ["--force-docker"],
        ),
        (
            "failed to create file via template: Read-only file system",
            "",
            ["--no-container"],
        ),
        (
            "failed to create file via template: Read-only file system",
            "",
            ["--container-opts=--writable-tmpfs --cleanenv", "--force-apptainer"],
        ),
        (
            "failed to create file via template: Read-only file system",
            "",
            ["--container-opts", "--writable-tmpfs", "--force-singularity"],
        ),
        (
            "failed to create file via template: Read-only file system",
            "",
            ['--container-opts="unterminated --writable-tmpfs', "--force-apptainer"],
        ),
    ],
)
def test_run_bosh_launch_no_writable_tmpfs_hint(
    stdout,
    stderr,
    launch_args,
    bosh_descriptor,
    invocation,
    mocker: pytest_mock.MockerFixture,
):
    """Fall back to default ExecutionError hint when conditions are not met."""
    mocked_run_command = mocker.Mock(
        side_effect=subprocess.CalledProcessError(
            returncode=1,
            cmd=["bosh", "exec", "launch"],
            output=stdout,
            stderr=stderr,
        )
    )

    with pytest.raises(ExecutionError) as exc_info:
        run_bosh_launch(
            invocation_str=json.dumps(invocation),
            descriptor_str=json.dumps(bosh_descriptor),
            bosh_exec_launch_args=launch_args,
            run_command=mocked_run_command,
        )

    assert exc_info.value.hint is None
    assert exc_info.value.troubleshooting_hint == ExecutionError.default_hint


def test_run_bosh_simulate_no_writable_tmpfs_hint(
    bosh_descriptor,
    invocation,
    mocker: pytest_mock.MockerFixture,
):
    """Do not attach the --writable-tmpfs hint for simulation failures."""
    mocked_run_command = mocker.Mock(
        side_effect=subprocess.CalledProcessError(
            returncode=1,
            cmd=["bosh", "exec", "simulate"],
            output="failed to create file via template: Read-only file system",
        )
    )

    with pytest.raises(ExecutionError) as exc_info:
        run_bosh_simulate(
            invocation_str=json.dumps(invocation),
            descriptor_str=json.dumps(bosh_descriptor),
            run_command=mocked_run_command,
        )

    assert exc_info.value.hint is None
    assert exc_info.value.troubleshooting_hint == ExecutionError.default_hint
