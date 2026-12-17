"""Utilities for tests."""

from __future__ import annotations

import datetime
import os
from collections.abc import Generator
from pathlib import Path

import click
import numpy as np
import pandas as pd
import pytest
import pytest_mock
from fids.fids import create_fake_bids_dataset

from nipoppy.config.main import Config
from nipoppy.config.schema import get_current_schema_version
from nipoppy.constants import (
    NIPOPPY_DIR_NAME,
    TELEMETRY_ENV_VAR,
    ConfigType,
    PipelineTypeEnum,
    StrOrPathLike,
)
from nipoppy.layout import DatasetLayout
from nipoppy.logger import NipoppyLogger, get_logger
from nipoppy.study import Study
from nipoppy.tabular.curation_status import CurationStatusTable
from nipoppy.tabular.manifest import Manifest
from nipoppy.utils.bids import (
    participant_id_to_bids_participant_id,
    session_id_to_bids_session_id,
)
from nipoppy.utils.utils import save_json

FPATH_CONFIG = "global_config.json"
FPATH_MANIFEST = "manifest.tsv"
DPATH_TEST_DATA = Path(__file__).parent / "data"
TEST_PIPELINE = DPATH_TEST_DATA / "fmriprep-24.1.1"
PASSWORD_FILE = DPATH_TEST_DATA / "zenodo_password.txt"

ATTR_TO_REQUIRED_DPATH_MAP = {
    "dpath_bids": "bids",
    "dpath_derivatives": "derivatives",
    "dpath_sourcedata": "sourcedata",
    "dpath_src_tabular": "sourcedata/tabular",
    "dpath_post_reorg": "sourcedata/imaging/post_reorg",
    "dpath_pre_reorg": "sourcedata/imaging/pre_reorg",
    "dpath_downloads": "sourcedata/imaging/downloads",
    "dpath_code": "code",
    "dpath_pipelines": "pipelines",
    "dpath_containers": "containers",
    "dpath_scratch": "scratch",
    "dpath_pybids_db": "scratch/pybids_db",
    "dpath_work": "scratch/work",
    "dpath_logs": "logs",
    "dpath_tabular": "tabular",
    "dpath_assessments": "tabular/assessments",
}

ATTR_TO_DPATH_MAP = {
    **ATTR_TO_REQUIRED_DPATH_MAP,
    "dpath_hpc": "code/hpc",
    "dpath_nipoppy": ".nipoppy",
}

ATTR_TO_REQUIRED_FPATH_MAP = {
    "fpath_config": FPATH_CONFIG,
    "fpath_manifest": FPATH_MANIFEST,
}

ATTR_TO_FPATH_MAP = {
    **ATTR_TO_REQUIRED_FPATH_MAP,
    "fpath_curation_status": "sourcedata/imaging/curation_status.tsv",
    "fpath_processing_status": "derivatives/processing_status.tsv",
    "fpath_demographics": "tabular/demographics.tsv",
    "fpath_harmonized": "tabular/harmonized.tsv",
}

MOCKED_DATETIME = datetime.datetime(2024, 4, 4, 12, 34, 56, 789000)


@pytest.fixture()
def logger() -> Generator[NipoppyLogger]:
    """Fixture for NipoppyLogger instance."""
    return get_logger()


@pytest.fixture()
def datetime_fixture(
    mocker: pytest_mock.MockerFixture,
):
    """Mock the datetime module so that it produces predictable outputs.

    See https://stackoverflow.com/a/75591976 for mocking datetime.datetime.now
    """
    mocked_datetime = mocker.patch("nipoppy.utils.utils.datetime")
    mocked_datetime.datetime.now.return_value = MOCKED_DATETIME
    mocked_datetime.datetime.today.return_value = MOCKED_DATETIME
    yield mocked_datetime


@pytest.fixture(autouse=True)
def disable_telemetry(
    monkeypatch: pytest.MonkeyPatch,
    mocker: pytest_mock.MockerFixture,
):
    """Disable telemetry and interactive telemetry prompts during tests."""
    # setenv also undoes any change the code under test makes to this variable
    monkeypatch.setenv(TELEMETRY_ENV_VAR, "0")
    mocker.patch(
        "nipoppy.workflows.base.CONSOLE_STDOUT.confirm_with_timeout",
        return_value=None,
    )


@pytest.fixture()
def restore_environment():
    """Fixture to restore environment variables after a test."""
    environment_to_restore = os.environ.copy()
    yield
    os.environ.clear()
    os.environ.update(environment_to_restore)


def list_cli_commands(
    group: click.Group, prefix="", include_hidden=True, include_group=True
):
    """List all CLI commands recursively.

    Parameters
    ----------
    group : click.Group
        The Click group to list commands from.
    prefix : str, optional
        Prefix to add to command names (used for recursion), by default ""
    include_hidden : bool, optional
        Whether to include hidden commands, by default True
    include_group : bool, optional
        Whether to include group (parent) commands, by default True

    Returns
    -------
    list of str
        List of command names.
    """
    commands = []
    for name, cmd in group.commands.items():
        # Skip hidden commands like 'gui' if include_hidden is False
        if not include_hidden and hasattr(cmd, "hidden") and cmd.hidden:
            continue

        full_name = f"{prefix}{name}"
        if include_group or not isinstance(cmd, click.Group):
            commands.append(full_name)

        # If the command is itself a group, recurse
        if isinstance(cmd, click.Group):
            commands.extend(
                list_cli_commands(
                    cmd, prefix=f"{full_name} ", include_hidden=include_hidden
                )
            )
    return commands


def get_config(
    container_config=None,
    dicom_dir_map_file=None,
    dicom_dir_participant_first=None,
    substitutions=None,
    custom=None,
):
    """Create a valid Config object with all required parameters."""
    # everything empty by default
    if container_config is None:
        container_config = {}
    if substitutions is None:
        substitutions = {}
    if custom is None:
        custom = {}

    return Config(
        CONTAINER_CONFIG=container_config,
        DICOM_DIR_MAP_FILE=dicom_dir_map_file,
        DICOM_DIR_PARTICIPANT_FIRST=dicom_dir_participant_first,
        SUBSTITUTIONS=substitutions,
        CUSTOM=custom,
    )


def create_empty_dataset(dpath_root: Path):
    """Create an empty dataset with all required directory and files."""
    dpath_root.joinpath(NIPOPPY_DIR_NAME).mkdir(parents=True, exist_ok=True)
    for dpath in ATTR_TO_REQUIRED_DPATH_MAP.values():
        (dpath_root / dpath).mkdir(parents=True, exist_ok=True)
    for fpath in ATTR_TO_REQUIRED_FPATH_MAP.values():
        (dpath_root / fpath).touch()


def create_pipeline_config_files(
    dpath_pipelines: Path,
    bidsification_pipelines: list[dict] | None = None,
    processing_pipelines: list[dict] | None = None,
    extraction_pipelines: list[dict] | None = None,
):
    """Create pipeline bundles (inside subdirectories)."""
    for pipeline_config_list, pipeline_type in [
        (bidsification_pipelines, PipelineTypeEnum.BIDSIFICATION),
        (processing_pipelines, PipelineTypeEnum.PROCESSING),
        (extraction_pipelines, PipelineTypeEnum.EXTRACTION),
    ]:
        if pipeline_config_list is None:
            continue
        for pipeline_config in pipeline_config_list:
            pipeline_config["PIPELINE_TYPE"] = pipeline_type
            pipeline_config["SCHEMA_VERSION"] = get_current_schema_version(
                ConfigType.PIPELINE
            )
            fpath_config = (
                dpath_pipelines
                / pipeline_type.value
                / f"{pipeline_config['NAME']}-{pipeline_config['VERSION']}"
                / DatasetLayout.fname_pipeline_config
            )
            fpath_config.parent.mkdir(parents=True, exist_ok=True)
            save_json(pipeline_config, fpath_config)


def _process_participants_sessions(
    participants_and_sessions: dict[str, list[str]] | None = None,
    participant_ids: list[str] | None = None,
    session_ids: list[str] | dict[str, list[str]] | None = None,
):
    """Process participant/session arguments."""
    if participants_and_sessions is None:
        if participant_ids is None:
            participant_ids = ["01", "02"]
        if session_ids is None:
            session_ids = ["ses-BL", "ses-M12"]
        participants_and_sessions = {
            participant: session_ids for participant in participant_ids
        }
    return participants_and_sessions


def _fake_dicoms(  # noqa: C901
    dpath: StrOrPathLike,
    participants_and_sessions: dict[str, list[str]] | None = None,
    participant_ids: list[str] | None = None,
    session_ids: list[str] | None = None,
    n_images: int = 3,
    min_n_files_per_image: int = 1,
    max_n_files_per_image: int = 5,
    min_n_subdir_levels: int = 1,
    max_n_subdir_levels: int = 2,
    participant_first: bool = True,
    with_prefixes: bool = False,
    max_dname_dicom: int = 1000000,
    rng_seed: int = 3791,
):
    """Generate a fake dataset with raw DICOM files."""
    participants_and_sessions = _process_participants_sessions(
        participants_and_sessions, participant_ids, session_ids
    )

    if n_images < 1:
        raise ValueError("n_images must be at least 1")
    if min_n_files_per_image < 1:
        raise ValueError("min_n_files_per_image must be at least 1")
    if max_n_files_per_image < min_n_files_per_image:
        raise ValueError("max_n_files_per_image must be at least min_n_files_per_image")
    if min_n_subdir_levels < 0:
        raise ValueError("min_n_subdir_levels must be at least 0")
    if max_n_subdir_levels < min_n_subdir_levels:
        raise ValueError("max_n_subdir_levels must be at least min_n_subdir_levels")

    rng = np.random.default_rng(rng_seed)

    dpath: Path = Path(dpath)
    dpath.mkdir(parents=True, exist_ok=True)

    for participant_id, participant_session_ids in participants_and_sessions.items():
        if with_prefixes:
            participant_id = participant_id_to_bids_participant_id(participant_id)
        for session_id in participant_session_ids:
            if with_prefixes:
                session_id = session_id_to_bids_session_id(session_id)
            if participant_first:
                dpath_dicom_parent = dpath / participant_id / session_id
            else:
                dpath_dicom_parent = dpath / session_id / participant_id

            for i_image in range(n_images):
                n_subdir_levels = rng.integers(
                    min_n_subdir_levels, max_n_subdir_levels, endpoint=True
                )
                n_files = rng.integers(
                    min_n_files_per_image, max_n_files_per_image, endpoint=True
                )

                dpath_dicom = dpath_dicom_parent
                dnames_dicom = []
                for _ in range(n_subdir_levels):
                    dname_dicom = str(rng.integers(max_dname_dicom))
                    dpath_dicom = dpath_dicom / dname_dicom
                    dnames_dicom.append(dname_dicom)

                dpath_dicom.mkdir(parents=True, exist_ok=True)
                for i_file in range(n_files):
                    i_file_str = str(i_file).zfill(len(str(n_files)))
                    fpath_dicom = dpath_dicom / f"{i_image}-{i_file_str}.dcm"
                    fpath_dicom.touch()


def fake_dicoms_downloaded(
    dpath: StrOrPathLike,
    participants_and_sessions: dict[str, list[str]] | None = None,
    participant_ids: list[str] | None = None,
    session_ids: list[str] | None = None,
    n_images: int = 3,
    min_n_files_per_image: int = 1,
    max_n_files_per_image: int = 5,
    min_n_subdir_levels: int = 1,
    max_n_subdir_levels: int = 2,
    participant_first: bool = True,
    max_dname_dicom: int = 1000000,
    rng_seed: int = 3791,
):
    """Create fake set of downloaded (unorganized) DICOM files."""
    _fake_dicoms(
        dpath=dpath,
        participants_and_sessions=participants_and_sessions,
        participant_ids=participant_ids,
        session_ids=session_ids,
        n_images=n_images,
        min_n_files_per_image=min_n_files_per_image,
        max_n_files_per_image=max_n_files_per_image,
        min_n_subdir_levels=min_n_subdir_levels,
        max_n_subdir_levels=max_n_subdir_levels,
        participant_first=participant_first,
        max_dname_dicom=max_dname_dicom,
        rng_seed=rng_seed,
    )


def fake_dicoms_organized(
    dpath: StrOrPathLike,
    participants_and_sessions: dict[str, list[str]] | None = None,
    participant_ids: list[str] | None = None,
    session_ids: list[str] | None = None,
    n_images: int = 3,
    min_n_files_per_image: int = 1,
    max_n_files_per_image: int = 5,
    participant_first: bool = True,
    max_dname_dicom: int = 1000000,
    rng_seed: int = 3791,
):
    """Create fake set of organized DICOM files."""
    _fake_dicoms(
        dpath=dpath,
        participants_and_sessions=participants_and_sessions,
        participant_ids=participant_ids,
        session_ids=session_ids,
        n_images=n_images,
        min_n_files_per_image=min_n_files_per_image,
        max_n_files_per_image=max_n_files_per_image,
        min_n_subdir_levels=0,
        max_n_subdir_levels=0,
        participant_first=participant_first,
        with_prefixes=True,
        max_dname_dicom=max_dname_dicom,
        rng_seed=rng_seed,
    )


def prepare_dataset(
    participants_and_sessions_manifest: dict[str, list[str]],
    participants_and_sessions_downloaded: dict[str, list[str]] | None = None,
    participants_and_sessions_organized: dict[str, list[str]] | None = None,
    participants_and_sessions_bidsified: dict[str, list[str]] | None = None,
    dpath_downloaded: StrOrPathLike | None = None,
    dpath_organized: StrOrPathLike | None = None,
    dpath_bidsified: StrOrPathLike | None = None,
):
    """Create dummy imaging files for testing the DICOM-to-BIDS conversion process."""
    # create the manifest
    data_manifest = []
    for participant_id in participants_and_sessions_manifest:
        for session_id in participants_and_sessions_manifest[participant_id]:
            data_manifest.append(
                {
                    Manifest.col_participant_id: participant_id,
                    Manifest.col_session_id: session_id,
                    Manifest.col_visit_id: session_id,
                    Manifest.col_datatype: [],
                }
            )
    manifest = Manifest(data_manifest)

    # create fake downloaded DICOMs
    if (
        participants_and_sessions_downloaded is not None
        and dpath_downloaded is not None
    ):
        fake_dicoms_downloaded(
            dpath_downloaded,
            participants_and_sessions_downloaded,
        )

    # create fake organized DICOMs
    if participants_and_sessions_organized is not None and dpath_organized is not None:
        fake_dicoms_organized(
            dpath_organized,
            participants_and_sessions_organized,
        )

    # create fake BIDS dataset
    if participants_and_sessions_bidsified is not None and dpath_bidsified is not None:
        for participant_id, session_ids in participants_and_sessions_bidsified.items():
            create_fake_bids_dataset(
                Path(dpath_bidsified),
                subjects=participant_id,
                sessions=session_ids,
                datatypes=["anat"],
            )

    return manifest


def check_curation_status_table(
    table: CurationStatusTable,
    participants_and_sessions_manifest,
    participants_and_sessions_downloaded,
    participants_and_sessions_organized,
    participants_and_sessions_bidsified,
):
    """Check that a curation status table has the corrected status values."""
    for participant_id in participants_and_sessions_manifest:
        for session_id in participants_and_sessions_manifest[participant_id]:
            for col, participants_and_sessions_true in {
                table.col_in_pre_reorg: participants_and_sessions_downloaded,
                table.col_in_post_reorg: participants_and_sessions_organized,
                table.col_in_bids: participants_and_sessions_bidsified,
            }.items():
                status: pd.Series = table.loc[
                    (table[table.col_participant_id] == participant_id)
                    & (table[table.col_session_id] == session_id),
                    col,
                ]

                assert len(status) == 1
                status = status.iloc[0]

                assert status == (
                    participant_id in participants_and_sessions_true
                    and session_id in participants_and_sessions_true[participant_id]
                )


@pytest.fixture
def study(tmp_path: Path) -> Study:
    """Create a fixture Study instance to use in tests."""
    dpath_root = tmp_path / "my_study"
    return Study(layout=DatasetLayout(dpath_root=dpath_root))


def _set_up_substitution_testing(_object, mocker: pytest_mock.MockerFixture):
    return mocker.patch.object(
        _object, "process_template_json", side_effect=_object.process_template_json
    )
