"""Tests for PipelineInfoWorkflow."""

import re
from pathlib import Path

import pytest

from nipoppy.env import PipelineTypeEnum
from nipoppy.pipeline_source import save_pipeline_source
from nipoppy.workflows.pipeline_store.info import PipelineInfoWorkflow
from tests.conftest import (
    create_empty_dataset,
    create_pipeline_config_files,
    get_config,
)


@pytest.fixture()
def workflow(tmp_path: Path):
    dpath_root = tmp_path / "my_dataset"
    create_empty_dataset(dpath_root)
    workflow = PipelineInfoWorkflow(dpath_root, pipeline_name="my_pipeline")
    workflow.study.config = get_config()
    create_pipeline_config_files(
        workflow.study.layout.dpath_pipelines,
        bidsification_pipelines=[
            {
                "NAME": "my_bids_pipeline",
                "VERSION": "1.0.0",
                "STEPS": [
                    {
                        "DESCRIPTOR_FILE": "descriptor.json",
                        "INVOCATION_FILE": "invocation.json",
                    }
                ],
            }
        ],
        processing_pipelines=[
            {
                "NAME": "my_pipeline",
                "VERSION": "1.0.0",
                "STEPS": [
                    {
                        "NAME": "step1",
                        "DESCRIPTOR_FILE": "descriptor1.json",
                        "INVOCATION_FILE": "invocation1.json",
                        "HPC_CONFIG_FILE": "hpc1.json",
                        "TRACKER_CONFIG_FILE": "tracker1.json",
                        "PYBIDS_IGNORE_FILE": "ignore1.json",
                    },
                    {
                        "NAME": "step2",
                        "DESCRIPTOR_FILE": "descriptor2.json",
                        "INVOCATION_FILE": "invocation2.json",
                    },
                ],
            }
        ],
    )
    return workflow


# (label in the log output, file name) for the files in the fixture's pipeline
CONFIG_FILES = [
    ("Config", "config.json"),
    ("Descriptor", "descriptor1.json"),
    ("Invocation", "invocation1.json"),
    ("HPC config", "hpc1.json"),
    ("Tracker config", "tracker1.json"),
    ("PyBIDS ignore", "ignore1.json"),
    ("Descriptor", "descriptor2.json"),
    ("Invocation", "invocation2.json"),
]


@pytest.mark.no_xdist
def test_run_all_config_files(
    workflow: PipelineInfoWorkflow, caplog: pytest.LogCaptureFixture
):
    """Test that all file paths from all steps are shown, and only those set."""
    workflow.run()

    assert re.search("Step: .*step1", caplog.text)
    assert re.search("Step: .*step2", caplog.text)
    for label, fname in CONFIG_FILES:
        assert re.search(
            f"{label}: .*processing/my_pipeline-1.0.0/{fname}", caplog.text
        )
    # only step1 sets these
    assert caplog.text.count("HPC config:") == 1
    assert caplog.text.count("Tracker config:") == 1
    assert caplog.text.count("PyBIDS ignore:") == 1


@pytest.mark.no_xdist
def test_run_absolute_paths(
    workflow: PipelineInfoWorkflow,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    """Test that paths are absolute if the working directory is outside the study."""
    dpath_outside = tmp_path / "outside_dataset"
    dpath_outside.mkdir()
    monkeypatch.chdir(dpath_outside)

    workflow.run()

    for label, _ in CONFIG_FILES:
        assert f"{label}: {workflow.study.layout.dpath_root}" in caplog.text


@pytest.mark.no_xdist
def test_run_relative_paths(
    workflow: PipelineInfoWorkflow,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    """Test that paths are relative if the working directory is inside the study."""
    monkeypatch.chdir(workflow.study.layout.dpath_root)

    workflow.run()

    for label, _ in CONFIG_FILES:
        assert f"{label}: " in caplog.text
        assert f"{label}: {workflow.study.layout.dpath_root}" not in caplog.text


@pytest.mark.no_xdist
def test_run_other_pipeline_type(
    workflow: PipelineInfoWorkflow, caplog: pytest.LogCaptureFixture
):
    """Test that pipelines that are not processing pipelines are found."""
    workflow.pipeline_name = "my_bids_pipeline"

    workflow.run()

    assert "my_bids_pipeline 1.0.0 (bidsification)" in caplog.text


@pytest.mark.no_xdist
def test_run_variables_not_set(
    workflow: PipelineInfoWorkflow, caplog: pytest.LogCaptureFixture
):
    """Test that pipeline variables do not need to be set."""
    # replicate the state right after "nipoppy pipeline install": variables are null
    workflow.study.config.PIPELINE_VARIABLES.set_variables(
        PipelineTypeEnum.PROCESSING, "my_pipeline", "1.0.0", {"MY_VAR": None}
    )

    workflow.run()

    assert "my_pipeline 1.0.0 (processing)" in caplog.text


@pytest.mark.parametrize(
    "method,args",
    [
        ("get_participants_sessions_to_run", (None, None)),
        ("run_single", (None, None)),
    ],
)
def test_loop_methods_not_implemented(workflow: PipelineInfoWorkflow, method, args):
    """Test that the unused participant/session loop methods raise."""
    with pytest.raises(NotImplementedError, match="no participant and session loop"):
        getattr(workflow, method)(*args)


@pytest.mark.no_xdist
def test_run_source_unknown(
    workflow: PipelineInfoWorkflow, caplog: pytest.LogCaptureFixture
):
    workflow.run()

    assert "Source: unknown" in caplog.text


@pytest.mark.parametrize("modified", [False, True])
@pytest.mark.no_xdist
def test_run_source(
    workflow: PipelineInfoWorkflow,
    modified: bool,
    caplog: pytest.LogCaptureFixture,
):
    dpath_bundle = workflow.study.layout.get_dpath_pipeline_bundle(
        PipelineTypeEnum.PROCESSING, "my_pipeline", "1.0.0"
    )
    save_pipeline_source(
        workflow.study.layout.fpath_pipeline_source,
        pipeline_name="my_pipeline",
        pipeline_version="1.0.0",
        source="zenodo.123456",
        dpath_bundle=dpath_bundle,
    )
    if modified:
        (dpath_bundle / "invocation1.json").write_text("{}")

    workflow.run()

    assert "Source: zenodo.123456" in caplog.text
    if modified:
        assert "Modified since installation: invocation1.json" in caplog.text
    else:
        assert "Modified since installation" not in caplog.text
