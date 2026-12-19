"""Workflow for pipeline list command."""

from nipoppy.env import PROGRAM_NAME, PipelineTypeEnum
from nipoppy.logger import emphasize, get_logger
from nipoppy.pipeline_source import (
    KEY_FILES,
    get_modified_files,
    get_pipeline_key,
    load_pipeline_sources,
)
from nipoppy.workflows.base import BaseDatasetWorkflow

logger = get_logger()

MODIFIED_MARKER = "*"


class PipelineListWorkflow(BaseDatasetWorkflow):
    """List pipelines and versions that have been installed into a dataset."""

    def __init__(
        self,
        dpath_root,
        fpath_layout=None,
        verbose=False,
        dry_run=False,
    ):
        super().__init__(
            dpath_root,
            name="pipeline_list",
            fpath_layout=fpath_layout,
            verbose=verbose,
            dry_run=dry_run,
            _skip_logfile=True,
        )
        self._pipeline_sources = {}
        self._found_modified = False

    def _is_modified(
        self, pipeline_type: PipelineTypeEnum, pipeline_name: str, version: str
    ) -> bool:
        """Check if a pipeline was modified since it was installed."""
        pipeline_source = self._pipeline_sources.get(
            get_pipeline_key(pipeline_name, version)
        )
        if pipeline_source is None:
            return False
        dpath_bundle = self.study.layout.get_dpath_pipeline_bundle(
            pipeline_type, pipeline_name, version
        )
        return len(get_modified_files(pipeline_source[KEY_FILES], dpath_bundle)) > 0

    def _log_pipeline_info(
        self,
        pipeline_type: PipelineTypeEnum,
        pipelines: dict[str, list[str]],
    ):
        if len(pipelines) == 0:
            logger.warning(f"No available {pipeline_type.value} pipelines")
            return

        logger.info(
            emphasize(f"Available {pipeline_type.value} pipelines and versions")
        )

        # to align the pipeline version substrings
        max_characters = max(len(pipeline_name) for pipeline_name in pipelines.keys())

        for pipeline_name, pipeline_versions in pipelines.items():
            versions_str = []
            for version in pipeline_versions:
                if self._is_modified(pipeline_type, pipeline_name, version):
                    self._found_modified = True
                    version = f"{version}{MODIFIED_MARKER}"
                versions_str.append(version)
            logger.info(
                f"\t- {pipeline_name.ljust(max_characters)} ({', '.join(versions_str)})"
            )

    def run_main(self):
        """List the available pipelines in a dataset."""
        pipeline_type_to_info_map = self.study._get_pipeline_info_map()
        self._pipeline_sources = load_pipeline_sources(
            self.study.layout.fpath_pipeline_source
        )

        logger.info(
            f"Checking pipelines installed in {self.study.layout.dpath_pipelines}"
        )
        for pipeline_type, pipelines in pipeline_type_to_info_map.items():
            self._log_pipeline_info(pipeline_type, pipelines)

        if self._found_modified:
            logger.warning(
                f"{MODIFIED_MARKER} Modified since installation (see "
                f'"{PROGRAM_NAME} pipeline info" for details)'
            )

        logger.info(
            f'Pipelines can be installed with the "{PROGRAM_NAME} pipeline install"'
            " command"
        )
