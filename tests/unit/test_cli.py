"""Tests for the CLI."""

from __future__ import annotations

import importlib
import inspect
import logging
import shlex
from pathlib import Path

import pytest
import pytest_mock
import rich_click as click
from click.testing import CliRunner
from rich_click import UsageError

from nipoppy.cli.cli import cli
from nipoppy.cli.groups import OrderedAliasedGroupWithDotenv
from nipoppy.cli.options import check_at_most_one_flag_specified, study_option
from nipoppy.constants import TELEMETRY_ENV_VAR
from nipoppy.exceptions import ReturnCode
from tests.conftest import PASSWORD_FILE, list_cli_commands

runner = CliRunner()

# tuple of command/subcommands -> (module path, workflow class name)
COMMAND_WORKFLOW_MAP = {
    "init": ("nipoppy.workflows.dataset_init", "InitWorkflow"),
    "track-curation": ("nipoppy.workflows.track_curation", "TrackCurationWorkflow"),
    "reorg": ("nipoppy.workflows.dicom_reorg", "DicomReorgWorkflow"),
    "bidsify": ("nipoppy.workflows.bids_conversion", "BIDSificationRunner"),
    "process": ("nipoppy.workflows.processing_runner", "ProcessingRunner"),
    "track-processing": ("nipoppy.workflows.tracker", "PipelineTracker"),
    "extract": ("nipoppy.workflows.extractor", "ExtractionRunner"),
    "status": ("nipoppy.workflows.dataset_status", "StatusWorkflow"),
    "pipeline search": (
        "nipoppy.workflows.pipeline_store.search",
        "PipelineSearchWorkflow",
    ),
    "pipeline create": (
        "nipoppy.workflows.pipeline_store.create",
        "PipelineCreateWorkflow",
    ),
    "pipeline install": (
        "nipoppy.workflows.pipeline_store.install",
        "PipelineInstallWorkflow",
    ),
    "pipeline list": (
        "nipoppy.workflows.pipeline_store.list",
        "PipelineListWorkflow",
    ),
    "pipeline validate": (
        "nipoppy.workflows.pipeline_store.validate",
        "PipelineValidateWorkflow",
    ),
    "pipeline upload": (
        "nipoppy.workflows.pipeline_store.upload",
        "PipelineUploadWorkflow",
    ),
}

DEFAULT_VALUE_DUMMY_CLI = "default"


@pytest.fixture
def dummy_cli():
    @click.group(cls=OrderedAliasedGroupWithDotenv)
    def cli():
        pass

    @cli.command()
    @click.option("--test-param", default=DEFAULT_VALUE_DUMMY_CLI, envvar="TEST_PARAM")
    def subcommand_without_dataset(**params):
        print(params["test_param"])

    @cli.command()
    @click.option("--test-param", default=DEFAULT_VALUE_DUMMY_CLI, envvar="TEST_PARAM")
    @study_option
    def subcommand_with_dataset(**params):
        print(params["test_param"])

    return cli


def _assert_command_success(args):
    """Assert that the CLI command runs successfully."""
    result = runner.invoke(cli, args, catch_exceptions=False)
    assert result.exit_code == ReturnCode.SUCCESS, (
        f"Command failed: {args}\n{result.output}"
    )


@pytest.mark.parametrize(
    "command,workflow,expected_warning",
    [
        (
            [
                "init",
                "--dataset",
                "[tmp_path]/nipoppy_study",
            ],
            "nipoppy.workflows.dataset_init.InitWorkflow",
            (
                "The --dataset flag will be deprecated in a future version of Nipoppy. "
                "Use the --study flag instead."
            ),
        ),
        (
            [
                "process",
                "--study",
                "[tmp_path]/nipoppy_study",
                "--pipeline",
                "fake_pipeline",
                "--write-list",
                "[tmp_path]/subcohort.txt",
            ],
            "nipoppy.workflows.processing_runner.ProcessingRunner",
            (
                "The --write-list option is deprecated and will be removed in a future "
                "version. Use --write-subcohort instead."
            ),
        ),
    ],
)
@pytest.mark.no_xdist
def test_dep_params(
    command: str,
    workflow: str,
    expected_warning,
    tmp_path: Path,
    mocker: pytest_mock.MockFixture,
    caplog: pytest.LogCaptureFixture,
):
    mocker.patch(f"{workflow}.run")
    command = shlex.join(command).replace("[tmp_path]", str(tmp_path))
    result = runner.invoke(cli, command, catch_exceptions=False)

    assert any(
        [
            expected_warning in record.message and record.levelno == logging.WARNING
            for record in caplog.records
        ]
    )
    assert result.exit_code == ReturnCode.SUCCESS


@pytest.mark.no_xdist
def test_study_and_dataset_mutually_exclusive(
    tmp_path: Path,
):
    """Test that providing both --study and --dataset raises an error."""
    with pytest.raises(
        UsageError, match="Cannot specify more than one of: --study, --dataset."
    ):
        runner.invoke(
            cli,
            [
                "init",
                "--study",
                f"{tmp_path}/study1",
                "--dataset",
                f"{tmp_path}/study2",
            ],
            catch_exceptions=False,
            standalone_mode=False,
        )


@pytest.mark.parametrize(
    ("cli_args", "expected_match"),
    [
        (
            ["--flag1", "1", "--flag2", "2"],
            "Cannot specify more than one of: --flag1, --flag2.",
        ),
        (
            ["--flag1", "1", "--flag2", "2", "--flag3", "3"],
            "Cannot specify more than one of: --flag1, --flag2, --flag3.",
        ),
    ],
)
def test_check_at_most_one_flag_specified(cli_args: list[str], expected_match: str):
    """Test that an error is raised when more than one flag is specified."""

    @click.command()
    @click.option("--flag1")
    @click.option("--flag2", "renamed")
    @click.option("--flag3")
    def cmd(**kwargs):
        check_at_most_one_flag_specified("--flag1", "--flag2", "--flag3")

    with pytest.raises(UsageError, match=expected_match):
        runner.invoke(cmd, cli_args, catch_exceptions=False, standalone_mode=False)


@pytest.mark.parametrize(
    "cli_args",
    [[], ["--flag1", "1"], ["--flag2", "2"]],
)
def test_check_at_most_one_flag_specified_no_error(cli_args: list[str]):
    """Test that no error is raised when at most one flag is specified."""

    @click.command()
    @click.option("--flag1")
    @click.option("--flag2", "renamed")
    def cmd(**kwargs):
        check_at_most_one_flag_specified("--flag1", "--flag2")

    result = runner.invoke(cmd, cli_args, catch_exceptions=False, standalone_mode=False)
    assert result.exception is None


def test_check_at_most_one_flag_specified_undeclared_flag():
    """Test that an error is raised when a flag is not declared by the command."""

    @click.command()
    @click.option("--flag1")
    def cmd(**kwargs):
        check_at_most_one_flag_specified("--flag1", "--undeclared")

    with pytest.raises(
        ValueError, match="Flag '--undeclared' not declared by command 'cmd'."
    ):
        runner.invoke(cmd, [], catch_exceptions=False, standalone_mode=False)


@pytest.mark.no_xdist
@pytest.mark.parametrize("command", ["bidsify", "process", "extract"])
def test_write_subcohort_and_write_list_mutually_exclusive(
    command: str, tmp_path: Path
):
    """Test that providing both --write-subcohort and --write-list raises an error."""
    with pytest.raises(
        UsageError,
        match="Cannot specify more than one of: --write-subcohort, --write-list.",
    ):
        runner.invoke(
            cli,
            [
                command,
                "--study",
                str(tmp_path),
                "--pipeline",
                "fake_pipeline",
                "--write-subcohort",
                f"{tmp_path}/subcohort.tsv",
                "--write-list",
                f"{tmp_path}/list.tsv",
            ],
            catch_exceptions=False,
            standalone_mode=False,
        )


@pytest.mark.no_xdist
@pytest.mark.parametrize("command", ["doughnut", "run", "track"])
def test_cli_deprecations(command, caplog: pytest.LogCaptureFixture):
    _assert_command_success(f"{command} -h")
    assert any(
        [
            (record.levelno == logging.WARNING and "is deprecated" in record.message)
            for record in caplog.records
        ]
    )


@pytest.mark.parametrize("trogon_installed", [True, False])
def test_cli_gui_visibility(monkeypatch, trogon_installed):
    import importlib
    import sys

    if not trogon_installed:
        monkeypatch.setitem(sys.modules, "trogon", None)

    import nipoppy.cli.cli as cli

    importlib.reload(cli)

    runner = CliRunner()
    result = runner.invoke(cli.cli, ["gui", "--help"])

    assert ("Open the Nipoppy terminal GUI. " in result.output) == trogon_installed


@pytest.mark.parametrize(
    (
        "command",
        "workflow",
    ),
    [
        (
            ["--help"],
            None,
        ),
        (
            [
                "init",
                "--study",
                "[mocked_dir]",
            ],
            "nipoppy.workflows.dataset_init.InitWorkflow",
        ),
        (
            [
                "track-curation",
                "--study",
                "[mocked_dir]",
            ],
            "nipoppy.workflows.track_curation.TrackCurationWorkflow",
        ),
        (
            [
                "reorg",
                "--study",
                "[mocked_dir]",
            ],
            "nipoppy.workflows.dicom_reorg.DicomReorgWorkflow",
        ),
        (
            [
                "bidsify",
                "--study",
                "[mocked_dir]",
                "--pipeline",
                "my_pipeline",
                "--pipeline-version",
                "1.0",
                "--pipeline-step",
                "step1",
            ],
            "nipoppy.workflows.bids_conversion.BIDSificationRunner",
        ),
        (
            [
                "process",
                "--study",
                "[mocked_dir]",
                "--pipeline",
                "my_pipeline",
                "--pipeline-version",
                "1.0",
            ],
            "nipoppy.workflows.processing_runner.ProcessingRunner",
        ),
        (
            [
                "track-processing",
                "--study",
                "[mocked_dir]",
                "--pipeline",
                "my_pipeline",
                "--pipeline-version",
                "1.0",
            ],
            "nipoppy.workflows.tracker.PipelineTracker",
        ),
        (
            [
                "extract",
                "--study",
                "[mocked_dir]",
                "--pipeline",
                "my_pipeline",
                "--pipeline-version",
                "1.0",
            ],
            "nipoppy.workflows.extractor.ExtractionRunner",
        ),
        (
            [
                "status",
                "--study",
                "[mocked_dir]",
            ],
            "nipoppy.workflows.dataset_status.StatusWorkflow",
        ),
        (
            [
                "pipeline",
                "search",
                "mriqc",
            ],
            "nipoppy.workflows.pipeline_store.search.PipelineSearchWorkflow",
        ),
        (
            [
                "pipeline",
                "search",
                "mriqc",
                "--type",
                "processing",
            ],
            "nipoppy.workflows.pipeline_store.search.PipelineSearchWorkflow",
        ),
        (
            [
                "pipeline",
                "search",
                "--password-file",
                str(PASSWORD_FILE),
            ],
            "nipoppy.workflows.pipeline_store.search.PipelineSearchWorkflow",
        ),
        (
            [
                "pipeline",
                "create",
                "--type",
                "processing",
                "[mocked_dir]",
            ],
            "nipoppy.workflows.pipeline_store.create.PipelineCreateWorkflow",
        ),
        (
            [
                "pipeline",
                "install",
                "--study",
                "[mocked_dir]",
                "zenodo.123456",
                "--skip-container",
            ],
            "nipoppy.workflows.pipeline_store.install.PipelineInstallWorkflow",
        ),
        (
            [
                "pipeline",
                "install",
                "--study",
                "[mocked_dir]",
                "zenodo.123456",
                "--password-file",
                str(PASSWORD_FILE),
            ],
            "nipoppy.workflows.pipeline_store.install.PipelineInstallWorkflow",
        ),
        (
            [
                "pipeline",
                "list",
                "--study",
                "[mocked_dir]",
            ],
            "nipoppy.workflows.pipeline_store.list.PipelineListWorkflow",
        ),
        (
            ["pipeline", "validate", "[mocked_dir]"],
            "nipoppy.workflows.pipeline_store.validate.PipelineValidateWorkflow",
        ),
        (
            [
                "pipeline",
                "upload",
                "[mocked_dir]",
                "--zenodo-id",
                "zenodo.123456",
                "--password-file",
                str(PASSWORD_FILE),
                "--community",
            ],
            "nipoppy.workflows.pipeline_store.upload.PipelineUploadWorkflow",
        ),
    ],
)
def test_cli_command(
    command: list[str],
    workflow: str | None,
    mocker: pytest_mock.MockerFixture,
    tmp_path: Path,
):
    """Test that the CLI commands run the expected workflows."""
    # Required for some Click commands to work properly
    mocked_dir = tmp_path.joinpath("mocked_dir")
    mocked_dir.mkdir(exist_ok=False)

    # Hack to inject the mocked directory into the command
    command = [arg.replace("[mocked_dir]", str(mocked_dir)) for arg in command]

    if workflow is not None:
        mocker.patch(f"{workflow}.run")
    _assert_command_success(command)


class TestTelemetryPrecedence:
    """Precedence chain: CLI > runtime env > study .env > user .env > unset."""

    def _invoke_status(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        mocker: pytest_mock.MockerFixture,
        *,
        user_dotenv: str | None = None,
        study_dotenv: str | None = None,
        env_val: str | None = None,
        flag: str | None = None,
    ) -> bool | None:
        dpath_home = tmp_path / "home"
        if user_dotenv is not None:
            fpath_user = dpath_home / ".nipoppy" / ".env"
            fpath_user.parent.mkdir(parents=True)
            fpath_user.write_text(f"{TELEMETRY_ENV_VAR}={user_dotenv}\n")

        dpath_study = tmp_path / "study"
        dpath_study.mkdir(exist_ok=True)
        if study_dotenv is not None:
            (dpath_study / ".env").write_text(f"{TELEMETRY_ENV_VAR}={study_dotenv}\n")

        monkeypatch.setenv("HOME", str(dpath_home))
        if env_val is None:
            monkeypatch.delenv(TELEMETRY_ENV_VAR, raising=False)
        else:
            monkeypatch.setenv(TELEMETRY_ENV_VAR, env_val)

        mocked_workflow_cls = mocker.patch(
            "nipoppy.workflows.dataset_status.StatusWorkflow"
        )
        args = ["status", "--study", str(dpath_study)]
        if flag is not None:
            args.append(flag)

        _assert_command_success(args)
        mocked_workflow_cls.assert_called_once()
        return mocked_workflow_cls.call_args.kwargs["telemetry"]

    def test_unset_passes_none(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        mocker: pytest_mock.MockerFixture,
        restore_environment,
    ):
        """With no flag, env var, or .env, telemetry defaults to None."""
        assert self._invoke_status(tmp_path, monkeypatch, mocker) is None

    def test_user_dotenv(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        mocker: pytest_mock.MockerFixture,
        restore_environment,
    ):
        """User ~/.nipoppy/.env sets telemetry when nothing higher overrides it."""
        assert (
            self._invoke_status(tmp_path, monkeypatch, mocker, user_dotenv="1") is True
        )

    def test_study_dotenv_overrides_user_dotenv(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        mocker: pytest_mock.MockerFixture,
        restore_environment,
    ):
        """Study .env takes precedence over user ~/.nipoppy/.env."""
        assert (
            self._invoke_status(
                tmp_path, monkeypatch, mocker, user_dotenv="1", study_dotenv="0"
            )
            is False
        )

    def test_env_overrides_dotenv(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        mocker: pytest_mock.MockerFixture,
        restore_environment,
    ):
        """Runtime env var takes precedence over study and user .env."""
        assert (
            self._invoke_status(
                tmp_path,
                monkeypatch,
                mocker,
                user_dotenv="0",
                study_dotenv="0",
                env_val="1",
            )
            is True
        )

    @pytest.mark.parametrize(
        "flag,env_val,expected",
        [("--no-telemetry", "1", False), ("--telemetry", "0", True)],
    )
    def test_cli_flag_overrides_env(
        self,
        flag: str,
        env_val: str,
        expected: bool,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        mocker: pytest_mock.MockerFixture,
        restore_environment,
    ):
        """CLI --telemetry/--no-telemetry overrides runtime env and .env files."""
        assert (
            self._invoke_status(
                tmp_path,
                monkeypatch,
                mocker,
                user_dotenv=env_val,
                study_dotenv=env_val,
                env_val=env_val,
                flag=flag,
            )
            is expected
        )

    def test_invalid_envvar_fails(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        restore_environment,
    ):
        """Invalid NIPOPPY_TELEMETRY_ENABLED value exits with Click error code 2."""
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.setenv(TELEMETRY_ENV_VAR, "boom")

        result = runner.invoke(cli, ["status", "--study", str(tmp_path)])

        assert result.exit_code == 2
        assert "not a valid boolean" in result.output

    @pytest.mark.parametrize(
        "command_args,workflow_path",
        [
            (
                ["status", "--study", "[dir]"],
                "nipoppy.workflows.dataset_status.StatusWorkflow",
            ),
            (
                ["process", "--study", "[dir]", "--pipeline", "p"],
                "nipoppy.workflows.processing_runner.ProcessingRunner",
            ),
            (
                ["track-curation", "--study", "[dir]"],
                "nipoppy.workflows.track_curation.TrackCurationWorkflow",
            ),
            (
                ["pipeline", "install", "--study", "[dir]", "[dir]"],
                "nipoppy.workflows.pipeline_store.install.PipelineInstallWorkflow",
            ),
            (
                ["pipeline", "search", "mriqc"],
                "nipoppy.workflows.pipeline_store.search.PipelineSearchWorkflow",
            ),
        ],
    )
    def test_workflows_forward_telemetry_flag(
        self,
        command_args: list[str],
        workflow_path: str,
        tmp_path: Path,
        mocker: pytest_mock.MockerFixture,
    ):
        """Concrete workflow classes accept and store telemetry from the CLI."""
        dpath = tmp_path / "dir"
        dpath.mkdir()
        args = [arg.replace("[dir]", str(dpath)) for arg in command_args] + [
            "--telemetry"
        ]
        captured = []

        def _capture_run(self):
            captured.append(self.telemetry)

        mocker.patch(f"{workflow_path}.run", _capture_run)
        _assert_command_success(args)

        assert captured == [True]


@pytest.mark.parametrize("command", list_cli_commands(cli))
def test_no_duplicated_flag(
    command: str,
    recwarn: pytest.WarningsRecorder,
):
    """Test that no duplicated flags are present in the CLI commands."""
    runner.invoke(cli, f"{command} --help", catch_exceptions=False)
    assert not any(
        "Remove its duplicate as parameters should be unique." in str(warning.message)
        for warning in recwarn
    )


@pytest.mark.parametrize(
    "command_name",
    list_cli_commands(cli, include_hidden=False, include_group=False),
)
def test_cli_params_match_workflows(command_name):
    ignored_params = {
        "name",  # not exposed to CLI
        "zenodo_api",  # instantiated by the CLI from other params
        "dpath_pipeline",  # positional arg in CLI
    }

    # get Click Command object
    module_path, workflow_name = COMMAND_WORKFLOW_MAP[command_name]
    command = cli
    for command_component in command_name.split(" "):
        command = command.get_command(None, command_component)

    # get workflow class
    module = importlib.import_module(module_path)
    workflow_class = getattr(module, workflow_name)

    params_workflow = {
        p.name
        for p in inspect.signature(workflow_class.__init__).parameters.values()
        if (
            p.name != "self"
            and not p.name.startswith("_")
            and p.name not in ignored_params
        )
    }
    params_command = {p.name for p in command.params}

    missing_params = params_workflow - params_command
    assert len(missing_params) == 0, (
        f"Command '{command_name}' is missing params {missing_params}"
        f" expected by {workflow_name}"
    )


@pytest.mark.parametrize(
    "subcommand,user_dotenv_content,study_dotenv_content,env_vars,cli_args,expected_parsed_param",  # noqa: E501
    [
        (
            "subcommand-with-dataset",
            "TEST_PARAM='user_dotenv'",
            "TEST_PARAM='study_dotenv'",
            {"TEST_PARAM": "env_var"},
            ["--test-param", "cli_arg"],
            "cli_arg",
        ),
        (
            "subcommand-with-dataset",
            "TEST_PARAM='user_dotenv'",
            "TEST_PARAM='study_dotenv'",
            {"TEST_PARAM": "env_var"},
            [],
            "env_var",
        ),
        (
            "subcommand-with-dataset",
            "TEST_PARAM='user_dotenv'",
            "TEST_PARAM='study_dotenv'",
            {},
            [],
            "study_dotenv",
        ),
        (
            "subcommand-with-dataset",
            "TEST_PARAM='user_dotenv'",
            "",
            {},
            [],
            "user_dotenv",
        ),
        (
            "subcommand-with-dataset",
            "TEST_PARAM='user_dotenv'",
            None,
            {},
            [],
            "user_dotenv",
        ),
        ("subcommand-with-dataset", "", None, {}, [], DEFAULT_VALUE_DUMMY_CLI),
        ("subcommand-with-dataset", None, None, {}, [], DEFAULT_VALUE_DUMMY_CLI),
        (
            "subcommand-without-dataset",
            "TEST_PARAM='user_dotenv'",
            "TEST_PARAM='study_dotenv'",  # ignored
            {},
            [],
            "user_dotenv",
        ),
    ],
)
def test_param_source_priority(
    dummy_cli: click.Group,
    subcommand: str,
    user_dotenv_content,
    study_dotenv_content,
    env_vars,
    cli_args,
    expected_parsed_param: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    restore_environment,
):
    dpath_root = tmp_path / "nipoppy_root"

    # user-level dotenv at ~/.nipoppy/.env
    dpath_home = tmp_path / "home"
    fpath_user_dotenv = dpath_home / ".nipoppy" / ".env"

    # study-level dotenv at [[NIPOPPY_DPATH_ROOT]]/.env
    fpath_study_dotenv = dpath_root / ".env"

    if user_dotenv_content is not None:
        fpath_user_dotenv.parent.mkdir(parents=True, exist_ok=True)
        fpath_user_dotenv.write_text(user_dotenv_content)

    if study_dotenv_content is not None:
        fpath_study_dotenv.parent.mkdir(parents=True, exist_ok=True)
        fpath_study_dotenv.write_text(study_dotenv_content)

    # set HOME so ~ expands to the test home directory
    monkeypatch.setenv("HOME", str(dpath_home))

    if subcommand == "subcommand-with-dataset":
        cli_args += ["--study", str(dpath_root)]

    results = runner.invoke(
        dummy_cli, [subcommand] + cli_args, env=env_vars, catch_exceptions=False
    )

    # get the last printed line which should be the parsed parameter value
    parsed_param = results.stdout.split()[-1].strip()

    assert parsed_param == expected_parsed_param


def test_param_source_priority_with_dataset_flag(
    dummy_cli: click.Group,
    tmp_path: Path,
):
    """Test that study-level .env is still loaded when using deprecated --dataset."""
    dpath_root = tmp_path / "nipoppy_root"
    fpath_study_dotenv = dpath_root / ".env"
    fpath_study_dotenv.parent.mkdir(parents=True, exist_ok=True)
    fpath_study_dotenv.write_text("TEST_PARAM='study_dotenv'")

    results = runner.invoke(
        dummy_cli,
        ["subcommand-with-dataset", "--dataset", str(dpath_root)],
        catch_exceptions=False,
    )
    parsed_param = results.stdout.split()[-1].strip()
    assert parsed_param == "study_dotenv"


@pytest.mark.parametrize(
    "command_name",
    list_cli_commands(cli, include_hidden=False, include_group=False),
)
def test_cli_show_envvar(command_name: str):
    # get Click Command object
    command = cli
    for command_component in command_name.split(" "):
        command = command.get_command(None, command_component)

    for param in command.params:
        if param.envvar is not None:
            assert param.show_envvar, (
                f"Parameter '{param.name}' in subcommand '{command_name}' has envvar "
                f"'{param.envvar}' but show_envvar is False. Set show_envvar to True "
                f"to display the env var in the help message."
            )


@pytest.mark.parametrize(
    "command_name",
    list_cli_commands(cli, include_hidden=False, include_group=False),
)
def test_cli_all_options_grouped(command_name: str):
    """Test that all non-hidden CLI options are assigned to an option group."""
    grouped_options = {
        opt
        for group in click.rich_click.OPTION_GROUPS["nipoppy *"]
        for opt in group["options"]
    }

    # get Click Command object
    command = cli
    for command_component in command_name.split(" "):
        command = command.get_command(None, command_component)

    for param in command.params:
        if isinstance(param, click.Option) and not param.hidden:
            assert any(opt in grouped_options for opt in param.opts), (
                f"Option {param.opts} of '{command_name}' is not in any option group."
            )
