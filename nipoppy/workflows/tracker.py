"""PipelineTracker workflow."""

import tarfile
from collections.abc import Iterable
from pathlib import Path

import pandas as pd
from rich import box
from rich.table import Table

from nipoppy.config.pipeline_step import AnalysisLevelType
from nipoppy.config.tracker import TrackerConfig
from nipoppy.console import CONSOLE_STDOUT
from nipoppy.env import EXT_TAR, StrOrPathLike
from nipoppy.exceptions import NipoppyError
from nipoppy.logger import get_logger
from nipoppy.tabular.processing_status import ProcessingStatusTable
from nipoppy.workflows.pipeline import BasePipelineWorkflow

logger = get_logger()


class PipelineTracker(BasePipelineWorkflow):
    """Pipeline tracker."""

    progress_bar_description = "Tracking..."

    def __init__(
        self,
        dpath_root: StrOrPathLike,
        pipeline_name: str,
        pipeline_version: str | None = None,
        pipeline_step: str | None = None,
        participant_id: str = None,
        session_id: str = None,
        n_jobs: int = 1,
        fpath_layout: StrOrPathLike | None = None,
        verbose: bool = False,
        dry_run: bool = False,
    ):
        super().__init__(
            dpath_root=dpath_root,
            name="track_processing",
            pipeline_name=pipeline_name,
            pipeline_version=pipeline_version,
            pipeline_step=pipeline_step,
            participant_id=participant_id,
            session_id=session_id,
            n_jobs=n_jobs,
            fpath_layout=fpath_layout,
            verbose=verbose,
            dry_run=dry_run,
            _skip_logfile=True,
            _show_progress=True,
        )

    def run_setup(self):
        """Load/initialize the processing status file."""
        rv = super().run_setup()
        if self.study.layout.fpath_processing_status.exists():
            try:
                self.processing_status_table = ProcessingStatusTable.load(
                    self.study.layout.fpath_processing_status
                )
                logger.info(
                    f"Found existing processing status file with shape"
                    f" {self.processing_status_table.shape}"
                    f" at {self.study.layout.fpath_processing_status}"
                )
            except NipoppyError as e:
                if "Error when validating the " in str(e):
                    logger.warning(
                        "Failed to load existing processing status file at "
                        f"{self.study.layout.fpath_processing_status}. Generating a new"
                        f" processing status table.\nOriginal error:\n{e}"
                    )
                    self.processing_status_table = ProcessingStatusTable()
        else:
            self.processing_status_table = ProcessingStatusTable()
            logger.info("Initialized empty processing status table")
        return rv

    def check_status(
        self,
        relative_paths: StrOrPathLike,
        relative_dpath_tarred: StrOrPathLike | None = None,
    ):
        """Check the processing status based on a list of expected paths."""
        # collect list of paths in tarball if it exists
        paths_tarred = []
        if relative_dpath_tarred is not None:
            fpath_tarball = (
                self.dpath_pipeline_output / f"{relative_dpath_tarred}{EXT_TAR}"
            )
            if fpath_tarball.exists():
                with tarfile.open(fpath_tarball) as tarball:
                    paths_tarred = tarball.getnames()

        for relative_path in relative_paths:
            relative_path = Path(relative_path)
            logger.debug(f"Checking path {self.dpath_pipeline_output / relative_path}")

            matches_glob = list(self.dpath_pipeline_output.glob(str(relative_path)))
            logger.debug(f"Matches: {matches_glob}")

            # also check tarball paths if applicable/needed
            if (not matches_glob) and (relative_dpath_tarred is not None):
                # NOTE
                # The behaviour of Path.match() is not exactly the same as glob
                # but it should be good enough for now. What we really need is
                # Path.full_match(), but that was only introduced in Python 3.13
                matches_tarred = [
                    path_tarred
                    for path_tarred in paths_tarred
                    if Path(path_tarred).match(
                        str(
                            Path(relative_path).relative_to(
                                Path(relative_dpath_tarred).parent
                            )
                        ),
                    )
                ]
                logger.debug(f"Matches in tarball: {matches_tarred}")
            else:
                matches_tarred = []

            if not (matches_glob or matches_tarred):
                return ProcessingStatusTable.status_fail

        return ProcessingStatusTable.status_success

    def get_participants_sessions_to_run(
        self, participant_id: str | None, session_id: str | None
    ):
        """Get participant-session pairs with BIDS data to run the tracker on."""
        return self.curation_status_table.get_bidsified_participants_sessions(
            participant_id=participant_id, session_id=session_id
        )

    @staticmethod
    def apply_analysis_level(
        participants_sessions: Iterable[str],
        analysis_level: AnalysisLevelType,
    ) -> list[tuple[str]]:
        """Tracker: level is always participant-session."""
        return list(participants_sessions)

    def run_single(self, participant_id: str, session_id: str):
        """Run tracker on a single participant/session."""
        # replace template strings in the tracker config
        tracker_config = TrackerConfig(
            **self.process_template_json(
                self.tracker_config.model_dump(mode="json"),
                participant_id=participant_id,
                session_id=session_id,
            )
        )

        # check status and update processing status file
        status = self.check_status(
            tracker_config.PATHS, tracker_config.PARTICIPANT_SESSION_DIR
        )
        logger.debug(f"Status: {status}")
        processing_status_record = {
            ProcessingStatusTable.col_participant_id: participant_id,
            ProcessingStatusTable.col_session_id: session_id,
            ProcessingStatusTable.col_pipeline_name: self.pipeline_name,
            ProcessingStatusTable.col_pipeline_version: self.pipeline_version,
            ProcessingStatusTable.col_pipeline_step: self.pipeline_step,
            ProcessingStatusTable.col_status: status,
        }
        return processing_status_record

    def _get_pipeline_statuses(self) -> pd.Series:
        """Get processing statuses for the current pipeline step."""
        table = self.processing_status_table
        key_cols = [table.col_participant_id, table.col_session_id]
        subset = table.loc[
            (table[table.col_pipeline_name] == self.pipeline_name)
            & (table[table.col_pipeline_version] == self.pipeline_version)
            & (table[table.col_pipeline_step] == self.pipeline_step)
        ]
        return subset.set_index(key_cols)[table.col_status]

    @staticmethod
    def _align_statuses(
        old_statuses: pd.Series, new_statuses: pd.Series
    ) -> tuple[pd.Series, pd.Series]:
        """Validate index names and align old and new status series."""
        if old_statuses.index.names != new_statuses.index.names:
            raise ValueError(
                "old_statuses and new_statuses must have the same index names, "
                f"got {old_statuses.index.names} and {new_statuses.index.names}"
            )
        return old_statuses.align(new_statuses)

    @staticmethod
    def summarize_changes(
        old_statuses: pd.Series, new_statuses: pd.Series
    ) -> pd.DataFrame:
        """Summarize total and newly changed/tracked counts for each status."""
        old_aligned, new_aligned = PipelineTracker._align_statuses(
            old_statuses, new_statuses
        )
        return (
            pd.DataFrame(
                {
                    "total": new_statuses.value_counts(),
                    "new": new_aligned[old_aligned != new_aligned].value_counts(),
                }
            )
            .fillna(0)
            .astype(int)
            .sort_index()
        )

    @staticmethod
    def count_lost_successes(old_statuses: pd.Series, new_statuses: pd.Series) -> int:
        """Count participant-sessions that changed from SUCCESS to another status."""
        old_aligned, new_aligned = PipelineTracker._align_statuses(
            old_statuses, new_statuses
        )
        return int(
            (
                (old_aligned == ProcessingStatusTable.status_success)
                & (new_aligned != ProcessingStatusTable.status_success)
            ).sum()
        )

    def _update_status_file(self):
        """Update the processing status file."""
        self.processing_status_table = (
            self.processing_status_table.add_or_update_records(self.run_single_results)
        )
        logger.info(
            "New/updated processing status table shape: "
            f"{self.processing_status_table.shape}"
        )
        self.processing_status_table.save_with_backup(
            self.study.layout.fpath_processing_status,
            dry_run=self.dry_run,
        )

    def _log_status_summary(
        self, old_statuses: pd.Series, new_statuses: pd.Series
    ) -> None:
        """Print the processing status summary table and warn on lost successes."""
        summary = self.summarize_changes(old_statuses, new_statuses)
        if not summary.empty:
            summary_table = Table(
                title="Processing status summary", box=box.MINIMAL_DOUBLE_HEAD
            )
            summary_table.add_column("Status")
            summary_table.add_column("Total", justify="right")
            summary_table.add_column("New", justify="right")
            for status, row in summary.iterrows():
                summary_table.add_row(
                    str(status),
                    str(row["total"]),
                    str(row["new"]),
                )
            CONSOLE_STDOUT.print(summary_table)

        n_lost_success = self.count_lost_successes(old_statuses, new_statuses)
        if n_lost_success > 0:
            logger.warning(
                f"{n_lost_success} participant-session(s) changed from "
                f"{ProcessingStatusTable.status_success} to another status"
            )

    def run_main(self):
        """Run the tracker workflow."""
        super().run_main()
        old_statuses = self._get_pipeline_statuses()
        self._update_status_file()
        if not self.dry_run:
            new_statuses = self._get_pipeline_statuses()
            self._log_status_summary(old_statuses, new_statuses)
