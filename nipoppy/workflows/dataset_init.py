"""Workflow for init command."""

import os
import warnings
from pathlib import Path

from dotenv import set_key
from pydantic import ValidationError

from nipoppy.config.main import Config
from nipoppy.env import (
    BIDS_SESSION_PREFIX,
    BIDS_SUBJECT_PREFIX,
    FAKE_SESSION_ID,
    FPATH_STUDY_DOTENV,
    FPATH_USER_CONFIG,
    FPATH_USER_DOTENV,
    NIPOPPY_DIR_NAME,
    PROGRAM_VERSION,
    TELEMETRY_ENV_VAR,
    PipelineTypeEnum,
    StrOrPathLike,
)
from nipoppy.exceptions import FileOperationError, WorkflowError
from nipoppy.logger import get_logger
from nipoppy.tabular.manifest import Manifest
from nipoppy.utils import fileops
from nipoppy.utils.bids import (
    check_participant_id,
    check_session_id,
    session_id_to_bids_session_id,
)
from nipoppy.utils.utils import (
    DPATH_HPC,
    FPATH_SAMPLE_BIDS_DATASET_DESCRIPTION,
    FPATH_SAMPLE_BIDSIGNORE,
    FPATH_SAMPLE_CONFIG,
    FPATH_SAMPLE_MANIFEST,
    process_template_str,
)
from nipoppy.workflows.base import BaseDatasetWorkflow
from nipoppy.workflows.services.telemetry import (
    get_telemetry_preference,
    prompt_for_telemetry_preference,
)

logger = get_logger()


class InitWorkflow(BaseDatasetWorkflow):
    """Workflow for init command."""

    def __init__(
        self,
        dpath_root: Path,
        bids_source=None,
        mode="symlink",
        force=False,
        container_store: StrOrPathLike | None = None,
        fpath_layout: StrOrPathLike | None = None,
        default_config: bool = False,
        verbose: bool = False,
        dry_run: bool = False,
    ):
        """Initialize the workflow."""
        super().__init__(
            dpath_root=dpath_root,
            name="init",
            fpath_layout=fpath_layout,
            verbose=verbose,
            dry_run=dry_run,
            _skip_logfile=True,
            _validate_layout=False,
        )
        self.fname_readme = "README.md"
        self.bids_source = bids_source
        self.mode = mode
        self.force = force
        self.container_store = container_store
        self.default_config = default_config
        self._telemetry_choice: bool | None = None
        self._study_root_validated = False

    def run_setup(self):
        """Ask for a telemetry preference if none is recorded."""
        self._telemetry_choice = None
        self._study_root_validated = False
        if not self.dry_run and get_telemetry_preference() is None:
            self._validate_study_root()
            self._study_root_validated = True
            choice = prompt_for_telemetry_preference()
            if choice is not None:
                self._telemetry_choice = choice
                os.environ[TELEMETRY_ENV_VAR] = str(int(choice))
        super().run_setup()

    def run_main(self):
        """Create dataset directory structure.

        Create directories and add a readme in each.
        Copy boutiques descriptors and invocations.
        Copy default config files.
        Copy HPC config files.
        """
        if not self._study_root_validated:
            self._validate_study_root()
        if self._telemetry is not None:
            self._telemetry.record_location_async()

        if self.bids_source is None:
            fileops.copy(
                FPATH_SAMPLE_MANIFEST,
                self.study.layout.fpath_manifest,
                exist_ok=True,
                dry_run=self.dry_run,
            )
            logger.warning(
                f"Sample manifest file copied to {self.study.layout.fpath_manifest}. "
                "It should be edited to match your dataset."
            )
        else:
            self._handle_bids_source()
            self._init_manifest_from_bids_dataset()

        # create directories
        fileops.mkdir(self.dpath_root / NIPOPPY_DIR_NAME, dry_run=self.dry_run)
        for dpath in self.study.layout.get_paths(directory=True, include_optional=True):
            if self.bids_source is not None and dpath == self.study.layout.dpath_bids:
                continue
            elif (
                self.container_store is not None
                and dpath == self.study.layout.dpath_containers
            ):
                fileops.symlink(
                    self.container_store, dpath, force=self.force, dry_run=self.dry_run
                )
            else:
                fileops.mkdir(dpath, dry_run=self.dry_run)
                self._write_readme(
                    dpath, self.study.layout._dpath_descriptions.get(str(dpath))
                )

        # create empty pipeline config subdirectories
        for pipeline_type in PipelineTypeEnum:
            fileops.mkdir(
                self.study.layout.get_dpath_pipeline_store(pipeline_type),
                dry_run=self.dry_run,
            )

        # config file
        self._create_config_file()

        # copy dataset description file if specified in layout
        if (
            getattr(self.study.layout, "fpath_bids_dataset_description", None)
            is not None
        ):
            fileops.copy_template(
                FPATH_SAMPLE_BIDS_DATASET_DESCRIPTION,
                self.study.layout.fpath_bids_dataset_description,
                substitutions={"version": PROGRAM_VERSION},
                dry_run=self.dry_run,
                exist_ok=True,
            )

        # copy bidsignore file if specified in layout
        if getattr(self.study.layout, "fpath_bidsignore", None) is not None:
            fileops.copy(
                FPATH_SAMPLE_BIDSIGNORE,
                self.study.layout.fpath_bidsignore,
                exist_ok=True,
                dry_run=self.dry_run,
            )

        # copy HPC files
        fileops.copy(
            DPATH_HPC,
            self.study.layout.dpath_hpc,
            exist_ok=True,
            dry_run=self.dry_run,
        )

        if not self.dry_run and self._telemetry_choice is not None:
            self._save_telemetry_preference()

        logger.success(f"Successfully initialized a dataset at {self.dpath_root}!")

    def _save_telemetry_preference(self) -> None:
        """Persist the telemetry preference to the study's .env file."""
        fpath_dotenv = Path(
            process_template_str(FPATH_STUDY_DOTENV, dpath_root=self.dpath_root)
        )
        value = str(int(self._telemetry_choice))
        set_key(fpath_dotenv, TELEMETRY_ENV_VAR, value, quote_mode="never")
        dpath_user_dotenv = Path(FPATH_USER_DOTENV).parent
        logger.info(
            f"Telemetry preference saved to {fpath_dotenv}. "
            "To apply it to all your datasets, run:\n"
            f"    mkdir -p {dpath_user_dotenv} && "
            f"echo '{TELEMETRY_ENV_VAR}={value}' >> {FPATH_USER_DOTENV}"
        )

    def _validate_study_root(self) -> None:
        if not self.dpath_root.exists():
            return
        try:
            filenames = [f for f in self.dpath_root.iterdir() if f.name != ".DS_STORE"]
        except NotADirectoryError:
            raise FileOperationError(
                f"Study root path is an existing file: {self.dpath_root}"
            )

        if len(filenames) > 0:
            msg = f"Study root directory is non-empty: {self.dpath_root}"
            if self.force:
                logger.warning(f"{msg} `--force` specified, proceeding anyway.")
            else:
                raise FileOperationError(
                    f"{msg}. If this is intended, consider using the --force flag."
                )

    def _handle_bids_source(self) -> None:
        """Create bids source directory.

        Handles copy/move/symlink modes.
        If --force, attempt to remove the pre-existing conflicting bids source.
        """
        dpath = self.study.layout.dpath_bids

        # Handle edge case where we need to clobber existing data
        if dpath.exists() and self.force:
            fileops.rm(dpath, dry_run=self.dry_run)

        fileops.mkdir(dpath.parent, dry_run=self.dry_run)

        if self.mode == "copy":
            fileops.copy(self.bids_source, dpath, dry_run=self.dry_run)
        elif self.mode == "move":
            fileops.movetree(self.bids_source, dpath, dry_run=self.dry_run)
        elif self.mode == "symlink":
            fileops.symlink(self.bids_source, dpath, dry_run=self.dry_run)
        else:
            raise ValueError(f"Invalid mode: {self.mode}")

    def _create_config_file(self) -> None:
        """Write the study's config file."""
        fpath_user_config = Path(FPATH_USER_CONFIG).expanduser()
        fpath_default_config = FPATH_SAMPLE_CONFIG

        fpath_config_to_copy = fpath_default_config
        if not self.default_config and fpath_user_config.is_file():
            try:
                Config.load(fpath_user_config)
                fpath_config_to_copy = fpath_user_config
            except ValidationError as exception:
                logger.warning(
                    f"{fpath_user_config} is invalid:\n{exception}."
                    "\nFalling back to the default config file."
                )

        fileops.mkdir(self.study.layout.fpath_config.parent, dry_run=self.dry_run)
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore", category=UserWarning, message="Unable to replace"
            )
            fileops.copy_template(
                fpath_config_to_copy,
                self.study.layout.fpath_config,
                substitutions={"version": PROGRAM_VERSION},
                dry_run=self.dry_run,
                exist_ok=True,
            )
        if fpath_config_to_copy == fpath_default_config:
            logger.warning(
                f"Default config file copied to {self.study.layout.fpath_config}. "
                "It may need to be edited to match your dataset."
            )

    def _write_readme(self, dpath, description) -> None:
        if self.dry_run or description is None:
            return

        fpath_readme = dpath / self.fname_readme
        fpath_readme.write_text(f"{description}\n")

    def _init_manifest_from_bids_dataset(self) -> None:
        """Assume a BIDS dataset with session level folders.

        No BIDS validation is done.
        """
        if self.dry_run:
            return None
        df = {
            Manifest.col_participant_id: [],
            Manifest.col_visit_id: [],
            Manifest.col_session_id: [],
            Manifest.col_datatype: [],
        }
        bids_participant_ids = sorted(
            [
                x.name
                for x in (self.study.layout.dpath_bids).iterdir()
                if x.is_dir() and x.name.startswith(BIDS_SUBJECT_PREFIX)
            ]
        )

        logger.info("Creating a manifest file from the BIDS dataset content.")

        for bids_participant_id in bids_participant_ids:
            bids_session_ids = sorted(
                [
                    x.name
                    for x in (
                        self.study.layout.dpath_bids / bids_participant_id
                    ).iterdir()
                    if x.is_dir() and x.name.startswith(BIDS_SESSION_PREFIX)
                ]
            )
            if len(bids_session_ids) == 0:
                # if there are no session folders
                # we will add a fake session for this participant
                logger.warning(
                    "Could not find session-level folder(s) for participant "
                    f"{bids_participant_id}, using session {FAKE_SESSION_ID} "
                    "in the manifest"
                )
                bids_session_ids = [f"{session_id_to_bids_session_id(FAKE_SESSION_ID)}"]

            for bids_session_id in bids_session_ids:
                if (
                    bids_session_id
                    == f"{session_id_to_bids_session_id(FAKE_SESSION_ID)}"
                ):
                    # if the session is fake, we don't expect BIDS data
                    # to have session dir in the path
                    dpath_participant_session = (
                        self.study.layout.dpath_bids / bids_participant_id
                    )
                else:
                    dpath_participant_session = (
                        self.study.layout.dpath_bids
                        / bids_participant_id
                        / bids_session_id
                    )

                datatypes = sorted(
                    [
                        x.name
                        for x in (dpath_participant_session).iterdir()
                        if x.is_dir() and any(child.is_file() for child in x.iterdir())
                    ]
                )

                if len(datatypes) == 0:
                    logger.warning(
                        f"No files found in datatype folder {dpath_participant_session}. Skipping this folder."  # noqa: E501
                    )
                    continue

                df[Manifest.col_participant_id].append(
                    check_participant_id(bids_participant_id)
                )
                df[Manifest.col_session_id].append(check_session_id(bids_session_id))
                df[Manifest.col_datatype].append(datatypes)

        df[Manifest.col_visit_id] = df[Manifest.col_session_id]

        manifest = Manifest(df).validate()
        if manifest.empty:
            raise WorkflowError(
                f"No subjects found in BIDS source directory {self.bids_source}. "
                f"Expected {BIDS_SUBJECT_PREFIX}* directories directly inside it."
            )
        manifest.save_with_backup(
            self.study.layout.fpath_manifest, dry_run=self.dry_run
        )
