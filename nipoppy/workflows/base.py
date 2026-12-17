"""Workflow utilities."""

from __future__ import annotations

import logging
import shlex
import subprocess
import sys
from abc import ABC, abstractmethod
from collections.abc import Sequence
from functools import cached_property
from pathlib import Path
from typing import Protocol

from pydantic_core import ValidationError

from nipoppy.base import Base
from nipoppy.console import CONSOLE_STDOUT
from nipoppy.constants import (
    BUG_REPORT_URL,
    DISCORD_URL,
    EXT_LOG,
    FPATH_STUDY_DOTENV,
    FPATH_USER_DOTENV,
    PROGRAM_NAME,
    TELEMETRY_ENV_VAR,
    StrOrPathLike,
)
from nipoppy.env import save_env_var
from nipoppy.exceptions import (
    ExecutionError,
    FileOperationError,
    NipoppyError,
    ReturnCode,
)
from nipoppy.layout import DatasetLayout
from nipoppy.logger import get_logger
from nipoppy.study import Study
from nipoppy.tabular.curation_status import (
    CurationStatusTable,
    generate_curation_status_table,
)
from nipoppy.tabular.dicom_dir_map import DicomDirMap
from nipoppy.tabular.processing_status import ProcessingStatusTable
from nipoppy.utils.utils import (
    add_path_timestamp,
    is_nipoppy_project,
    process_template_str,
)
from nipoppy.workflows.services.telemetry import (
    _TelemetryHandler,
    get_telemetry_handler,
)
from nipoppy.zenodo_api import ZenodoAPIError

logger = get_logger()


class LogPrefix:
    """Prefixes for logging subprocess output."""

    RUN = "[RUN]"
    RUN_STDOUT = "[RUN STDOUT]"
    RUN_STDERR = "[RUN STDERR]"


def _log_command(command: str):
    """Write a command to the log with a special prefix."""
    # using extra={"markup": False} in case the command contains substrings
    # that would be interpreted as closing tags by the RichHandler
    logger.info(f"{LogPrefix.RUN} {command}", extra={"markup": False})


class CommandRunner(Protocol):
    """Protocol for functions that run commands, used for strategy injection."""

    def __call__(
        self,
        command_or_args: Sequence[str] | str,
        /,
        *,
        check: bool = True,
        quiet: bool = False,
        dry_run: bool = False,
    ) -> subprocess.Popen[str] | str:
        """Run a command in a subprocess, with logging and dry-run support."""
        ...


def _run_command(
    command_or_args: Sequence[str] | str,
    /,
    *,
    check: bool = True,
    quiet: bool = False,
    dry_run: bool = False,
    **kwargs,
) -> subprocess.Popen[str] | str:
    """Run a command in a subprocess.

    The command's stdout and stderr outputs are written to the log
    with special prefixes.

    If in "dry run" mode, the command is not executed, and the method returns
    the command string. Otherwise, the subprocess.Popen object is returned
    unless capture_output is True.

    Parameters
    ----------
    command_or_args : Sequence[str]  |  str
        The command to run.
    check : bool, optional
        If True, raise an error if the process exits with a non-zero code,
        by default True
    quiet : bool, optional
        If True, do not log the command, by default False
    **kwargs
        Passed to `subprocess.Popen`.

    Returns
    -------
    subprocess.Popen or str
    """

    def process_output(output_source, log_prefix: str, log_level=logging.INFO):
        """Consume lines from an IO stream and log them."""
        for line in output_source:
            line = line.strip("\n")
            # using extra={"markup": False} in case the output contains substrings
            # that would be interpreted as closing tags by the RichHandler
            logger.log(
                level=log_level,
                msg=f"{log_prefix} {line}",
                extra={"markup": False},
            )

    # build command string
    if not isinstance(command_or_args, str):
        args = [str(arg) for arg in command_or_args]
        command = shlex.join(args)
    else:
        command = command_or_args
        args = shlex.split(command)

    # only pass a single string if shell is True
    if not kwargs.get("shell"):
        command_or_args = args

    if not quiet:
        _log_command(command)

    if not dry_run:
        process: subprocess.Popen[str] = subprocess.Popen(
            command_or_args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            **kwargs,
        )

        while process.poll() is None:
            process_output(
                process.stdout,
                LogPrefix.RUN_STDOUT,
            )

            process_output(
                process.stderr,
                LogPrefix.RUN_STDERR,
                log_level=logging.ERROR,
            )

        if check and process.returncode != 0:
            raise subprocess.CalledProcessError(process.returncode, command)

        run_output = process

    else:
        run_output = command

    return run_output


class BaseWorkflow(Base, ABC):
    """Base workflow class with logging/subprocess/filesystem utilities."""

    def __init__(
        self,
        name: str,
        verbose: bool = False,
        dry_run: bool = False,
        telemetry: bool | None = None,
    ):
        """Initialize the workflow instance.

        Parameters
        ----------
        name : str
            Name of the workflow, used for logging.
        verbose : bool, optional
            If True, set the logger to DEBUG level, by default False
        dry_run : bool, optional
            If True, print commands without executing them, by default False
        telemetry : bool | None, optional
            Whether to enable telemetry for this run. If None,
            dataset workflows may prompt interactively, by default None
        """
        self.name = name
        self.dry_run = dry_run
        self.verbose = verbose
        self.telemetry = telemetry

        # for the CLI
        self.return_code = None

        self._telemetry: _TelemetryHandler | None = None

        logger.set_verbose(self.verbose)

    def run_setup(self):
        """Run the setup part of the workflow."""
        self.return_code = ReturnCode.SUCCESS
        self._telemetry = None
        logger.debug(self)
        if self.dry_run:
            logger.info("Doing a dry run")
        if self.telemetry:
            self._telemetry = get_telemetry_handler()
        telemetry_enabled = (
            self._telemetry is not None and self._telemetry.is_initialized
        )
        logger.debug(f"Telemetry enabled: {telemetry_enabled}")

    @abstractmethod
    def run_main(self):
        """Run the main part of the workflow."""
        pass

    def run_cleanup(self):
        """Run the cleanup part of the workflow."""
        pass

    def run(self):
        """Run the workflow."""
        try:
            try:
                self.run_setup()
                self.run_main()
            finally:
                self.run_cleanup()
        except NipoppyError as e:
            self.return_code = e.code
            logger.error(e)
            hint = e.troubleshooting_hint
            if hint is not None:
                logger.info(f"Troubleshooting: {hint}")
            raise
        except ValidationError as e:
            self.return_code = ReturnCode.INVALID_CONFIG
            logger.error(e)
            logger.info(
                "Troubleshooting: Review your configuration fields and value types."
            )
            raise
        except ZenodoAPIError as e:
            self.return_code = ReturnCode.KNOWN_FAILURE
            logger.error(e)
            raise
        except Exception:
            self.return_code = ReturnCode.UNKNOWN_FAILURE
            logger.exception("Unexpected error occurred")
            logger.info(
                "This failure was unexpected. Please report it with the command "
                f"you ran and relevant logs on GitHub: {BUG_REPORT_URL} or ask on "
                f"Discord: {DISCORD_URL}"
            )
            raise
        finally:
            if self._telemetry is not None:
                self._telemetry.record_command_completion(
                    self.name, self.return_code, dry_run=self.dry_run
                )

    def run_and_exit(self):
        """Run the workflow and exit the process with its return code."""
        try:
            self.run()
        finally:
            sys.exit(self.return_code)


class BaseDatasetWorkflow(BaseWorkflow, ABC):
    """Base workflow class with awareness of dataset layout and components."""

    def __init__(
        self,
        dpath_root: StrOrPathLike,
        name: str,
        fpath_layout: StrOrPathLike | None = None,
        verbose: bool = False,
        dry_run: bool = False,
        telemetry: bool | None = None,
        _skip_logfile: bool = False,
        _validate_layout: bool = True,
        _defer_telemetry_save: bool = False,
    ):
        """Initialize the workflow instance.

        Parameters
        ----------
        dpath_root : nipoppy.constants.StrOrPathLike
            Path the the root directory of the dataset.
        name : str
            Name of the workflow, used for logging.
        fpath_layout : nipoppy.constants.StrOrPathLike, optional
            Path to a custom layout file, by default None
        verbose : bool, optional
            If True, set the logger to DEBUG level, by default False
        dry_run : bool, optional
            If True, print commands without executing them, by default False
        telemetry : bool | None, optional
            Whether to enable telemetry for this run.
        _skip_logfile : bool, optional
            If True, do not write log to file, by default False
        _validate_layout : bool, optional
            If True, validate the layout during setup, by default True
        _defer_telemetry_save : bool, optional
            If True, skip saving the telemetry preference during ``run_setup``
            so a subclass (e.g. ``InitWorkflow``) can save it later once
            ``dpath_root`` exists, by default False
        """
        super().__init__(
            name=name, verbose=verbose, dry_run=dry_run, telemetry=telemetry
        )

        # `.nipoppy` is not created by default in version 0.3.4 and below
        self.dpath_root = is_nipoppy_project(dpath_root) or Path(dpath_root)
        self.fpath_layout = fpath_layout
        self._skip_logfile = _skip_logfile
        self._validate_layout = _validate_layout
        self._defer_telemetry_save = _defer_telemetry_save
        self._telemetry_choice: bool | None = None

        self.study = Study(
            DatasetLayout(
                dpath_root=self.dpath_root,
                fpath_config=self.fpath_layout,
            )
        )

    def generate_fpath_log(
        self,
        dnames_parent: str | list[str] | None = None,
        fname_stem: str | None = None,
    ) -> Path:
        """Generate a log file path."""
        if dnames_parent is None:
            dnames_parent = []
        if isinstance(dnames_parent, str):
            dnames_parent = [dnames_parent]
        if fname_stem is None:
            fname_stem = self.name
        dpath_log = self.study.layout.dpath_logs / PROGRAM_NAME / self.name
        for dname in dnames_parent:
            dpath_log = dpath_log / dname
        return dpath_log / add_path_timestamp(f"{fname_stem}{EXT_LOG}")

    def run_setup(self):
        """Run the setup part of the workflow."""
        if self._validate_layout:
            self.study.layout.validate()

        if not self._skip_logfile:
            logger.add_file_handler(self.generate_fpath_log())

        self._telemetry_choice = None
        if self.telemetry is None:
            try:
                choice = CONSOLE_STDOUT.confirm(
                    f"{PROGRAM_NAME} can send anonymous usage statistics "
                    "(command name, success/failure, version, and country "
                    "looked up from your IP address) to help guide development.\n"
                    "Enable telemetry for this dataset?",
                    kwargs_call={"default": False},
                )
            except (ExecutionError, EOFError):
                choice = None
            if choice is not None:
                self._telemetry_choice = choice
                self.telemetry = choice
                if not self._defer_telemetry_save:
                    self._save_telemetry_preference(choice, dry_run=self.dry_run)

        super().run_setup()

    def _save_telemetry_preference(self, choice: bool, dry_run: bool = False) -> None:
        """Persist the telemetry preference to the study's .env file."""
        fpath_dotenv = Path(
            process_template_str(FPATH_STUDY_DOTENV, dpath_root=self.dpath_root)
        )
        value = str(int(choice))
        saved = save_env_var(fpath_dotenv, TELEMETRY_ENV_VAR, value, dry_run=dry_run)
        dpath_user_dotenv = Path(FPATH_USER_DOTENV).parent
        global_hint = (
            "To apply it to all your datasets, run:\n"
            f"    mkdir -p {dpath_user_dotenv} && "
            f"echo '{TELEMETRY_ENV_VAR}={value}' >> {FPATH_USER_DOTENV}"
        )
        if saved:
            logger.info(f"Telemetry preference saved to {fpath_dotenv}. {global_hint}")
        else:
            logger.info(global_hint)

    @cached_property
    def curation_status_table(self) -> CurationStatusTable:
        """
        Load the curation status file if it exists.

        Otherwise, generate a new one.
        """
        fpath_table = Path(self.study.layout.fpath_curation_status)
        try:
            return self.study.curation_status_table
        except FileNotFoundError:
            logger.warning(
                f"Curation status file not found: {fpath_table}"
                ". Generating a new one on-the-fly"
            )
            table = generate_curation_status_table(
                manifest=self.study.manifest,
                dicom_dir_map=self.dicom_dir_map,
                dpath_downloaded=self.study.layout.dpath_pre_reorg,
                dpath_organized=self.study.layout.dpath_post_reorg,
                dpath_bidsified=self.study.layout.dpath_bids,
            )

            if not self.dry_run:
                table.save_with_backup(fpath_table)
            else:
                logger.info(
                    "Not writing curation status table to "
                    f"{fpath_table} since this is a dry run"
                )

            return table

    @cached_property
    def processing_status_table(self) -> ProcessingStatusTable:
        """
        Load the processing status file it it exists.

        Otherwise, return an empty processing status table.
        """
        try:
            return self.study.processing_status_table
        except FileNotFoundError:
            return ProcessingStatusTable()

    @cached_property
    def dicom_dir_map(self) -> DicomDirMap:
        """Get the DICOM directory mapping."""
        fpath_dicom_dir_map = self.study.config.DICOM_DIR_MAP_FILE
        if fpath_dicom_dir_map is not None and not Path(fpath_dicom_dir_map).exists():
            raise FileOperationError(
                f"DICOM directory map file not found: {fpath_dicom_dir_map}"
            )

        return DicomDirMap.load_or_generate(
            manifest=self.study.manifest,
            fpath_dicom_dir_map=fpath_dicom_dir_map,
            participant_first=self.study.config.DICOM_DIR_PARTICIPANT_FIRST,
        )
