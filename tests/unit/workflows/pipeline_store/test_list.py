"""Tests for PipelineListWorkflow."""

import logging
from pathlib import Path

import pytest
import pytest_mock

from nipoppy.env import PipelineTypeEnum
from nipoppy.logger import emphasize
from nipoppy.workflows.pipeline_store.list import PipelineListWorkflow
from tests.conftest import create_empty_dataset


@pytest.fixture()
def workflow(tmp_path: Path):
    dpath_root = tmp_path / "my_dataset"
    workflow = PipelineListWorkflow(dpath_root)
    create_empty_dataset(dpath_root)
    return workflow


@pytest.mark.parametrize(
    "pipeline_info",
    [
        {"pipeline1": ["0.0.1", "0.0.2"], "pipeline2": ["0.1.0"]},
        {"pipeline1": ["0.0.1"]},
    ],
)
@pytest.mark.parametrize(
    "pipeline_type",
    [
        PipelineTypeEnum.BIDSIFICATION,
        PipelineTypeEnum.PROCESSING,
        PipelineTypeEnum.EXTRACTION,
    ],
)
@pytest.mark.no_xdist
def test_log_pipeline_info(
    pipeline_type: PipelineTypeEnum,
    pipeline_info: dict[str, list[str]],
    workflow: PipelineListWorkflow,
    caplog: pytest.LogCaptureFixture,
):
    workflow._log_pipeline_info(pipeline_type, pipeline_info)
    assert len(caplog.records) == 1 + len(pipeline_info)
    assert caplog.records[0].message == emphasize(pipeline_type.value)
    for (pipeline_name, versions), log_record in zip(
        pipeline_info.items(), caplog.records[1:]
    ):
        assert pipeline_name in log_record.message
        for version in versions:
            assert version in log_record.message


@pytest.mark.parametrize(
    "pipeline_type",
    [
        PipelineTypeEnum.BIDSIFICATION,
        PipelineTypeEnum.PROCESSING,
        PipelineTypeEnum.EXTRACTION,
    ],
)
@pytest.mark.no_xdist
def test_log_pipeline_info_empty(
    pipeline_type: PipelineTypeEnum,
    workflow: PipelineListWorkflow,
    caplog: pytest.LogCaptureFixture,
):
    pipeline_info = {}
    workflow._log_pipeline_info(pipeline_type, pipeline_info)

    assert len(caplog.records) == 0


PIPELINE_INFO_MAP_SINGLE_TYPE = {
    PipelineTypeEnum.BIDSIFICATION: {
        "pipeline1": ["0.0.1", "0.0.2"],
        "pipeline2": ["0.1.0"],
    },
    PipelineTypeEnum.PROCESSING: {},
    PipelineTypeEnum.EXTRACTION: {},
}

PIPELINE_INFO_MAP_MULTIPLE_TYPES = {
    PipelineTypeEnum.BIDSIFICATION: {"pipeline1": ["0.0.1"]},
    PipelineTypeEnum.PROCESSING: {},
    PipelineTypeEnum.EXTRACTION: {"pipeline2": ["0.1.0", "0.2.0"]},
}


@pytest.mark.parametrize(
    "pipeline_info_map,expected_types",
    [
        (PIPELINE_INFO_MAP_SINGLE_TYPE, [PipelineTypeEnum.BIDSIFICATION]),
        (
            PIPELINE_INFO_MAP_MULTIPLE_TYPES,
            [PipelineTypeEnum.BIDSIFICATION, PipelineTypeEnum.EXTRACTION],
        ),
    ],
)
def test_run_main_calls_log_pipeline_info(
    pipeline_info_map: dict[PipelineTypeEnum, dict[str, list[str]]],
    expected_types: list[PipelineTypeEnum],
    workflow: PipelineListWorkflow,
    mocker: pytest_mock.MockFixture,
):
    mocked_get_pipeline_info_map = mocker.patch.object(
        workflow.study, "_get_pipeline_info_map", return_value=pipeline_info_map
    )
    mocked_log_pipeline_info = mocker.patch.object(workflow, "_log_pipeline_info")

    workflow.run_main()

    mocked_get_pipeline_info_map.assert_called_once()
    assert mocked_log_pipeline_info.call_count == len(expected_types)
    mocked_log_pipeline_info.assert_has_calls(
        [
            mocker.call(pipeline_type, pipeline_info_map[pipeline_type])
            for pipeline_type in expected_types
        ]
    )


@pytest.mark.parametrize(
    "pipeline_info_map,expected_record_count",
    [
        (PIPELINE_INFO_MAP_SINGLE_TYPE, 5),
        (PIPELINE_INFO_MAP_MULTIPLE_TYPES, 6),
    ],
)
@pytest.mark.no_xdist
def test_run_main_logs_info_messages(
    pipeline_info_map: dict[PipelineTypeEnum, dict[str, list[str]]],
    expected_record_count: int,
    workflow: PipelineListWorkflow,
    mocker: pytest_mock.MockFixture,
    caplog: pytest.LogCaptureFixture,
):
    mocker.patch.object(
        workflow.study, "_get_pipeline_info_map", return_value=pipeline_info_map
    )

    workflow.run_main()

    assert len(caplog.records) == expected_record_count
    assert (
        caplog.records[0].message
        == f"Checking pipelines installed in {workflow.study.layout.dpath_pipelines}"
    )
    assert "Pipelines can be installed with the " in caplog.records[-1].message


@pytest.mark.parametrize(
    "pipeline_info_map,expected_types,omitted_types",
    [
        (
            PIPELINE_INFO_MAP_SINGLE_TYPE,
            [PipelineTypeEnum.BIDSIFICATION],
            [PipelineTypeEnum.PROCESSING, PipelineTypeEnum.EXTRACTION],
        ),
        (
            PIPELINE_INFO_MAP_MULTIPLE_TYPES,
            [PipelineTypeEnum.BIDSIFICATION, PipelineTypeEnum.EXTRACTION],
            [PipelineTypeEnum.PROCESSING],
        ),
    ],
)
@pytest.mark.no_xdist
def test_run_main_omits_empty_pipeline_types(
    pipeline_info_map: dict[PipelineTypeEnum, dict[str, list[str]]],
    expected_types: list[PipelineTypeEnum],
    omitted_types: list[PipelineTypeEnum],
    workflow: PipelineListWorkflow,
    mocker: pytest_mock.MockFixture,
    caplog: pytest.LogCaptureFixture,
):
    mocker.patch.object(
        workflow.study, "_get_pipeline_info_map", return_value=pipeline_info_map
    )

    workflow.run_main()

    messages = [record.message for record in caplog.records]
    assert not any(record.levelno == logging.WARNING for record in caplog.records)
    for pipeline_type in expected_types:
        assert emphasize(pipeline_type.value) in messages
    for pipeline_type in omitted_types:
        assert emphasize(pipeline_type.value) not in messages


@pytest.mark.no_xdist
def test_run_main_no_pipelines(
    workflow: PipelineListWorkflow,
    mocker: pytest_mock.MockFixture,
    caplog: pytest.LogCaptureFixture,
):
    pipeline_info_map = {
        PipelineTypeEnum.BIDSIFICATION: {},
        PipelineTypeEnum.PROCESSING: {},
        PipelineTypeEnum.EXTRACTION: {},
    }
    mocked_get_pipeline_info_map = mocker.patch.object(
        workflow.study, "_get_pipeline_info_map", return_value=pipeline_info_map
    )
    mocked_log_pipeline_info = mocker.spy(workflow, "_log_pipeline_info")

    workflow.run_main()

    assert len(caplog.records) == 3
    assert (
        caplog.records[0].message
        == f"Checking pipelines installed in {workflow.study.layout.dpath_pipelines}"
    )
    assert caplog.records[1].levelno == logging.WARNING
    assert "No pipelines installed" in caplog.records[1].message
    assert "Pipelines can be installed with the " in caplog.records[2].message

    mocked_get_pipeline_info_map.assert_called_once()
    mocked_log_pipeline_info.assert_not_called()
