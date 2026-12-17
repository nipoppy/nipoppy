"""Variable Definitions."""

import os
from enum import Enum
from typing import TypeVar

try:
    from nipoppy._version import __version__
except ImportError:
    __version__ = "unknown"

StrOrPathLike = TypeVar("StrOrPathLike", str, os.PathLike)

PROGRAM_NAME = "nipoppy"
PROGRAM_VERSION = __version__
NIPOPPY_DIR_NAME = ".nipoppy"
ZENODO_COMMUNITY_ID = "1c136bd0-655e-495f-8460-884751d4fdf4"

BUG_REPORT_URL = (
    "https://github.com/nipoppy/nipoppy/issues/new/choose?template=1-bug.yml"
)
DISCORD_URL = "https://discord.gg/2VMKFRpjkm"


class ConfigType(str, Enum):
    """Nipoppy configuration schema types."""

    STUDY = "study"
    PIPELINE = "pipeline"
    TRACKER = "tracker"
    LAYOUT = "layout"


SCHEMA_VERSION_INFO = {
    ConfigType.STUDY: {"current": "1.0"},
    ConfigType.PIPELINE: {"current": "1.0"},
    ConfigType.TRACKER: {"current": "1.0"},
    ConfigType.LAYOUT: {"current": "1.0"},
}


# BIDS
BIDS_SUBJECT_PREFIX = "sub-"
BIDS_SESSION_PREFIX = "ses-"
FAKE_SESSION_ID = "unnamed"

# substitutions
BIDS_PATH_INJECTION_PREFIX = "BIDS_PATH_INJECTION_"

# default config
DEFAULT_PIPELINE_STEP_NAME = "default"

# user-level config
FPATH_USER_CONFIG = "~/.nipoppy/config.json"

# file extensions
EXT_TAR = ".tar"
EXT_LOG = ".log"

# telemetry
TELEMETRY_ENDPOINT = "https://telemetry.nipoppy.org"  # need https:// for TLS
# Short export interval so the HTTP session is established before shutdown.
TELEMETRY_MAX_EXPORT_INTERVAL_MILLIS = 1000
# Short timeout so an unreachable collector cannot stall shutdown
TELEMETRY_EXPORT_TIMEOUT_SECONDS = 1
TELEMETRY_ENV_VAR = "NIPOPPY_TELEMETRY_ENABLED"
TELEMETRY_PROMPT_TIMEOUT_SECONDS = 10

# dotenv files
# from highest to lowest priority
FPATH_STUDY_DOTENV = "[[NIPOPPY_DPATH_ROOT]]/.env"
FPATH_USER_DOTENV = "~/.nipoppy/.env"
DEFAULT_DOTENV_PATHS = (FPATH_STUDY_DOTENV, FPATH_USER_DOTENV)


class ContainerCommandEnum(str, Enum):
    """Container commands."""

    APPTAINER = "apptainer"
    DOCKER = "docker"
    SINGULARITY = "singularity"


class PipelineTypeEnum(str, Enum):
    """Pipeline types."""

    BIDSIFICATION = "bidsification"
    PROCESSING = "processing"
    EXTRACTION = "extraction"
