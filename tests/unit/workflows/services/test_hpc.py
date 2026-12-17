"""Unit tests for HPCSubmitter."""

import shutil
import sys
from pathlib import Path

import pytest
import pytest_mock
from jinja2 import Environment, meta

from nipoppy.config.hpc import HpcConfig
from nipoppy.exceptions import LayoutError, WorkflowError
from nipoppy.utils.utils import DPATH_HPC, FPATH_HPC_TEMPLATE
from nipoppy.workflows.services.hpc import HPCSubmitter


@pytest.fixture
def hpc_config():
    """Fixture for HpcConfig."""
    return HpcConfig(
        ACCOUNT="test_account",
        TIME="01:00:00",
        MEMORY="4G",
    )


@pytest.fixture(scope="function")
def hpc_submitter(hpc_config: HpcConfig, tmp_path: Path) -> HPCSubmitter:
    """Fixture for HpcConfig."""
    dpath_hpc = tmp_path / "hpc"
    shutil.copytree(DPATH_HPC, dpath_hpc)

    hpc_submitter = HPCSubmitter(
        hpc_cluster="slurm",
        hpc_config=hpc_config,
        dpath_root="test",
        dpath_hpc=dpath_hpc,
        preamble=["module load some_module"],
        queue_limit=None,
    )
    return hpc_submitter


@pytest.fixture
def submit_kwargs(tmp_path: Path) -> dict:
    """Fixture for HPCSubmitter.submit() tests that don't care about kwargs."""
    return {
        "job_name": "my-job",
        "job_array_commands": ["echo test", "echo test2"],
        "participant_ids": ["P01", "P02"],
        "session_ids": ["S01", "S01"],
        "dpath_work": tmp_path / "work",
        "dpath_hpc_logs": tmp_path / "logs",
        "pipeline_name": "test-pipe",
        "pipeline_version": "1.0",
        "pipeline_step": "step1",
        "dry_run": False,
    }


@pytest.mark.parametrize(
    "preamble,expected_preamble,queue_limit,expected_queue_limit",
    [
        (["module load some_module"], ["module load some_module"], None, sys.maxsize),
        (None, [], 10, 10),
    ],
)
def test_hpc_submitter_initialization(
    preamble,
    expected_preamble,
    queue_limit,
    expected_queue_limit,
    hpc_config: HpcConfig,
    tmp_path: Path,
):
    """Test that HPCSubmitter can be initialized."""
    hpc_submitter = HPCSubmitter(
        hpc_cluster="slurm",
        hpc_config=hpc_config,
        dpath_root=tmp_path / "test_study",
        dpath_hpc=tmp_path / "hpc",
        preamble=preamble,
        queue_limit=queue_limit,
    )

    assert hpc_submitter.preamble == expected_preamble
    assert hpc_submitter.queue_limit == expected_queue_limit


def test_hpc_submitter_invalid_cluster(hpc_submitter: HPCSubmitter):
    hpc_submitter.hpc_cluster = "invalid"

    with pytest.raises(WorkflowError, match="Invalid HPC cluster type"):
        hpc_submitter._queue_adapter


def test_hpc_submitter_check_hpc_config(hpc_submitter: HPCSubmitter):
    """Test that HPCSubmitter can check HPC config correctly."""
    hpc_submitter.hpc_config = HpcConfig(CORES="8", MEMORY="32G")
    assert hpc_submitter._check_hpc_config() == {"CORES": "8", "MEMORY": "32G"}


@pytest.mark.no_xdist
def test_hpc_submitter_check_hpc_config_empty(
    hpc_submitter: HPCSubmitter, caplog: pytest.LogCaptureFixture
):
    """Test empty hpc config."""
    hpc_submitter.hpc_config = HpcConfig()
    hpc_submitter._check_hpc_config()
    assert (
        sum("HPC configuration is empty" in record.message for record in caplog.records)
        == 1
    )


@pytest.mark.no_xdist
def test_check_hpc_config_unused_vars(
    hpc_submitter: HPCSubmitter, caplog: pytest.LogCaptureFixture
):
    """Test that HPCSubmitter warns about unused HPC config variables."""
    hpc_submitter.hpc_config = HpcConfig(CORES="8", RANDOM_VAR="value")
    hpc_submitter._check_hpc_config()
    assert sum(
        [
            (
                ("Found variables in the HPC config that are unused" in record.message)
                and ("RANDOM_VAR" in record.message)
                and record.levelname == "WARNING"
            )
            for record in caplog.records
        ]
    )


@pytest.mark.parametrize(
    "queue_limit,n_jobs_in_queue,expected_max_jobs",
    [(10, 0, 10), (10, 4, 6), (5, 5, 0), (2, 3, 0), (0, 1, 0), (-1, 1, 0)],
)
def test_hpc_submitter_get_n_available_job_slots(
    queue_limit,
    n_jobs_in_queue,
    expected_max_jobs,
    hpc_submitter: HPCSubmitter,
    mocker: pytest_mock.MockerFixture,
):
    """Test HPCSubmitter._get_n_available_job_slots()."""
    mock_df = mocker.MagicMock()
    mock_df.__len__ = lambda _: n_jobs_in_queue

    hpc_submitter.queue_limit = queue_limit
    hpc_submitter._queue_adapter = mocker.MagicMock()
    hpc_submitter._queue_adapter.get_queue_status.return_value = mock_df

    max_jobs = hpc_submitter._get_n_available_job_slots()
    assert max_jobs == expected_max_jobs


def test_hpc_submitter_get_n_available_job_slots_pysqa_error(
    hpc_submitter: HPCSubmitter, mocker: pytest_mock.MockerFixture
):
    """Test that _get_n_available_job_slots() still runs on PySQA errors."""
    hpc_submitter._queue_adapter = mocker.MagicMock()
    hpc_submitter._queue_adapter.get_queue_status.side_effect = Exception("pysqa error")

    max_jobs = hpc_submitter._get_n_available_job_slots()
    assert isinstance(max_jobs, int)


@pytest.mark.parametrize(
    "hpc_type,hpc_command,queue_limit,n_available_job_slots",
    [("slurm", "sbatch", 10, 2), ("sge", "qsub", 1, 1)],
)
def test_hpc_submitter_submit(
    hpc_type: str,
    hpc_command: str,
    queue_limit: int,
    n_available_job_slots: int,
    hpc_submitter: HPCSubmitter,
    submit_kwargs: dict,
    mocker: pytest_mock.MockerFixture,
    caplog: pytest.LogCaptureFixture,
):
    """Test that HPCSubmitter can submit a job."""
    hpc_submitter.hpc_cluster = hpc_type
    hpc_submitter.queue_limit = queue_limit

    job_id = 12345
    mocked_check_output = mocker.patch(
        "pysqa.base.core.subprocess.check_output", return_value=str(job_id)
    )
    mocked_get_n_available_job_slots = mocker.patch.object(
        hpc_submitter, "_get_n_available_job_slots", return_value=n_available_job_slots
    )
    mocked_submit_job = mocker.patch.object(
        hpc_submitter._queue_adapter,
        "submit_job",
        wraps=hpc_submitter._queue_adapter.submit_job,
    )

    n_submitted_jobs = hpc_submitter.submit(**submit_kwargs)

    assert n_submitted_jobs == n_available_job_slots

    mocked_get_n_available_job_slots.assert_called_once()

    mocked_check_output.assert_called_once()
    args, _ = mocked_check_output.call_args
    # check first element of the first positional arg of the subprocess call
    assert args[0][0] == hpc_command

    mocked_submit_job.assert_called_once_with(
        queue=hpc_submitter.hpc_cluster,
        working_directory=str(submit_kwargs["dpath_work"]),
        command="",
        cores=0,
        NIPOPPY_HPC=hpc_submitter.hpc_cluster,
        NIPOPPY_JOB_NAME=submit_kwargs["job_name"],
        NIPOPPY_DPATH_LOGS=submit_kwargs["dpath_hpc_logs"],
        NIPOPPY_HPC_PREAMBLE_STRINGS=hpc_submitter.preamble,
        NIPOPPY_COMMANDS=submit_kwargs["job_array_commands"][:n_available_job_slots],
        NIPOPPY_DPATH_ROOT=hpc_submitter.dpath_root,
        NIPOPPY_PIPELINE_NAME=submit_kwargs["pipeline_name"],
        NIPOPPY_PIPELINE_VERSION=submit_kwargs["pipeline_version"],
        NIPOPPY_PIPELINE_STEP=submit_kwargs["pipeline_step"],
        NIPOPPY_PARTICIPANT_IDS=submit_kwargs["participant_ids"][
            :n_available_job_slots
        ],
        NIPOPPY_SESSION_IDS=submit_kwargs["session_ids"][:n_available_job_slots],
        **hpc_submitter._check_hpc_config(),
    )
    assert f"HPC job ID: {job_id}" in caplog.text

    template_ast = Environment().parse(FPATH_HPC_TEMPLATE.read_text())
    template_vars = meta.find_undeclared_variables(template_ast)
    nipoppy_args = [
        arg for arg in mocked_submit_job.call_args[1] if arg.startswith("NIPOPPY_")
    ]
    for arg in nipoppy_args:
        assert arg in template_vars, f"Variable {arg} not found in the template"


def test_hpc_submitter_submit_no_jobs(
    hpc_submitter: HPCSubmitter,
    submit_kwargs: dict,
    mocker: pytest_mock.MockerFixture,
):
    """Test that HPCSubmitter.submit() does not submit when there are no jobs."""
    mocker.patch.object(hpc_submitter, "_get_n_available_job_slots", return_value=0)
    mocked_submit_job = mocker.patch.object(hpc_submitter._queue_adapter, "submit_job")

    n_submitted_jobs = hpc_submitter.submit(**submit_kwargs)
    assert n_submitted_jobs == 0
    mocked_submit_job.assert_not_called()


def test_hpc_submitter_submit_creates_logdir(
    hpc_submitter: HPCSubmitter,
    submit_kwargs: dict,
    mocker: pytest_mock.MockerFixture,
):
    dpath_logs = submit_kwargs["dpath_hpc_logs"]

    mocker.patch.object(hpc_submitter._queue_adapter, "submit_job")

    # check that logs directory is created
    assert not (dpath_logs).exists()
    hpc_submitter.submit(**submit_kwargs)
    assert dpath_logs.exists()


@pytest.mark.parametrize(
    "write_job_script,expected_message",
    [(True, "Job script created at "), (False, "No job script found at ")],
)
@pytest.mark.no_xdist
def test_hpc_submitter_submit_logs_job_script(
    write_job_script: bool,
    expected_message,
    hpc_submitter: HPCSubmitter,
    submit_kwargs: dict,
    mocker: pytest_mock.MockFixture,
    caplog: pytest.LogCaptureFixture,
):
    def touch_job_script(*args, **kwargs):
        fpath_script = submit_kwargs["dpath_work"] / hpc_submitter.fname_job_script
        fpath_script.parent.mkdir(parents=True, exist_ok=True)
        fpath_script.touch()

    mocked_submit_job = mocker.patch.object(hpc_submitter._queue_adapter, "submit_job")
    if write_job_script:
        mocked_submit_job.side_effect = touch_job_script

    hpc_submitter.submit(**submit_kwargs)
    assert expected_message in caplog.text


@pytest.mark.no_xdist
def test_hpc_submitter_submit_no_job_id(
    hpc_submitter: HPCSubmitter,
    submit_kwargs: dict,
    mocker: pytest_mock.MockFixture,
    caplog: pytest.LogCaptureFixture,
):
    mocker.patch.object(hpc_submitter._queue_adapter, "submit_job", return_value=None)

    hpc_submitter.submit(**submit_kwargs)
    assert "HPC job ID" not in caplog.text


def test_hpc_submitter_submit_pysqa_error(
    hpc_submitter: HPCSubmitter, submit_kwargs: dict, mocker: pytest_mock.MockFixture
):
    def write_error_file(*args, **kwargs):
        fpath_error = submit_kwargs["dpath_work"] / hpc_submitter.fname_hpc_error
        fpath_error.parent.mkdir(parents=True, exist_ok=True)
        fpath_error.write_text("PYSQA ERROR\n")

    mocker.patch.object(
        hpc_submitter._queue_adapter, "submit_job", side_effect=write_error_file
    )
    with pytest.raises(
        RuntimeError, match="Error occurred while submitting the HPC job:\nPYSQA ERROR"
    ):
        hpc_submitter.submit(**submit_kwargs)


def test_hpc_submitter_submit_error_no_dir(
    hpc_submitter: HPCSubmitter, submit_kwargs: dict
):
    # remove the HPC config directory
    if hpc_submitter.dpath_hpc.exists():
        shutil.rmtree(hpc_submitter.dpath_hpc)
    assert not hpc_submitter.dpath_hpc.exists()

    with pytest.raises(
        LayoutError,
        match="The HPC directory with appropriate content needs to exist",
    ):
        hpc_submitter.submit(**submit_kwargs)
