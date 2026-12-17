"""Tests for PipelineCreateWorkflow class."""

from pathlib import Path

import pytest
import pytest_mock

import nipoppy.workflows.pipeline_store.create
from nipoppy.env import PROGRAM_VERSION, PipelineTypeEnum
from nipoppy.exceptions import FileOperationError, WorkflowError
from nipoppy.pipeline_validation import check_pipeline_bundle
from nipoppy.utils.utils import TEMPLATE_PIPELINE_PATH, load_json
from nipoppy.workflows.pipeline_store.create import (
    PipelineCreateWorkflow,
    _get_hpc_updates_from_descriptor,
    _seconds_to_hms,
)
from tests.conftest import TEST_PIPELINE


def _has_same_JSON_content(a: Path, b: Path) -> bool:
    """Check if two files have the same JSON content."""
    return load_json(a, allow_json5=True) == load_json(b, allow_json5=True)


def _has_correct_JSON5_comment(path: Path) -> bool:
    """Check that the comment is preserved and that the substitution was applied."""
    content = path.read_text()
    return (
        (
            "// Nipoppy will apply string substitutions when this file is loaded"
            in content
        )
        and ("[[NIPOPPY_VERSION]]" not in content)
        and (PROGRAM_VERSION in content)
    )


@pytest.fixture(scope="function")
def target(tmp_path: Path) -> Path:
    """Fixture to provide a target directory for the tests."""
    return tmp_path / "target"


@pytest.fixture(scope="function")
def workflow(target: Path) -> PipelineCreateWorkflow:
    """Fixture to provide a PipelineCreateWorkflow instance for the tests."""
    return PipelineCreateWorkflow(
        pipeline_dir=target,
        type_=PipelineTypeEnum.PROCESSING,
    )


@pytest.mark.parametrize(
    "type_",
    [
        PipelineTypeEnum.BIDSIFICATION,
        PipelineTypeEnum.PROCESSING,
        PipelineTypeEnum.EXTRACTION,
    ],
)
def test_create(
    workflow: PipelineCreateWorkflow,
    type_: PipelineTypeEnum,
    recwarn: pytest.WarningsRecorder,
):
    """Test the creation of a pipeline bundle."""
    assert not workflow.pipeline_dir.exists()

    # Run the workflow
    workflow.type_ = type_
    workflow.run_main()

    check_pipeline_bundle(workflow.pipeline_dir)

    # Check the bundle content exists and is correct
    descriptor_file_path = workflow.pipeline_dir.joinpath("descriptor.json")
    assert descriptor_file_path.is_file()
    assert _has_same_JSON_content(
        descriptor_file_path,
        TEMPLATE_PIPELINE_PATH.joinpath("descriptor.json"),
    )

    invocation_file_path = workflow.pipeline_dir.joinpath("invocation.json5")
    assert invocation_file_path.is_file()
    # Cannot compare the content of the invocation.json file
    # because boutiques generates random arg values.
    # Instead, we compare the keys of the JSON object
    assert set(load_json(invocation_file_path, allow_json5=True).keys()) == {
        "basic_param2"
    }
    assert _has_correct_JSON5_comment(invocation_file_path)

    hpc_file_path = workflow.pipeline_dir.joinpath("hpc.json5")
    assert hpc_file_path.is_file()
    assert _has_same_JSON_content(
        hpc_file_path,
        TEMPLATE_PIPELINE_PATH.joinpath("hpc.json5"),
    )
    assert _has_correct_JSON5_comment(hpc_file_path)

    pipeline_config_file_path = workflow.pipeline_dir.joinpath("config.json")
    assert pipeline_config_file_path.is_file()
    assert _has_same_JSON_content(
        pipeline_config_file_path,
        TEMPLATE_PIPELINE_PATH.joinpath(f"config-{type_.value}.json5"),
    )
    assert load_json(pipeline_config_file_path, allow_json5=True)[
        "CONTAINER_CONFIG"
    ] == {
        "ENV_VARS": {},
        "BIND_PATHS": [],
        "ARGS": [],
    }
    assert _has_correct_JSON5_comment(pipeline_config_file_path)

    if type_ == PipelineTypeEnum.PROCESSING:
        tracker_file_path = workflow.pipeline_dir.joinpath("tracker.json5")
        assert tracker_file_path.is_file()
        assert _has_same_JSON_content(
            tracker_file_path,
            TEMPLATE_PIPELINE_PATH.joinpath("tracker.json5"),
        )
        assert _has_correct_JSON5_comment(tracker_file_path)

    assert not any("Unable to replace" in str(warning.message) for warning in recwarn)


def test_create_already_exists(workflow: PipelineCreateWorkflow):
    """Test the behavior when the target directory already exists."""
    workflow.pipeline_dir.mkdir(parents=True, exist_ok=True)
    assert workflow.pipeline_dir.exists()

    with pytest.raises(FileOperationError, match="Target directory .* already exists"):
        workflow.run_main()


def test_create_from_descriptor(
    workflow: PipelineCreateWorkflow, mocker: pytest_mock.MockerFixture
):
    """Test the behavior when the bundle is created from a descriptor."""
    source_descriptor = TEST_PIPELINE / "descriptor.json"
    spied_get_hpc_updates = mocker.spy(
        nipoppy.workflows.pipeline_store.create, "_get_hpc_updates_from_descriptor"
    )

    workflow.source_descriptor = source_descriptor
    workflow.run_main()

    check_pipeline_bundle(workflow.pipeline_dir)

    assert _has_same_JSON_content(
        workflow.pipeline_dir.joinpath("descriptor.json"), source_descriptor
    )

    assert set(
        load_json(
            workflow.pipeline_dir.joinpath("invocation.json5"), allow_json5=True
        ).keys()
    ) == {
        "bids_dir",
        "output_dir",
        "analysis_level",
    }

    descriptor = load_json(workflow.pipeline_dir.joinpath("descriptor.json"))
    spied_get_hpc_updates.assert_called_once_with(descriptor)

    config_file_path = workflow.pipeline_dir.joinpath("config.json")
    config = load_json(config_file_path, allow_json5=True)
    assert config["NAME"] == descriptor["name"]
    assert config["VERSION"] == descriptor["tool-version"]
    assert (
        config["CONTAINER_INFO"]["URI"]
        == "docker://nipreps/[[PIPELINE_NAME]]:[[PIPELINE_VERSION]]"
    )
    assert _has_correct_JSON5_comment(config_file_path)

    hpc_file_path = workflow.pipeline_dir.joinpath("hpc.json5")
    assert load_json(hpc_file_path, allow_json5=True) == {
        "ACCOUNT": "[[HPC_ACCOUNT_NAME]]",
        "TIME": "0:01:00",
        "CORES": "1",
        "MEMORY": "1G",
        "ARRAY_CONCURRENCY_LIMIT": "",
    }
    assert _has_correct_JSON5_comment(hpc_file_path)


@pytest.mark.parametrize(
    "seconds,expected",
    [
        (0.1, "0:00:01"),
        (59.1, "0:01:00"),
        (60, "0:01:00"),
        (2700, "0:45:00"),
        (3599.1, "1:00:00"),
        (3661.2, "1:01:02"),
        (5400, "1:30:00"),
        (90000, "25:00:00"),
    ],
)
def test_seconds_to_hms(seconds: float, expected: str):
    """Test converting seconds to H:MM:SS format."""
    assert _seconds_to_hms(seconds) == expected


@pytest.mark.parametrize(
    "descriptor,expected_updates",
    [
        pytest.param(
            {
                "suggested-resources": {
                    "cpu-cores": 20,
                    "ram": 40,
                    "nodes": 1,
                    "disk-space": 100,
                    "walltime-estimate": 2700,
                }
            },
            [
                (["TIME"], "0:45:00"),
                (["CORES"], "20"),
                (["MEMORY"], "40G"),
            ],
            id="all_fields_with_ignored",
        ),
        pytest.param(
            {"suggested-resources": {"ram": 4.5, "walltime-estimate": 5400}},
            [(["TIME"], "1:30:00"), (["MEMORY"], "5G")],
            id="fractional_ram_rounded_up",
        ),
        pytest.param(
            {"suggested-resources": {"ram": 0.5, "walltime-estimate": 0.1}},
            [(["TIME"], "0:00:01"), (["MEMORY"], "1G")],
            id="sub_unit_ram_and_walltime_rounded_up",
        ),
        pytest.param(
            {"suggested-resources": {"ram": 40.0, "walltime-estimate": 90000}},
            [(["TIME"], "25:00:00"), (["MEMORY"], "40G")],
            id="float_whole_ram_and_multiday_walltime",
        ),
        pytest.param(
            {
                "suggested-resources": {
                    "cpu-cores": 4,
                    "ram": 0,
                    "walltime-estimate": 0,
                }
            },
            [(["CORES"], "4")],
            id="zero_int_ram_and_walltime_skipped",
        ),
        pytest.param(
            {"suggested-resources": {"ram": 0.0, "walltime-estimate": 0.0}},
            [],
            id="zero_float_ram_and_walltime_skipped",
        ),
        pytest.param(
            {"suggested-resources": {"cpu-cores": 8}},
            [(["CORES"], "8")],
            id="only_cpu_cores",
        ),
        pytest.param(
            {"suggested-resources": {"nodes": 2, "disk-space": 50}},
            [],
            id="only_ignored_fields",
        ),
        pytest.param(
            {"suggested-resources": {}},
            [],
            id="empty_suggested_resources",
        ),
        pytest.param(
            {},
            [],
            id="missing_suggested_resources",
        ),
    ],
)
def test_get_hpc_updates_from_descriptor(
    descriptor: dict,
    expected_updates: list[tuple[list[str], str]],
):
    """Test extracting hpc.json5 updates from descriptor suggested-resources."""
    assert _get_hpc_updates_from_descriptor(descriptor) == expected_updates


@pytest.mark.parametrize(
    "file_content,exception_message",
    [
        ("", "Error validating the descriptor file .*:"),
        ("{}", "Descriptor file .* is invalid:"),
    ],
)
def test_create_invalid_descriptor(
    tmp_path: Path,
    workflow: PipelineCreateWorkflow,
    file_content: str,
    exception_message: str,
):
    """Test the behavior when the source descriptor is invalid."""
    source_descriptor = tmp_path / "bad_descriptor.json"
    source_descriptor.write_text(file_content)

    workflow.source_descriptor = source_descriptor

    with pytest.raises(WorkflowError, match=exception_message):
        workflow.run_main()
