#!/usr/bin/env python
"""Script to automatically generate the sample study config file shown in the docs."""

from pathlib import Path

from packaging.version import Version

import nipoppy.utils.fileops
from nipoppy.env import PROGRAM_VERSION
from nipoppy.utils.utils import FPATH_SAMPLE_CONFIG, TEMPLATE_PIPELINE_PATH

DPATH_INSERTS = Path(__file__).parent.parent / "source" / "_inserts"

if __name__ == "__main__":
    program_version = Version(PROGRAM_VERSION)
    docs_version = (
        "latest"
        if (program_version.is_devrelease or program_version.local is not None)
        else PROGRAM_VERSION
    )

    DPATH_INSERTS.mkdir(parents=True, exist_ok=True)

    for source, dest in [
        (FPATH_SAMPLE_CONFIG, DPATH_INSERTS / "sample_study_config.json5"),
    ] + [
        (source, DPATH_INSERTS / source.name)
        for source in TEMPLATE_PIPELINE_PATH.glob("*.json5")
    ]:
        nipoppy.utils.fileops.copy_template(
            source,
            dest,
            substitutions={"version": docs_version},
            exist_ok=True,
        )
