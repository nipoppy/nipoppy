"""Tests for the HPCExecutor class."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import pytest_mock

from nipoppy.config.hpc import HpcConfig
from nipoppy.exceptions import ReturnCode
from nipoppy.utils.utils import get_pipeline_tag
from nipoppy.workflows.executor import Executor, WorkItem
from nipoppy.workflows.hpc_executor import HPCExecutor, SubmissionStatus


@pytest.fixture(scope="function")
def workflow(tmp_path: Path) -> SimpleNamespace:
    """Fake workflow with the attributes that HPCExecutor reads."""
    return SimpleNamespace(
        subcommand="process",
        dpath_root=tmp_path / "study",
        fpath_layout=None,
        pipeline_name="my_pipeline",
        pipeline_version="1.0.0",
        pipeline_step="step1",
        pipeline_step_config=SimpleNamespace(HPC_CONFIG_FILE=None),
        dpath_pipeline_bundle=tmp_path / "bundle",
        dpath_pipeline_work=tmp_path / "work",
        participant_id=None,
        session_id=None,
        keep_workdir=False,
        verbose=False,
        dry_run=False,
        study=SimpleNamespace(
            layout=SimpleNamespace(
                dpath_hpc=tmp_path / "hpc",
                dpath_logs=tmp_path / "logs",
                fpath_curation_status=tmp_path / "curation_status.tsv",
            ),
            config=SimpleNamespace(
                HPC_PREAMBLE=["module load x"], HPC_QUEUE_LIMIT=None
            ),
        ),
        generate_cli_command=lambda participant_id, session_id: [
            "nipoppy",
            "process",
            "--participant-id",
            str(participant_id),
            "--session-id",
            str(session_id),
        ],
        process_template_json=lambda template_json, **kwargs: template_json,
    )


@pytest.fixture(scope="function")
def executor(workflow: SimpleNamespace) -> HPCExecutor:
    return HPCExecutor(workflow, hpc_cluster="slurm")


@pytest.fixture(scope="function")
def mocked_hpc_submitter(mocker: pytest_mock.MockFixture) -> MagicMock:
    """Patch the HPCSubmitter class used by the executor."""
    return mocker.patch("nipoppy.workflows.hpc_executor.HPCSubmitter").return_value


class TestInit:
    def test_is_executor(self, executor: HPCExecutor):
        """Test that HPCExecutor is an instance of the Executor base class."""
        assert isinstance(executor, Executor)


class TestLoadHpcConfig:
    @pytest.mark.parametrize("hpc_config_data", [{}, {"CORES": "8", "MEMORY": "32G"}])
    def test_with_file(
        self,
        hpc_config_data: dict,
        executor: HPCExecutor,
        workflow: SimpleNamespace,
        tmp_path: Path,
        mocker: pytest_mock.MockFixture,
    ):
        """Test that the HPC config is loaded from file with substitutions processed."""
        fpath_hpc_config = tmp_path / "hpc_config.json"
        fpath_hpc_config.write_text(json.dumps(hpc_config_data))
        workflow.pipeline_step_config.HPC_CONFIG_FILE = fpath_hpc_config.name
        workflow.dpath_pipeline_bundle = tmp_path
        spy_process_template_json = mocker.spy(workflow, "process_template_json")

        hpc_config = executor._load_hpc_config()

        assert hpc_config == HpcConfig(**hpc_config_data)
        # make sure substitutions are processed
        spy_process_template_json.assert_called_once_with(hpc_config_data)

    def test_no_file(self, executor: HPCExecutor):
        """Test that an empty HpcConfig is returned when no HPC config file is set."""
        # HPC config file name in executor is None
        assert executor._load_hpc_config() == HpcConfig()


class TestBuildHpcSubmitter:
    def test_build_hpc_submitter(
        self, executor: HPCExecutor, workflow: SimpleNamespace
    ):
        """Test that HPCSubmitter is built from the workflow's paths and study config."""
        hpc_submitter = executor._build_hpc_submitter(HpcConfig())
        assert hpc_submitter.hpc_cluster == "slurm"
        assert hpc_submitter.dpath_root == workflow.dpath_root
        assert hpc_submitter.dpath_hpc == workflow.study.layout.dpath_hpc
        assert hpc_submitter.preamble == ["module load x"]


class TestExecute:
    def test_submit(
        self,
        executor: HPCExecutor,
        workflow: SimpleNamespace,
        mocked_hpc_submitter: MagicMock,
        mocker: pytest_mock.MockFixture,
    ):
        """Test that jobs are submitted with the workflow's commands and paths."""
        mocked_hpc_submitter.submit.return_value = 2

        items = [
            WorkItem("participant1", "session1"),
            WorkItem("participant2", "session2"),
        ]
        result = executor.execute(items)

        mocked_hpc_submitter.submit.assert_called_once_with(
            job_name=get_pipeline_tag(
                workflow.pipeline_name,
                workflow.pipeline_version,
                workflow.pipeline_step,
                workflow.participant_id,
                workflow.session_id,
            ),
            job_array_commands=[
                "nipoppy process --participant-id participant1 --session-id session1",
                "nipoppy process --participant-id participant2 --session-id session2",
            ],
            participant_ids=["participant1", "participant2"],
            session_ids=["session1", "session2"],
            dpath_work=workflow.dpath_pipeline_work,
            dpath_hpc_logs=workflow.study.layout.dpath_logs / "hpc",
            pipeline_name=workflow.pipeline_name,
            pipeline_version=workflow.pipeline_version,
            pipeline_step=workflow.pipeline_step,
            dry_run=workflow.dry_run,
        )
        assert result.return_code == ReturnCode.SUCCESS
        assert result._successes == dict.fromkeys(items, SubmissionStatus.SUBMITTED)
        assert result._failures == {}

    @pytest.mark.parametrize(
        "n_submitted,expected_return_code,expected_level,expected_message",
        [
            (3, ReturnCode.SUCCESS, "INFO", "Successfully submitted 3 HPC job(s)"),
            (
                2,
                ReturnCode.PARTIAL_SUCCESS,
                "WARNING",
                "Submitted 2 out of 3 HPC job(s); the HPC queue limit was reached",
            ),
            (0, ReturnCode.FAILURE, "ERROR", "Failed to submit HPC jobs"),
        ],
    )
    @pytest.mark.no_xdist
    def test_return_code(
        self,
        n_submitted: int,
        expected_return_code: ReturnCode,
        expected_level: str,
        expected_message: str,
        executor: HPCExecutor,
        mocked_hpc_submitter: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ):
        """Test SUCCESS / PARTIAL_SUCCESS / FAILURE depending on jobs submitted."""
        mocked_hpc_submitter.submit.return_value = n_submitted

        items = [WorkItem("p1", "s1"), WorkItem("p2", "s2"), WorkItem("p3", "s3")]
        result = executor.execute(items)

        assert result.return_code == expected_return_code
        assert result._successes == dict.fromkeys(
            items[:n_submitted], SubmissionStatus.SUBMITTED
        )
        assert result._failures == dict.fromkeys(
            items[n_submitted:], SubmissionStatus.NOT_SUBMITTED
        )
        assert any(
            record.levelname == expected_level and expected_message in record.message
            for record in caplog.records
        )

    def test_empty(self, executor: HPCExecutor, mocked_hpc_submitter: MagicMock):
        """Test that no items returns NO_PARTICIPANTS_OR_SESSIONS_TO_RUN, no submit."""
        result = executor.execute([])

        assert result.return_code == ReturnCode.NO_PARTICIPANTS_OR_SESSIONS_TO_RUN
        assert result._successes == {}
        assert result._failures == {}
        mocked_hpc_submitter.submit.assert_not_called()

    def test_keeps_input_order(
        self,
        executor: HPCExecutor,
        mocked_hpc_submitter: MagicMock,
    ):
        """Test that successes and failures keep the order of the input items."""
        mocked_hpc_submitter.submit.return_value = 2
        items = [WorkItem("p3", "s1"), WorkItem("p1", "s1"), WorkItem("p2", "s1")]

        result = executor.execute(items)

        assert list(result._successes) == items[:2]
        assert list(result._failures) == items[2:]
