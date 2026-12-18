"""Tests for the Runner class."""

import copy
import json
from pathlib import Path

import pytest
import pytest_mock

from nipoppy.container import (
    ApptainerHandler,
    ContainerHandler,
    DockerHandler,
    SingularityHandler,
)
from nipoppy.env import PROGRAM_NAME, ContainerCommandEnum
from nipoppy.exceptions import ConfigError
from nipoppy.pipeline_validation import check_pipeline_bundle
from nipoppy.workflows.local_executor import LocalExecutor
from nipoppy.workflows.processing_runner import ProcessingRunner
from nipoppy.workflows.runner import Runner
from tests.conftest import (
    create_empty_dataset,
    create_pipeline_config_files,
    get_config,
    prepare_dataset,
)


@pytest.fixture(scope="function")
def runner(study, tmp_path: Path, mocker: pytest_mock.MockFixture) -> Runner:
    runner = ProcessingRunner(
        dpath_root=study.layout.dpath_root,
        pipeline_name="dummy_pipeline",
        pipeline_version="1.0.0",
    )
    runner.study = study

    create_empty_dataset(runner.study.layout.dpath_root)

    runner.study.config = get_config(
        container_config={
            "COMMAND": "apptainer",  # mocked
            "ARGS": ["--flag1"],
        },
    )

    mocker.patch(
        "nipoppy.container.shutil.which",
        side_effect=(lambda command: command),
    )

    fname_descriptor = "descriptor.json"
    fname_invocation = "invocation.json"

    fpath_container = tmp_path / "fake_container.sif"
    fpath_container.touch()

    create_pipeline_config_files(
        runner.study.layout.dpath_pipelines,
        processing_pipelines=[
            {
                "NAME": "dummy_pipeline",
                "VERSION": "1.0.0",
                "CONTAINER_CONFIG": {"ARGS": ["--flag2"]},
                "CONTAINER_INFO": {
                    "FILE": str(fpath_container),
                    "URI": "docker://dummy/image:1.0.0",
                },
                "STEPS": [
                    {
                        "DESCRIPTOR_FILE": fname_descriptor,
                        "INVOCATION_FILE": fname_invocation,
                        "CONTAINER_CONFIG": {"ARGS": ["--flag3"]},
                    },
                ],
            },
        ],
    )

    descriptor = {
        "name": "dummy_pipeline",
        "tool-version": "1.0.0",
        "description": "A dummy pipeline for testing",
        "schema-version": "0.5",
        "command-line": "echo [ARG1] [ARG2] [[NIPOPPY_DPATH_BIDS]]",
        "container-image": {
            "image": "dummy/image",
            "type": "docker",
        },
        "inputs": [
            {
                "id": "arg1",
                "name": "arg1",
                "type": "String",
                "command-line-flag": "--arg1",
                "value-key": "[ARG1]",
            },
            {
                "id": "arg2",
                "name": "arg2",
                "type": "Number",
                "command-line-flag": "--arg2",
                "value-key": "[ARG2]",
            },
        ],
        "custom": {"nipoppy": {"CONTAINER_SUBCOMMAND": "exec"}},
    }
    invocation = {
        "arg1": "[[NIPOPPY_PARTICIPANT_ID]] [[NIPOPPY_BIDS_SESSION_ID]]",
        "arg2": 10,
    }
    (runner.dpath_pipeline_bundle / fname_descriptor).write_text(json.dumps(descriptor))
    (runner.dpath_pipeline_bundle / fname_invocation).write_text(json.dumps(invocation))

    participants_and_sessions = {"01": ["1", "2", "3"], "02": ["1"]}
    create_empty_dataset(runner.study.layout.dpath_root)
    manifest = prepare_dataset(
        participants_and_sessions_manifest=participants_and_sessions,
        participants_and_sessions_bidsified=participants_and_sessions,
        dpath_bidsified=runner.study.layout.dpath_bids,
    )
    manifest.save_with_backup(runner.study.layout.fpath_manifest)
    return runner


def test_build_local_executor(runner: Runner):
    executor = runner._build_local_executor()
    assert isinstance(executor, LocalExecutor)


def test_run_setup_validates_pipeline_bundle(
    runner: Runner, mocker: pytest_mock.MockFixture
):
    runner.pipeline_version = None
    mocked_check_pipeline_bundle = mocker.patch(
        "nipoppy.workflows.runner.check_pipeline_bundle",
        wraps=check_pipeline_bundle,
    )

    runner.run_setup()

    assert runner.pipeline_version == "1.0.0"
    mocked_check_pipeline_bundle.assert_called_once_with(
        runner.dpath_pipeline_bundle, strict=False
    )


def test_run_validation_error_prevents_execution(
    runner: Runner, mocker: pytest_mock.MockFixture
):
    error = ConfigError("Invalid pipeline bundle")
    mocker.patch(
        "nipoppy.workflows.runner.check_pipeline_bundle",
        side_effect=error,
    )
    mocked_run_main = mocker.patch.object(runner, "run_main")

    with pytest.raises(ConfigError, match="Invalid pipeline bundle"):
        runner.run()

    mocked_run_main.assert_not_called()


@pytest.mark.parametrize(
    "uri,expected_image,expected_type",
    [
        ("docker://owner/project:1.0.0", "owner/project:1.0.0", "docker"),
        (
            "docker://ghcr.io/owner/project:1.0.0",
            "ghcr.io/owner/project:1.0.0",
            "docker",
        ),
        ("shub://owner/project:1.0.0", "owner/project:1.0.0", "singularity"),
        ("library://owner/project:1.0.0", "owner/project:1.0.0", "singularity"),
    ],
)
def test_inject_container_image(
    runner: Runner,
    uri: str,
    expected_image: str,
    expected_type: str,
):
    descriptor = runner._inject_container_image(descriptor=runner.descriptor, uri=uri)
    assert "container-image" in descriptor
    assert descriptor["container-image"]["image"] == expected_image
    assert descriptor["container-image"]["type"] == expected_type


def test_inject_container_image_invalid_uri(
    runner: Runner,
    caplog: pytest.LogCaptureFixture,
):
    runner._inject_container_image(descriptor=runner.descriptor, uri="invalid_uri")
    assert "Failed to parse CONTAINER_INFO.URI" in caplog.text


@pytest.mark.parametrize("simulate", [True, False])
def test_launch_boutiques_run(
    simulate, runner: Runner, mocker: pytest_mock.MockFixture
):
    runner.simulate = simulate

    participant_id = "01"
    session_id = "BL"

    mocked_run_command = mocker.patch("nipoppy.workflows.runner._run_command")

    descriptor_str, invocation_str = runner.launch_boutiques_run(
        participant_id, session_id
    )

    assert "[[NIPOPPY_DPATH_BIDS]]" not in descriptor_str
    assert "[[NIPOPPY_PARTICIPANT_ID]]" not in invocation_str
    assert "[[NIPOPPY_BIDS_SESSION_ID]]" not in invocation_str

    assert mocked_run_command.call_count == 1
    assert mocked_run_command.call_args[1].get("quiet") is True


@pytest.mark.parametrize(
    "container_handler,expected_container_opts",
    [
        (None, ["--no-container"]),
        (
            ApptainerHandler(),
            [
                "--force-apptainer",
                "--no-automounts",
                "--imagepath",
                "--container-opts=",
            ],
        ),
        (
            SingularityHandler(),
            [
                "--force-singularity",
                "--no-automounts",
                "--imagepath",
                "--container-opts=",
            ],
        ),
        (
            DockerHandler(),
            [
                "--force-docker",
                "--no-automounts",
                "--container-opts=",
            ],
        ),
    ],
)
@pytest.mark.parametrize("simulate", [True, False])
@pytest.mark.parametrize("verbose", [True, False])
@pytest.mark.no_xdist
def test_launch_boutiques_run_bosh_opts(
    container_handler,
    expected_container_opts,
    simulate,
    verbose,
    runner: Runner,
    mocker: pytest_mock.MockFixture,
    caplog: pytest.LogCaptureFixture,
):
    runner.simulate = simulate
    runner.verbose = verbose
    runner.descriptor["command-line"] = "echo [ARG1] [ARG2]"

    participant_id = "01"
    session_id = "BL"

    mocked_run_command = mocker.patch("nipoppy.workflows.runner._run_command")

    runner.launch_boutiques_run(
        participant_id,
        session_id,
        container_handler=container_handler,
    )

    if not simulate:
        # first positional argument
        bosh_command_args = mocked_run_command.call_args[0][0]

        for opt in expected_container_opts:
            assert opt in bosh_command_args, (
                f"Expected container option '{opt}' not found in {bosh_command_args}"
            )

        assert ("--debug" in bosh_command_args) == verbose

    else:
        assert "Additional launch options:" in caplog.text
        assert ("--debug" in caplog.text) == verbose


def test_launch_boutiques_run_bosh_no_container_image(
    runner: Runner,
    mocker: pytest_mock.MockFixture,
):
    runner.descriptor["command-line"] = "echo [ARG1] [ARG2]"
    runner.descriptor.pop("container-image")
    runner.pipeline_config.CONTAINER_INFO.URI = None

    participant_id = "01"
    session_id = "BL"

    mocked_run_command = mocker.patch("nipoppy.workflows.runner._run_command")

    runner.launch_boutiques_run(
        participant_id,
        session_id,
        container_handler=None,
    )

    container_opts = mocked_run_command.call_args[0][0]  # first positional argument
    assert "--no-container" in container_opts


def test_launch_boutiques_run_container_image(
    runner: Runner,
    mocker: pytest_mock.MockFixture,
):
    # remove [[NIPOPPY_DPATH_BIDS]]
    runner.descriptor["command-line"] = "echo [ARG1] [ARG2]"

    del runner.descriptor["container-image"]

    original_descriptor = copy.deepcopy(runner.descriptor)

    mocked_inject_container_image = mocker.patch.object(
        runner, "_inject_container_image", wraps=runner._inject_container_image
    )

    runner.launch_boutiques_run(participant_id="01", session_id="BL")

    mocked_inject_container_image.assert_called_with(
        original_descriptor,
        runner.pipeline_config.CONTAINER_INFO.URI,
    )


def test_launch_boutiques_run_no_container_image(
    runner: Runner,
    mocker: pytest_mock.MockFixture,
):
    # remove [[NIPOPPY_DPATH_BIDS]]
    runner.descriptor["command-line"] = "echo [ARG1] [ARG2]"

    mocked_inject_container_image = mocker.patch.object(
        runner, "_inject_container_image", wraps=runner._inject_container_image
    )

    runner.launch_boutiques_run(participant_id="01", session_id="BL")

    mocked_inject_container_image.assert_not_called()


def test_process_container_config(runner: Runner, tmp_path: Path):
    bind_path = tmp_path / "to_bind"
    container_command, container_handler = runner.process_container_config(
        participant_id="01", session_id="BL", bind_paths=[bind_path]
    )

    # check that the subcommand 'exec' from the Boutiques container config is used
    # note: the container command in the config is "echo" because otherwise the
    # check for the container command fails if Singularity/Apptainer is not on the PATH
    root_path = runner.study.layout.dpath_root.resolve()
    assert container_command.startswith("apptainer exec")
    assert f"--bind {root_path}:{root_path}:rw " in container_command
    assert container_command.endswith(
        f"--bind {bind_path.resolve()}:{bind_path.resolve()}:rw"
    )

    # check that the right container config was used
    assert "--flag1" in container_command
    assert "--flag2" in container_command
    assert "--flag3" in container_command

    # check that container config object matches command string
    assert isinstance(container_handler, ContainerHandler)
    assert container_handler.command == ContainerCommandEnum.APPTAINER.value
    assert "--bind" in container_handler.args
    assert f"{root_path}:{root_path}:rw" in container_handler.args
    assert f"{bind_path.resolve()}:{bind_path.resolve()}:rw" in container_handler.args
    assert "--flag1" in container_handler.args
    assert "--flag2" in container_handler.args
    assert "--flag3" in container_handler.args


def test_process_container_config_no_bind_cwd(
    runner: Runner, tmp_path: Path, mocker: pytest_mock.MockFixture
):
    bind_path = tmp_path / "to_bind"
    mocker.patch("pathlib.Path.cwd", return_value=bind_path)
    container_command, _ = runner.process_container_config(
        participant_id="01", session_id="BL", bind_paths=[bind_path]
    )

    assert (
        f"--bind {bind_path.resolve()}:{bind_path.resolve()}:rw"
        not in container_command
    )


def test_process_container_config_no_bindpaths(runner: Runner):
    # smoke test for no bind paths
    runner.process_container_config(participant_id="01", session_id="BL")


class TestGenerateCliCommand:
    @pytest.mark.parametrize(
        "kwargs,expected_tokens",
        [
            (
                {"participant_id": "P01", "session_id": "1"},
                ["--participant-id", "P01", "--session-id", "1"],
            ),
            (
                {"participant_id": None, "session_id": "1"},
                ["--session-id", "1"],
            ),
        ],
    )
    def test_command(self, kwargs: dict, expected_tokens: list[str], runner: Runner):
        """Test that the CLI command has the expected tokens in order."""
        expected = [
            PROGRAM_NAME,
            runner.subcommand,
            "--study",
            str(runner.dpath_root),
            "--pipeline",
            runner.pipeline_name,
            "--pipeline-version",
            runner.pipeline_version,
            *expected_tokens,
        ]
        assert runner.generate_cli_command(**kwargs) == expected

    @pytest.mark.parametrize(
        "attr,value,expected_tokens",
        [
            ("pipeline_step", "step1", ["--pipeline-step", "step1"]),
            ("fpath_layout", "layout.json", ["--layout", "layout.json"]),
            ("keep_workdir", True, ["--keep-workdir"]),
            ("verbose", True, ["--verbose"]),
        ],
    )
    def test_optional_option(self, attr, value, expected_tokens, runner: Runner):
        """Test that an optional option is added to the command when set."""
        setattr(runner, attr, value)
        command = runner.generate_cli_command(participant_id="P01", session_id="1")
        i = command.index(expected_tokens[0])
        assert command[i : i + len(expected_tokens)] == expected_tokens
