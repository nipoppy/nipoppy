"""Workflow for pipeline validate command."""

import math
import warnings
from pathlib import Path
from typing import TypeGuard

import boutiques

from nipoppy.env import PROGRAM_VERSION, PipelineTypeEnum
from nipoppy.exceptions import FileOperationError, WorkflowError
from nipoppy.layout import DatasetLayout
from nipoppy.logger import get_logger
from nipoppy.pipeline_validation import _load_pipeline_config_file
from nipoppy.utils import fileops
from nipoppy.utils.json5 import update_json5_file
from nipoppy.utils.utils import TEMPLATE_PIPELINE_PATH, load_json
from nipoppy.workflows.base import BaseWorkflow

logger = get_logger()


def _is_positive_number(value: object) -> TypeGuard[int | float]:
    """Return whether a value is a finite positive number (excluding booleans)."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


def _format_walltime(seconds: float) -> str:
    """Format a walltime duration in seconds as ``H:MM:SS``.

    Fractional seconds are rounded up to the nearest whole second.
    """
    total_seconds = math.ceil(seconds)
    hours, remainder = divmod(total_seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}"


def _get_hpc_updates_from_descriptor(
    descriptor: dict,
) -> list[tuple[list[str], str]]:
    """Build JSON5 updates for ``hpc.json5`` from ``suggested-resources``."""
    suggested_resources = descriptor.get("suggested-resources")
    if not isinstance(suggested_resources, dict):
        return []

    updates: list[tuple[list[str], str]] = []

    walltime = suggested_resources.get("walltime-estimate")
    if _is_positive_number(walltime):
        updates.append((["TIME"], _format_walltime(walltime)))

    cpu_cores = suggested_resources.get("cpu-cores")
    if isinstance(cpu_cores, int) and not isinstance(cpu_cores, bool) and cpu_cores > 0:
        updates.append((["CORES"], str(cpu_cores)))

    ram = suggested_resources.get("ram")
    if _is_positive_number(ram):
        updates.append((["MEMORY"], f"{math.ceil(ram)}G"))

    return updates


class PipelineCreateWorkflow(BaseWorkflow):
    """Workflow for pipeline validate command."""

    def __init__(
        self,
        pipeline_dir: Path,
        type_: PipelineTypeEnum,
        *,
        source_descriptor: Path | None = None,
        verbose=False,
        dry_run=False,
    ):
        super().__init__(
            name="pipeline_create",
            verbose=verbose,
            dry_run=dry_run,
        )
        self.pipeline_dir = pipeline_dir
        self.type_ = type_
        self.source_descriptor = source_descriptor

    def create_bundle(
        self,
        target: Path,
        type_: PipelineTypeEnum,
        *,
        source_descriptor: Path | None = None,
    ):
        """Create a pipeline bundle."""
        if target.exists():
            raise FileOperationError(
                f"Target directory {target} already exists. "
                "Please remove it or choose a different name.",
            )
        else:
            fileops.mkdir(target)

        source_pipeline_config_path = TEMPLATE_PIPELINE_PATH.joinpath(
            f"config-{type_.value}.json5"
        )

        # the template pipeline only has one step
        pipeline_step_config = _load_pipeline_config_file(
            source_pipeline_config_path, strict=True
        ).get_step_config()

        descriptor_path = target.joinpath(pipeline_step_config.DESCRIPTOR_FILE)
        if source_descriptor is not None:
            try:
                boutiques.validate(str(source_descriptor))
            except boutiques.DescriptorValidationError as exception:
                raise WorkflowError(
                    f"Descriptor file {source_descriptor} is invalid:\n{exception}"
                )
            except ValueError as exception:  # catches simplejson.errors.JSONDecodeError
                raise WorkflowError(
                    "Error validating the descriptor file "
                    f"{source_descriptor}:\n{exception}"
                )
            fileops.copy(source_descriptor, descriptor_path, dry_run=self.dry_run)
        else:
            fileops.copy(
                TEMPLATE_PIPELINE_PATH.joinpath(pipeline_step_config.DESCRIPTOR_FILE),
                descriptor_path,
            )

        substitutions = {"version": PROGRAM_VERSION}

        invocation_path = target.joinpath(pipeline_step_config.INVOCATION_FILE)
        # copy the 'header' (top-level comments)
        fileops.copy_template(
            TEMPLATE_PIPELINE_PATH.joinpath("invocation_header.txt"),
            invocation_path,
            substitutions=substitutions,
            dry_run=self.dry_run,
        )
        # then append the actual example invocation
        with invocation_path.open("a") as file_invocation:
            file_invocation.write(boutiques.example(str(descriptor_path)))

        hpc_config_path = target.joinpath(pipeline_step_config.HPC_CONFIG_FILE)
        fileops.copy_template(
            TEMPLATE_PIPELINE_PATH.joinpath(pipeline_step_config.HPC_CONFIG_FILE),
            hpc_config_path,
            substitutions=substitutions,
            dry_run=self.dry_run,
        )

        dest_pipeline_config_path = target.joinpath(DatasetLayout.fname_pipeline_config)
        fileops.copy_template(
            source_pipeline_config_path,
            dest_pipeline_config_path,
            substitutions=substitutions,
            dry_run=self.dry_run,
        )

        # Populate config.json and hpc.json5 using descriptor information
        if source_descriptor is not None:
            descriptor = load_json(source_descriptor)
            updates = [
                (["NAME"], descriptor["name"]),
                (["VERSION"], descriptor["tool-version"]),
            ]

            if "container-image" in descriptor:
                uri = f"docker://{descriptor['container-image']['image']}"

                # replace the pipeline name/version with placeholders
                # to avoid users forgetting to update them when copy-pasting
                uri = uri.replace(descriptor["name"], "[[PIPELINE_NAME]]")
                uri = uri.replace(descriptor["tool-version"], "[[PIPELINE_VERSION]]")
                updates.append((["CONTAINER_INFO", "URI"], uri))

            hpc_updates = _get_hpc_updates_from_descriptor(descriptor)

            if not self.dry_run:
                update_json5_file(dest_pipeline_config_path, updates)
                if hpc_updates:
                    update_json5_file(hpc_config_path, hpc_updates)

        # Only PROCESSING pipelines have a tracker.json file
        if self.type_ == PipelineTypeEnum.PROCESSING:
            fileops.copy_template(
                TEMPLATE_PIPELINE_PATH.joinpath(
                    pipeline_step_config.TRACKER_CONFIG_FILE
                ),
                target.joinpath(pipeline_step_config.TRACKER_CONFIG_FILE),
                substitutions=substitutions,
                dry_run=self.dry_run,
            )

    def run_main(self):
        """Run the main workflow."""
        logger.debug(f"Creating pipeline bundle at {self.pipeline_dir}")
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore", message="Unable to replace .*", category=UserWarning
            )
            self.create_bundle(
                target=self.pipeline_dir,
                type_=self.type_,
                source_descriptor=self.source_descriptor,
            )
        logger.success(f"Pipeline bundle successfully created at {self.pipeline_dir}!")
        logger.warning("Edit the files to customize your pipeline.")
        logger.info(
            "You can run [magenta]nipoppy pipeline validate[/] to check your pipeline"
            " configuration and [magenta]nipoppy pipeline upload[/] to upload it to "
            "Zenodo."
            "\nIt is recommended to test the pipeline with a small dataset "
            "before uploading it to Zenodo."
        )
