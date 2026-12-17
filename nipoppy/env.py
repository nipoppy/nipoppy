"""Environment (.env) file helpers."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from dotenv import load_dotenv, set_key

from nipoppy.constants import DEFAULT_DOTENV_PATHS, StrOrPathLike
from nipoppy.logger import get_logger
from nipoppy.utils.utils import is_nipoppy_project, process_template_str

logger = get_logger()


def load_dotenv_files(
    dpath_root: Path, fpaths_dotenv: Iterable[str] = DEFAULT_DOTENV_PATHS
) -> None:
    """Load environment variables from .env files in priority order.

    Parameters
    ----------
    dpath_root : Path
        Root directory of the dataset (or current directory).
    fpaths_dotenv : Iterable[str], optional
        Template paths to .env files from highest to lowest priority,
        by default ``DEFAULT_DOTENV_PATHS``.
    """
    dpath_root = is_nipoppy_project(dpath_root) or dpath_root

    for fpath_dotenv in fpaths_dotenv:
        fpath_dotenv = process_template_str(
            fpath_dotenv,
            dpath_root=dpath_root,
        )
        fpath_dotenv = Path(fpath_dotenv).expanduser()
        if fpath_dotenv.is_file():
            # the logger only logs at INFO or higher at this point
            logger.info(f"Loading environment variables from {fpath_dotenv}")

            # load_dotenv logs warnings instead of raising exceptions
            # so no need to catch them
            load_dotenv(fpath_dotenv, override=False)


def save_env_var(
    fpath_dotenv: StrOrPathLike,
    key: str,
    value: str,
    dry_run: bool = False,
) -> bool:
    """Save an environment variable to a .env file.

    Parameters
    ----------
    fpath_dotenv : nipoppy.constants.StrOrPathLike
        Path to the target .env file.
    key : str
        Environment variable name.
    value : str
        Environment variable value.
    dry_run : bool, optional
        If True, skip writing to disk, by default False.

    Returns
    -------
    bool
        True if the variable was written to ``fpath_dotenv``, False otherwise
        (on ``dry_run`` or if writing fails due to ``OSError``).
    """
    if dry_run:
        return False

    try:
        set_key(fpath_dotenv, key, value, quote_mode="never")
    except OSError as e:
        logger.warning(f"Failed to save {key} to {fpath_dotenv}: {e}")
        return False

    return True
