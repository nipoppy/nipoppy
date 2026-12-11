"""Tests for the pipeline configuration class."""

from contextlib import nullcontext

import pytest
from pydantic import BaseModel, ValidationError

from nipoppy.config.pipeline import (
    BasePipelineConfig,
    BIDSificationPipelineConfig,
    ExtractionPipelineConfig,
    PipelineInfo,
    ProcessingPipelineConfig,
)
from nipoppy.config.pipeline_step import BasePipelineStepConfig
from nipoppy.config.schema import (
    EARLIEST_SCHEMA_VERSION,
    get_current_schema_version,
)
from nipoppy.env import ConfigType, PipelineTypeEnum

FIELDS_BASE_PIPELINE = [
    "NAME",
    "VERSION",
    "DESCRIPTION",
    "CONTAINER_INFO",
    "CONTAINER_CONFIG",
    "STEPS",
    "VARIABLES",
    "PIPELINE_TYPE",
    "SCHEMA_VERSION",
]
FIELDS_BIDS_PIPELINE = FIELDS_BASE_PIPELINE
FIELDS_PROC_PIPELINE = FIELDS_BASE_PIPELINE + ["BIDS_PATH_INJECTION_MAP"]
FIELDS_EXTRACTION_PIPELINE = FIELDS_BASE_PIPELINE + ["PROC_DEPENDENCIES"]
FIELDS_PIPELINE_INFO = ["NAME", "VERSION", "STEP"]


@pytest.fixture(scope="function")
def valid_data() -> dict:
    return {
        "NAME": "my_pipeline",
        "VERSION": "1.0.0",
        "SCHEMA_VERSION": get_current_schema_version(ConfigType.PIPELINE),
    }


@pytest.mark.parametrize(
    "model_class,extra_data,fields",
    [
        (BasePipelineConfig, {}, FIELDS_BASE_PIPELINE),
        (
            BIDSificationPipelineConfig,
            {"PIPELINE_TYPE": PipelineTypeEnum.BIDSIFICATION},
            FIELDS_BIDS_PIPELINE,
        ),
        (
            ProcessingPipelineConfig,
            {
                "PIPELINE_TYPE": PipelineTypeEnum.PROCESSING,
                "BIDS_PATH_INJECTION_MAP": {
                    "KEY1": {"extension": "nii.gz", "suffix": "T1w"}
                },
            },
            FIELDS_PROC_PIPELINE,
        ),
        (
            ExtractionPipelineConfig,
            {
                "PROC_DEPENDENCIES": [
                    PipelineInfo(NAME="my_pipeline", VERSION="1.0.0")
                ],
                "PIPELINE_TYPE": PipelineTypeEnum.EXTRACTION,
            },
            FIELDS_EXTRACTION_PIPELINE,
        ),
    ],
)
def test_fields(model_class, extra_data, fields, valid_data):
    config: BaseModel = model_class(**valid_data, **extra_data)
    for field in fields:
        assert hasattr(config, field)

    assert len(config.model_dump()) == len(fields)


def test_fields_pipeline_info():
    data = {
        "NAME": "my_pipeline",
        "VERSION": "1.0.0",
        "STEP": "step1",
    }
    config = PipelineInfo(**data)
    assert len(config.model_dump()) == len(FIELDS_PIPELINE_INFO)


@pytest.mark.parametrize("model_class", [BasePipelineConfig, PipelineInfo])
@pytest.mark.parametrize(
    "data",
    [{}, {"NAME": "my_pipeline"}, {"VERSION": "1.0.0"}],
)
def test_fields_missing_required(model_class, data):
    with pytest.raises(ValidationError):
        model_class(**data)


def test_schema_version_default_schema_version():
    config = BasePipelineConfig(NAME="my_pipeline", VERSION="1.2.3")
    assert config.SCHEMA_VERSION == EARLIEST_SCHEMA_VERSION


@pytest.mark.parametrize(
    "model_class",
    [
        ProcessingPipelineConfig,
        BIDSificationPipelineConfig,
        ExtractionPipelineConfig,
        PipelineInfo,
    ],
)
def test_fields_no_extra(model_class, valid_data):
    with pytest.raises(ValidationError):
        model_class(**valid_data, not_a_field="a")


def test_step_names_error_duplicate(valid_data):
    with pytest.raises(ValidationError, match="Found at least two steps with NAME"):
        BasePipelineConfig(
            **valid_data,
            STEPS=[
                {"NAME": "step1"},
                {"NAME": "step1"},
            ],
        )


def test_error_no_dependencies(valid_data):
    with pytest.raises(ValidationError, match="PROC_DEPENDENCIES is an empty list"):
        ExtractionPipelineConfig(
            **valid_data,
            PROC_DEPENDENCIES=[],
            PIPELINE_TYPE=PipelineTypeEnum.EXTRACTION,
        )


@pytest.mark.parametrize(
    "extra_data,pipeline_class,valid",
    [
        ({"PIPELINE_TYPE": "bidsification"}, BIDSificationPipelineConfig, True),
        ({"PIPELINE_TYPE": "processing"}, BIDSificationPipelineConfig, False),
        ({"PIPELINE_TYPE": "extraction"}, BIDSificationPipelineConfig, False),
        ({"PIPELINE_TYPE": "bidsification"}, ProcessingPipelineConfig, False),
        ({"PIPELINE_TYPE": "processing"}, ProcessingPipelineConfig, True),
        ({"PIPELINE_TYPE": "extraction"}, ProcessingPipelineConfig, False),
        (
            {
                "PIPELINE_TYPE": "bidsification",
                "PROC_DEPENDENCIES": [{"NAME": "", "VERSION": ""}],
            },
            ExtractionPipelineConfig,
            False,
        ),
        (
            {
                "PIPELINE_TYPE": "processing",
                "PROC_DEPENDENCIES": [{"NAME": "", "VERSION": ""}],
            },
            ExtractionPipelineConfig,
            False,
        ),
        (
            {
                "PIPELINE_TYPE": "extraction",
                "PROC_DEPENDENCIES": [{"NAME": "", "VERSION": ""}],
            },
            ExtractionPipelineConfig,
            True,
        ),
    ],
)
def test_error_pipeline_type(valid_data, extra_data, pipeline_class, valid):
    data = {**valid_data, **extra_data}
    with (
        pytest.raises(ValidationError, match="Expected pipeline type .* but got")
        if not valid
        else nullcontext()
    ):
        pipeline_class(**data)


@pytest.mark.parametrize(
    "injection_map,error_message",
    [
        (
            {"KEY1": {"return_value": "test"}},
            'Invalid entry for key "KEY1" in BIDS_PATH_INJECTION_MAP: "return_value" is a reserved keyword argument and cannot be set externally.',  # noqa: E501
        ),
        (
            {"123": {"extension": "nii.gz", "suffix": "T1w"}},
            'Invalid key "123" in BIDS_PATH_INJECTION_MAP: must only contain alphanumeric characters and underscores, and cannot start with a number or contain any spaces.',  # noqa: E501
        ),
    ],
)
def test_errors_bids_path_injection_map_invalid_keyword(
    injection_map, error_message, valid_data
):
    with pytest.raises(ValidationError, match=error_message):
        ProcessingPipelineConfig(
            **valid_data,
            PIPELINE_TYPE=PipelineTypeEnum.PROCESSING,
            BIDS_PATH_INJECTION_MAP=injection_map,
        )


def test_warning_if_duplicate_dependencies(valid_data):
    with pytest.raises(
        ValidationError,
        match="PROC_DEPENDENCIES contains duplicate entries for extraction pipeline",
    ):
        ExtractionPipelineConfig(
            **valid_data,
            PROC_DEPENDENCIES=[
                PipelineInfo(NAME="my_pipeline", VERSION="1.0.0", STEP="step1"),
                PipelineInfo(NAME="my_pipeline", VERSION="1.0.0", STEP="step1"),
            ],
            PIPELINE_TYPE=PipelineTypeEnum.EXTRACTION,
        )


def test_substitutions(valid_data):
    data = {
        **valid_data,
        "DESCRIPTION": "[[PIPELINE_NAME]] version [[PIPELINE_VERSION]]",
        "STEPS": [
            {
                "NAME": "step1",
                "INVOCATION_FILE": "[[PIPELINE_NAME]]-[[PIPELINE_VERSION]]/invocation.json",  # noqa: E501
                "DESCRIPTOR_FILE": "[[PIPELINE_NAME]]-[[PIPELINE_VERSION]]/descriptor.json",  # noqa: E501
            }
        ],
    }
    pipeline_config = BasePipelineConfig(**data)
    assert pipeline_config.DESCRIPTION == "my_pipeline version 1.0.0"
    assert (
        str(pipeline_config.STEPS[0].INVOCATION_FILE)
        == "my_pipeline-1.0.0/invocation.json"
    )


@pytest.mark.parametrize(
    "step_name,expected_name",
    [("step1", "step1"), ("step2", "step2"), (None, "step1")],
)
def test_get_step_config(valid_data, step_name, expected_name):
    pipeling_config = BasePipelineConfig(
        **valid_data,
        STEPS=[
            BasePipelineStepConfig(
                NAME="step1",
                INVOCATION_FILE="invocation-step1.json",
                DESCRIPTOR_FILE="descriptor-step1.json",
            ),
            BasePipelineStepConfig(
                NAME="step2",
                INVOCATION_FILE="invocation-step2.json",
                DESCRIPTOR_FILE="descriptor-step1.json",
            ),
        ],
    )

    assert pipeling_config.get_step_config(step_name).NAME == expected_name


def test_get_step_config_no_steps(valid_data):
    pipeline_config = BasePipelineConfig(**valid_data, STEPS=[])
    with pytest.raises(ValueError, match="No steps specified for pipeline"):
        pipeline_config.get_step_config()


def test_get_step_config_invalid(valid_data):
    pipeline_config = BasePipelineConfig(
        **valid_data,
        STEPS=[
            BasePipelineStepConfig(
                NAME="step1",
                INVOCATION_FILE="invocation-step1.json",
                DESCRIPTOR_FILE="descriptor-step1.json",
            ),
            BasePipelineStepConfig(
                NAME="step2",
                INVOCATION_FILE="invocation-step2.json",
                DESCRIPTOR_FILE="descriptor-step1.json",
            ),
        ],
    )
    with pytest.raises(ValueError, match="not found in pipeline"):
        pipeline_config.get_step_config("invalid_step")


@pytest.mark.parametrize(
    "name,version",
    [
        ("my_pipeline", "1.0.0"),
        ("my-pipeline", "v0.1.0"),
        ("Pipeline123", "24.1.1"),
        ("A_1-b", "0.1.0rc1"),
        ("freesurfer", "7.4.1-1"),
        ("fmriprep", "1.0.0-beta.1"),
    ],
)
def test_valid_name_and_version(valid_data, name, version):
    config = BasePipelineConfig(**{**valid_data, "NAME": name, "VERSION": version})
    assert config.NAME == name
    assert config.VERSION == version


@pytest.mark.parametrize(
    "field,invalid_value",
    [
        ("NAME", ""),
        ("NAME", "tool name"),
        ("NAME", "my.pipeline"),
        ("NAME", "."),
        ("NAME", ".."),
        ("NAME", "../outside"),
        ("NAME", "../../outside"),
        ("NAME", "sub/pipeline"),
        ("NAME", "sub\\pipeline"),
        ("NAME", "/abs/pipeline"),
        ("NAME", "my_pipeline\n"),
        ("VERSION", ""),
        ("VERSION", "not_a_version"),
        ("VERSION", " 1.0.0"),
        ("VERSION", "1.0.0 "),
        ("VERSION", "1.0.0\n"),
        ("VERSION", "."),
        ("VERSION", ".."),
        ("VERSION", "../1.0"),
        ("VERSION", "1.0/../../outside"),
        ("VERSION", "1.0\\outside"),
        ("VERSION", "/1.0"),
    ],
)
def test_invalid_name_or_version(valid_data, field, invalid_value):
    data = {**valid_data, field: invalid_value}
    with pytest.raises(ValidationError, match=f"Invalid pipeline {field}"):
        BasePipelineConfig(**data)
