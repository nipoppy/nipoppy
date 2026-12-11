"""Pipeline configuration."""

from __future__ import annotations

import functools
import re
from abc import ABC
from typing import Annotated, Any

from packaging.version import InvalidVersion, Version
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from pydantic_core import to_jsonable_python

from nipoppy.config.container import ContainerInfo, _SchemaWithContainerConfig
from nipoppy.config.pipeline_step import (
    BasePipelineStepConfig,
    BidsPipelineStepConfig,
    ExtractionPipelineStepConfig,
    ProcPipelineStepConfig,
)
from nipoppy.config.schema import (
    EARLIEST_SCHEMA_VERSION,
    ensure_schema_support,
    get_current_schema_version,
)
from nipoppy.env import (
    BIDS_PATH_INJECTION_PREFIX,
    DEFAULT_PIPELINE_STEP_NAME,
    ConfigType,
    PipelineTypeEnum,
)
from nipoppy.exceptions import ConfigError
from nipoppy.utils.utils import apply_substitutions_to_json

PIPELINE_NAME_PATTERN = re.compile(r"[A-Za-z0-9_-]+")


class PipelineInfo(BaseModel):
    """Schema for pipeline information."""

    NAME: str = Field(description="Name of the pipeline")
    VERSION: str = Field(description="Version of the pipeline")
    STEP: str = Field(
        description="Name of the pipeline step",
        default=DEFAULT_PIPELINE_STEP_NAME,
    )

    model_config = ConfigDict(extra="forbid")

    def __hash__(self):
        """Return a hash based on the pipeline's name, version and step."""
        return hash((self.NAME, self.VERSION, self.STEP))


class BasePipelineConfig(_SchemaWithContainerConfig, ABC):
    """Base schema for processing/BIDS pipeline configuration."""

    _expected_pipeline_type: PipelineTypeEnum | None = None

    NAME: str = Field(description="Name of the pipeline")
    VERSION: str = Field(description="Version of the pipeline")
    DESCRIPTION: str | None = Field(default=None, description="Free description field")
    CONTAINER_INFO: ContainerInfo = Field(
        default=ContainerInfo(),
        description="Information about the container image file",
    )
    STEPS: list[
        BidsPipelineStepConfig | ProcPipelineStepConfig | ExtractionPipelineStepConfig
    ] = Field(
        default=[],
        description="List of pipeline step configurations",
    )
    VARIABLES: dict[str, str] = Field(
        default={},
        description=(
            "Required user-defined pipeline variables."
            " This should be a dictionary with variable names as keys"
            " and descriptions as values."
            ' For example: {{"REQUIRED_FILE": "This file is for running the pipeline"}}'
        ),
    )
    PIPELINE_TYPE: PipelineTypeEnum | None = None
    SCHEMA_VERSION: Annotated[
        str,
        AfterValidator(
            functools.partial(
                ensure_schema_support,
                config_type=ConfigType.PIPELINE,
            )
        ),
    ] = Field(
        default_factory=lambda: EARLIEST_SCHEMA_VERSION,
        description=(
            "Version of the schema used for this pipeline configuration. The current "
            f"latest version is {get_current_schema_version(ConfigType.PIPELINE)}"
        ),
    )

    @field_validator("NAME")
    @classmethod
    def check_name(cls, value: str) -> str:
        """Check that NAME only uses letters, digits, dashes, or underscores."""
        if PIPELINE_NAME_PATTERN.fullmatch(value) is None:
            raise ConfigError(
                f"Invalid pipeline NAME {value!r}: must only contain alphanumeric "
                "characters, dashes, and underscores"
            )
        return value

    @field_validator("VERSION")
    @classmethod
    def check_version(cls, value: str) -> str:
        """Check that VERSION parses cleanly with packaging.version.Version."""
        if value.strip() != value:
            raise ConfigError(
                f"Invalid pipeline VERSION {value!r}: must not have leading or "
                "trailing whitespace"
            )
        try:
            Version(value)
        except InvalidVersion as e:
            raise ConfigError(
                f"Invalid pipeline VERSION {value!r}: must be a valid version "
                "(e.g. 1.0.0)"
            ) from e
        return value

    @model_validator(mode="before")
    @classmethod
    def validate_before(cls, data: Any) -> Any:
        """
        Validate the pipeline configuration before instantiation.

        Specifically:
        - Apply substitutions for pipeline name/version in the config
        """
        if isinstance(data, dict):
            substitutions = {}
            keys = ("NAME", "VERSION")
            for key in keys:
                if key in data:
                    substitutions[f"[[PIPELINE_{key}]]"] = data[key]
            data = apply_substitutions_to_json(to_jsonable_python(data), substitutions)

        return data

    @model_validator(mode="after")
    def validate_after(self):
        """
        Validate the pipeline configuration after creation.

        Specifically:
        - If STEPS has more than one item, make sure that each step has a unique name.
        - If _expected_pipeline_type is not None, make sure it matches PIPELINE_TYPE.
        """
        if len(self.STEPS) > 1:
            step_names = []
            for step in self.STEPS:
                if step.NAME is None:
                    raise ConfigError(
                        "Found at least one step with undefined NAME field"
                        f" for pipeline {self.NAME} {self.VERSION}"
                        ". Pipeline steps must have names except "
                        "if there is only one step"
                    )
                if step.NAME in step_names:
                    raise ConfigError(
                        f'Found at least two steps with NAME "{step.NAME}"'
                        f" for pipeline {self.NAME} {self.VERSION}"
                        ". Step names must be unique"
                    )
                step_names.append(step.NAME)

        if (self._expected_pipeline_type is not None) and (
            self.PIPELINE_TYPE != self._expected_pipeline_type
        ):
            raise ConfigError(
                f"Expected pipeline type {self._expected_pipeline_type}"
                f" but got {self.PIPELINE_TYPE=} for pipeline "
                f"{self.NAME} {self.VERSION}"
            )

        return self

    def get_step_config(self, step_name: str | None = None) -> BasePipelineStepConfig:
        """
        Return the configuration for the given step.

        If step_name is None, return the configuration for the first step.
        """
        if len(self.STEPS) == 0:
            raise ConfigError(
                f"No steps specified for pipeline {self.NAME} {self.VERSION}"
            )
        elif step_name is None:
            return self.STEPS[0]
        for step in self.STEPS:
            if step.NAME == step_name:
                return step
        raise ConfigError(
            f"Step {step_name} not found in pipeline {self.NAME} {self.VERSION}"
        )


class BIDSificationPipelineConfig(BasePipelineConfig):
    """Schema for BIDS pipeline configuration."""

    _expected_pipeline_type = PipelineTypeEnum.BIDSIFICATION

    STEPS: list[BidsPipelineStepConfig] = Field(
        default=[],
        description="List of pipeline step configurations",
    )
    model_config = ConfigDict(extra="forbid")


class ProcessingPipelineConfig(BasePipelineConfig):
    """Schema for processing pipeline configuration."""

    _expected_pipeline_type = PipelineTypeEnum.PROCESSING

    STEPS: list[ProcPipelineStepConfig] = Field(
        default=[],
        description="List of pipeline step configurations",
    )

    BIDS_PATH_INJECTION_MAP: dict[str, dict] = Field(
        default={},
        description=(
            "Filters for selecting paths to individual BIDS files to inject into "
            "the invocation file. This should be a dictionary where "
            "keys correspond to placeholders in the invocation file and values are "
            "keyword arguments to be passed to PyBIDS' bids.layout.BIDSLayout.get()."
            " For example, if the invocation file has a placeholder "
            f"[[NIPOPPY_{BIDS_PATH_INJECTION_PREFIX}KEY1]] and "
            "the BIDS_PATH_INJECTION_MAP has entry "
            f'{{"KEY1": {{"extension": "nii.gz", "suffix": "T1w"}}}}, '
            f"then [[NIPOPPY_{BIDS_PATH_INJECTION_PREFIX}KEY1]] will be replaced with "
            "the path to a T1w NIfTI file (provided there is only one match)."
            " This can be useful for pipelines that are not BIDS Apps and that "
            "take as input specific files rather than the root directory of the "
            "BIDS dataset. Note: this map is only used for pipeline steps that have "
            "GENERATE_PYBIDS_DATABASE set to true."
        ),
    )

    @model_validator(mode="after")
    def validate_after(self):
        """
        Validate the pipeline config after instantiation.

        Specifically, make sure that BIDS_PATH_INJECTION_MAP entries have valid keys
        (must be valid Python identifiers) and do not use reserved
        keywords.
        """
        super().validate_after()
        for key, kwargs in self.BIDS_PATH_INJECTION_MAP.items():
            if not key.isidentifier():
                raise ConfigError(
                    f'Invalid key "{key}" in BIDS_PATH_INJECTION_MAP: '
                    "must only contain alphanumeric characters and underscores, "
                    "and cannot start with a number or contain any spaces."
                )
            if "return_value" in kwargs:
                raise ConfigError(
                    f'Invalid entry for key "{key}" in BIDS_PATH_INJECTION_MAP: '
                    '"return_value" is a reserved keyword argument and cannot be set externally.'  # noqa: E501
                )
        return self

    model_config = ConfigDict(extra="forbid")


class ExtractionPipelineConfig(BasePipelineConfig):
    """Schema for extraction pipeline configuration."""

    _expected_pipeline_type = PipelineTypeEnum.EXTRACTION

    PROC_DEPENDENCIES: list[PipelineInfo] = Field(
        description=(
            "List of processing pipeline(s) (including step names) whose output "
            "the extraction pipeline depends on"
        )
    )
    STEPS: list[ExtractionPipelineStepConfig] = Field(
        default=[],
        description="List of pipeline step configurations",
    )
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def validate_after(self):
        """
        Validate the config after instantiation.

        Specifically:
        - Make sure that PROC_DEPENDENCIES is not empty
        """
        super().validate_after()
        if len(self.PROC_DEPENDENCIES) == 0:
            raise ConfigError(
                "PROC_DEPENDENCIES is an empty list for extraction pipeline "
                f"{self.NAME} {self.VERSION}. Must have at least one dependency"
            )
        if len(set(self.PROC_DEPENDENCIES)) != len(self.PROC_DEPENDENCIES):
            raise ConfigError(
                "PROC_DEPENDENCIES contains duplicate entries for extraction pipeline "
                f"{self.NAME} {self.VERSION}"
            )
        return self
