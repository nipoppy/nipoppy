"""HPC runner service."""

from __future__ import annotations

import getpass
import sys
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

from jinja2 import Environment, meta
from pysqa import QueueAdapter

from nipoppy.config.hpc import HpcConfig
from nipoppy.constants import PROGRAM_NAME, StrOrPathLike
from nipoppy.exceptions import LayoutError, WorkflowError
from nipoppy.logger import get_logger
from nipoppy.utils import fileops
from nipoppy.utils.utils import FPATH_HPC_TEMPLATE

if TYPE_CHECKING:
    import pandas as pd

logger = get_logger()


class HPCRunner:
    """Class for generating and submitting HPC jobs via PySQA."""

    def __init__(
        self,
        hpc_cluster: str,
        hpc_config: HpcConfig,
        subcommand: str,
        dpath_root: StrOrPathLike,
        dpath_hpc: StrOrPathLike,
        pipeline_name: str,
        pipeline_version: str | None = None,
        pipeline_step: str | None = None,
        preamble: list[str] | None = None,
        queue_limit: int | None = None,
        keep_workdir: bool = False,
        fpath_layout: StrOrPathLike | None = None,
        verbose: bool = False,
        telemetry: bool | None = None,
    ):
        if preamble is None:
            preamble = []

        if queue_limit is None:
            queue_limit = sys.maxsize

        self.hpc_cluster = hpc_cluster
        self.hpc_config = hpc_config
        self.subcommand = subcommand
        self.dpath_root = dpath_root
        self.dpath_hpc = dpath_hpc
        self.pipeline_name = pipeline_name
        self.pipeline_version = pipeline_version
        self.pipeline_step = pipeline_step
        self.preamble = preamble
        self.queue_limit = queue_limit
        self.keep_workdir = keep_workdir
        self.fpath_layout = fpath_layout
        self.verbose = verbose
        self.telemetry = telemetry

    @cached_property
    def _queue_adapter(self) -> QueueAdapter:
        queue_adapter = QueueAdapter(directory=str(self.dpath_hpc))
        try:
            queue_adapter.switch_cluster(self.hpc_cluster)
        except KeyError as e:
            raise WorkflowError(
                f"Invalid HPC cluster type: {self.hpc_cluster}."
                f" Available clusters are: {queue_adapter.list_clusters()}"
            ) from e

        return queue_adapter

    def generate_cli_command(
        self,
        participant_id: str,
        session_id: str,
        *,
        extra_flags: list[str] | None = None,
        extra_options: dict[str, Any] | None = None,
    ) -> list[str]:
        """Generate the CLI command for a participant-session combination.

        Skips the --simulate, --hpc, --write-subcohort and --dry-run options.

        Parameters
        ----------
        participant_id : str, optional
            Participant ID to run on.
        session_id : str, optional
            Session ID to run on.
        extra_flags : list[str], optional
            Additional CLI flags to append.
        extra_options : dict[str, Any], optional
            Additional CLI options to append.

        Returns
        -------
        list[str]
            The CLI command as a list of string tokens.
        """
        command: list[str] = [
            PROGRAM_NAME,
            self.subcommand,
            "--study",
            str(self.dpath_root),
            "--pipeline",
            self.pipeline_name,
        ]
        default_options: dict[str, Any] = {
            "--pipeline-version": self.pipeline_version,
            "--pipeline-step": self.pipeline_step,
            "--layout": self.fpath_layout,
            "--participant-id": participant_id,
            "--session-id": session_id,
        }
        for option, value in default_options.items():
            if value is not None:
                command.extend([option, str(value)])

        if self.keep_workdir:
            command.append("--keep-workdir")
        if self.verbose:
            command.append("--verbose")
        if self.telemetry is True:
            command.append("--telemetry")
        elif self.telemetry is False:
            command.append("--no-telemetry")

        extra_options = extra_options or {}
        for option, value in extra_options.items():
            if option in default_options:
                raise ValueError(
                    f"Option {option} is already set by the default options and cannot "
                    "be overridden via extra_options."
                )
            command.extend([option, str(value)])

        extra_flags = extra_flags or []
        for flag in extra_flags:
            if flag in command:
                raise ValueError(
                    f"Flag {flag} is already in the command and cannot be overridden "
                    "via extra_flags."
                )
            command.append(flag)

        return [str(c) for c in command]

    def _check_hpc_config(self) -> dict:
        """
        Get HPC configuration values to be passed to Jinja template.

        This function logs a warning if the HPC config does not exist (or is empty) or
        if it contains variables that are not defined in the template job script.
        """
        job_args = self.hpc_config.model_dump()
        if len(job_args) == 0:
            logger.warning("HPC configuration is empty")

        template_ast = Environment().parse(FPATH_HPC_TEMPLATE.read_text())
        template_vars = meta.find_undeclared_variables(template_ast)
        unused_vars = set(job_args.keys()) - template_vars
        if len(unused_vars) > 0:
            logger.warning(
                "Found variables in the HPC config that are unused in the template "
                f"job script: {unused_vars}. Update the config or modify the template "
                f"at {FPATH_HPC_TEMPLATE}."
            )

        return job_args

    def _get_n_available_job_slots(self) -> int:
        try:
            df_queue_status: pd.DataFrame = self._queue_adapter.get_queue_status(
                user=getpass.getuser()
            )
        except Exception as exception:
            logger.warning(
                f"Failed to get queue status: {type(exception)} {exception}."
                " Assuming no jobs are currently in the queue."
            )
            return self.queue_limit

        return max(0, self.queue_limit - len(df_queue_status))

    def submit(
        self,
        job_name: str,
        job_array_commands: list,
        participant_ids: list,
        session_ids: list,
        dpath_work: Path,
        dpath_hpc_logs: Path,
        fname_hpc_error: str,
        fname_job_script: str,
        pipeline_name: str,
        pipeline_version: str,
        pipeline_step: str,
        dry_run: bool = False,
    ) -> int | None:
        """
        Submit a job to the HPC scheduler.

        Parameters
        ----------
        job_name : str
            Name of the job to submit.
        job_array_commands : list
            List of commands to run.
        participant_ids : list
            List of participant IDs associated with the job.
        session_ids : list
            List of session IDs associated with the job.
        dpath_work : Path
            Working directory for the job.
        dpath_hpc_logs : Path
            Directory where HPC logs will be saved.
        fname_hpc_error : str
            Filename of the HPC error log.
        fname_job_script : str
            Filename of the job script to generate.
        pipeline_name : str
            Name of the pipeline being run.
        pipeline_version : str
            Version of the pipeline being run.
        pipeline_step : str
            Step of the pipeline being run.
        dry_run : bool, optional
            Whether to only generate the script without submitting, by default False.

        Returns
        -------
        int
            The number of jobs submitted
        """
        n_available_jobs = self._get_n_available_job_slots()
        job_array_commands = job_array_commands[:n_available_jobs]
        participant_ids = participant_ids[:n_available_jobs]
        session_ids = session_ids[:n_available_jobs]

        # skip if there are no jobs to submit
        if len(job_array_commands) == 0:
            return 0

        # Make sure HPC directory exists.
        if not (self.dpath_hpc.exists() and self.dpath_hpc.is_dir()):
            raise LayoutError(
                "The HPC directory with appropriate content needs to exist at "
                f"{self.dpath_hpc} if HPC job submission is requested"
            )

        # This file is created by PySQA if the job submission command fails.
        # Delete it first to ensure only fresh submission errors are detected.
        fpath_hpc_error = dpath_work / fname_hpc_error
        fileops.rm(fpath_hpc_error, missing_ok=True)

        fileops.mkdir(dpath_hpc_logs)

        # user-defined args
        job_args = self._check_hpc_config()

        job_id = None
        if not dry_run:
            job_id = self._queue_adapter.submit_job(
                queue=self.hpc_cluster,
                working_directory=str(dpath_work),
                command="",  # not used in default template but cannot be None
                cores=0,  # not used in default template but cannot be None
                NIPOPPY_HPC=self.hpc_cluster,
                NIPOPPY_JOB_NAME=job_name,
                NIPOPPY_DPATH_LOGS=dpath_hpc_logs,
                NIPOPPY_HPC_PREAMBLE_STRINGS=self.preamble,
                NIPOPPY_COMMANDS=job_array_commands,
                NIPOPPY_DPATH_ROOT=self.dpath_root,
                NIPOPPY_PIPELINE_NAME=pipeline_name,
                NIPOPPY_PIPELINE_VERSION=pipeline_version,
                NIPOPPY_PIPELINE_STEP=pipeline_step,
                NIPOPPY_PARTICIPANT_IDS=participant_ids,
                NIPOPPY_SESSION_IDS=session_ids,
                **job_args,
            )

        fpath_job_script = dpath_work / fname_job_script
        if fpath_job_script.exists():
            logger.info(f"Job script created at {fpath_job_script}")
        else:
            logger.warning(f"No job script found at {fpath_job_script}.")

        # Raise an error if a PySQA error file was created.
        if fpath_hpc_error.exists():
            raise WorkflowError(
                "Error occurred while submitting the HPC job:"
                f"\n{fpath_hpc_error.read_text()}"
                f"\nThe job script can be found at {fpath_job_script}."
                "\nThis file is auto-generated. To modify it, you will need to "
                "modify the pipeline's HPC configuration in the config file and/or "
                f"the template job script in {self.dpath_hpc}."
            )

        if job_id is not None:
            logger.info(f"HPC job ID: {job_id}")

        return len(job_array_commands)
