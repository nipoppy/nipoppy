"""Tests for the Study class."""

from enum import Enum

import pytest
import pytest_mock

from nipoppy.config.pipeline import BasePipelineConfig
from nipoppy.config.schema import get_current_schema_version
from nipoppy.env import ConfigType, PipelineTypeEnum
from nipoppy.exceptions import ConfigError
from nipoppy.study import Study
from tests.conftest import get_config


def test_len(study: Study, mocker: pytest_mock.MockFixture):
    study.manifest = mocker.MagicMock()
    study.manifest.__len__.return_value = 5
    assert len(study) == 5


def test_config(study: Study, mocker: pytest_mock.MockFixture):
    config = get_config(dicom_dir_map_file="[[NIPOPPY_DPATH_ROOT]]")
    mocked_load = mocker.patch("nipoppy.study.Config.load", return_value=config)

    processed_config = study.config

    # test load
    mocked_load.assert_called_once_with(study.layout.fpath_config)

    # test placeholder replacement
    assert str(processed_config.DICOM_DIR_MAP_FILE) == str(study.layout.dpath_root)


def test_config_path_with_backslash(study: Study, mocker: pytest_mock.MockFixture):
    config = get_config(dicom_dir_map_file="[[NIPOPPY_DPATH_ROOT]]/map.tsv")
    mocker.patch("nipoppy.study.Config.load", return_value=config)
    # on Windows the path separator is a backslash, which must be escaped in JSON
    dpath_root = study.layout.dpath_root.parent / "dir\\with\\backslash"
    mocker.patch.object(study.layout, "dpath_root", new=dpath_root)

    processed_config = study.config

    assert str(processed_config.DICOM_DIR_MAP_FILE) == str(
        dpath_root.resolve() / "map.tsv"
    )


@pytest.mark.parametrize(
    "property_name,layout_attribute_name,tabular_class",
    [
        ("manifest", "fpath_manifest", "Manifest"),
        ("curation_status_table", "fpath_curation_status", "CurationStatusTable"),
        ("processing_status_table", "fpath_processing_status", "ProcessingStatusTable"),
    ],
)
def test_tabular_file_load(
    property_name,
    layout_attribute_name,
    tabular_class: str,
    study: Study,
    mocker: pytest_mock.MockFixture,
):
    fpath = study.layout.dpath_root / "tabular_file.tsv"
    mocker.patch.object(study.layout, layout_attribute_name, new=fpath)
    mocked_load = mocker.patch(f"nipoppy.study.{tabular_class}.load")

    # access the property
    getattr(study, property_name)

    mocked_load.assert_called_once_with(fpath)


@pytest.mark.parametrize(
    "pipeline_config_dicts,expected_pipeline_info",
    [
        (
            [],
            {
                PipelineTypeEnum.BIDSIFICATION: {},
                PipelineTypeEnum.PROCESSING: {},
                PipelineTypeEnum.EXTRACTION: {},
            },
        ),
        (
            [
                {
                    "NAME": "pipeline1",
                    "VERSION": "0.0.1",
                    "PIPELINE_TYPE": PipelineTypeEnum.BIDSIFICATION,
                    "SCHEMA_VERSION": get_current_schema_version(ConfigType.PIPELINE),
                },
                {
                    "NAME": "pipeline1",
                    "VERSION": "0.0.2",
                    "PIPELINE_TYPE": PipelineTypeEnum.BIDSIFICATION,
                    "SCHEMA_VERSION": get_current_schema_version(ConfigType.PIPELINE),
                },
                {
                    "NAME": "pipeline2",
                    "VERSION": "0.1.0",
                    "PIPELINE_TYPE": PipelineTypeEnum.PROCESSING,
                    "SCHEMA_VERSION": get_current_schema_version(ConfigType.PIPELINE),
                },
                {
                    "NAME": "pipeline3",
                    "VERSION": "1.0.0",
                    "PIPELINE_TYPE": PipelineTypeEnum.EXTRACTION,
                    "SCHEMA_VERSION": get_current_schema_version(ConfigType.PIPELINE),
                },
            ],
            {
                PipelineTypeEnum.BIDSIFICATION: {"pipeline1": ["0.0.1", "0.0.2"]},
                PipelineTypeEnum.PROCESSING: {"pipeline2": ["0.1.0"]},
                PipelineTypeEnum.EXTRACTION: {"pipeline3": ["1.0.0"]},
            },
        ),
    ],
)
def test_get_pipeline_map_info(
    study: Study,
    pipeline_config_dicts: list[dict],
    expected_pipeline_info: dict[str, list[str]],
):
    for pipeline_config_dict in pipeline_config_dicts:
        pipeline_config = BasePipelineConfig(**pipeline_config_dict)
        fpath_config = (
            study.layout.get_dpath_pipeline_bundle(
                pipeline_config.PIPELINE_TYPE,
                pipeline_config.NAME,
                pipeline_config.VERSION,
            )
            / study.layout.fname_pipeline_config
        )
        fpath_config.parent.mkdir(parents=True, exist_ok=True)
        fpath_config.write_text(pipeline_config.model_dump_json())

    pipeline_info = study._get_pipeline_info_map()

    assert pipeline_info == expected_pipeline_info


def test_get_pipeline_info_map_error(study: Study):
    fpath_config = (
        study.layout.get_dpath_pipeline_bundle(
            PipelineTypeEnum.BIDSIFICATION, "pipeline1", "0.0.1"
        )
        / study.layout.fname_pipeline_config
    )
    fpath_config.parent.mkdir(parents=True, exist_ok=True)
    fpath_config.write_text("invalid json")

    with pytest.raises(ConfigError, match="Error when loading pipeline config"):
        study._get_pipeline_info_map()


def test_get_installed_pipelines(
    study: Study,
    mocker: pytest_mock.MockFixture,
):
    pipeline_info_map = {
        PipelineTypeEnum.BIDSIFICATION: {"pipeline1": ["0.0.1", "0.0.2"]},
        PipelineTypeEnum.PROCESSING: {"pipeline2": ["0.1.0"]},
        PipelineTypeEnum.EXTRACTION: {"pipeline3": ["1.0.0"], "pipeline4": ["2.0.0"]},
    }
    mocker.patch.object(study, "_get_pipeline_info_map", return_value=pipeline_info_map)

    installed_pipelines = study.get_installed_pipelines()

    assert installed_pipelines == {
        "bidsification": {"pipeline1": ["0.0.1", "0.0.2"]},
        "processing": {"pipeline2": ["0.1.0"]},
        "extraction": {"pipeline3": ["1.0.0"], "pipeline4": ["2.0.0"]},
    }
    assert all(
        not isinstance(pipeline_type, Enum) for pipeline_type in installed_pipelines
    )
