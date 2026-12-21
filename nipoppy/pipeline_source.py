"""Record where installed pipeline bundles come from.

When a pipeline is installed, its source (a Zenodo record ID or a local path) and the
MD5 checksum of each file in the bundle are stored in a JSON file in the ``.nipoppy``
directory. These can later be compared to the installed files to check whether the
pipeline has been modified since installation.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from nipoppy.env import StrOrPathLike
from nipoppy.utils.utils import load_json, save_json

KEY_PIPELINES = "pipelines"
KEY_SOURCE = "source"
KEY_FILES = "files"


def get_file_md5(fpath: Path) -> str:
    """Calculate the MD5 checksum of a file (same as the one used by Zenodo)."""
    return hashlib.md5(Path(fpath).read_bytes()).hexdigest()


def get_pipeline_key(pipeline_name: str, pipeline_version: str) -> str:
    """Get the key used to identify a pipeline in the pipeline source file."""
    return f"{pipeline_name}-{pipeline_version}"


def get_bundle_md5s(dpath_bundle: StrOrPathLike) -> dict[str, str]:
    """Get the MD5 checksum of each file in a pipeline bundle.

    Keys are file paths relative to the bundle directory (with forward slashes).
    """
    dpath_bundle = Path(dpath_bundle)
    return {
        fpath.relative_to(dpath_bundle).as_posix(): get_file_md5(fpath)
        for fpath in sorted(dpath_bundle.rglob("*"))
        if fpath.is_file()
    }


def load_pipeline_sources(fpath_pipeline_source: StrOrPathLike) -> dict[str, dict]:
    """Load the recorded pipeline sources, or an empty dict if there are none."""
    fpath_pipeline_source = Path(fpath_pipeline_source)
    if not fpath_pipeline_source.exists():
        return {}
    return load_json(fpath_pipeline_source).get(KEY_PIPELINES, {})


def save_pipeline_source(
    fpath_pipeline_source: StrOrPathLike,
    pipeline_name: str,
    pipeline_version: str,
    source: str,
    dpath_bundle: StrOrPathLike,
):
    """Record the source and file checksums of an installed pipeline bundle.

    An existing entry for the same pipeline name and version is replaced.
    """
    fpath_pipeline_source = Path(fpath_pipeline_source)
    if fpath_pipeline_source.exists():
        content = load_json(fpath_pipeline_source)
    else:
        content = {}
    content.setdefault(KEY_PIPELINES, {})[
        get_pipeline_key(pipeline_name, pipeline_version)
    ] = {
        KEY_SOURCE: source,
        KEY_FILES: get_bundle_md5s(dpath_bundle),
    }
    fpath_pipeline_source.parent.mkdir(parents=True, exist_ok=True)
    save_json(content, fpath_pipeline_source)


def get_modified_files(
    recorded_md5s: dict[str, str], dpath_bundle: StrOrPathLike
) -> list[str]:
    """Get the files that were changed, added or removed since installation."""
    current_md5s = get_bundle_md5s(dpath_bundle)
    return [
        fname
        for fname in sorted(set(recorded_md5s) | set(current_md5s))
        if recorded_md5s.get(fname) != current_md5s.get(fname)
    ]
