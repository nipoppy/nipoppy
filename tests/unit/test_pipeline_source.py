"""Tests for the pipeline_source module."""

import hashlib
from pathlib import Path

import pytest

from nipoppy.pipeline_source import (
    get_bundle_md5s,
    get_file_md5,
    get_modified_files,
    get_pipeline_key,
    load_pipeline_sources,
    save_pipeline_source,
)
from nipoppy.utils.utils import load_json


@pytest.fixture()
def dpath_bundle(tmp_path: Path) -> Path:
    dpath_bundle = tmp_path / "my_pipeline-1.0.0"
    (dpath_bundle / "subdir").mkdir(parents=True)
    (dpath_bundle / "config.json").write_text("{}")
    (dpath_bundle / "invocation.json").write_text('{"arg": 1}')
    (dpath_bundle / "subdir" / "extra.txt").write_text("extra")
    return dpath_bundle


def test_get_file_md5(tmp_path: Path):
    fpath = tmp_path / "file.txt"
    fpath.write_bytes(b"content")
    assert get_file_md5(fpath) == hashlib.md5(b"content").hexdigest()


def test_get_pipeline_key():
    assert get_pipeline_key("my_pipeline", "1.0.0") == "my_pipeline-1.0.0"


def test_get_bundle_md5s(dpath_bundle: Path):
    assert get_bundle_md5s(dpath_bundle) == {
        "config.json": hashlib.md5(b"{}").hexdigest(),
        "invocation.json": hashlib.md5(b'{"arg": 1}').hexdigest(),
        "subdir/extra.txt": hashlib.md5(b"extra").hexdigest(),
    }


def test_load_pipeline_sources_no_file(tmp_path: Path):
    assert load_pipeline_sources(tmp_path / "pipeline-source.json") == {}


def test_save_pipeline_source(tmp_path: Path, dpath_bundle: Path):
    # the parent directory does not exist yet
    fpath_pipeline_source = tmp_path / ".nipoppy" / "pipeline-source.json"

    save_pipeline_source(
        fpath_pipeline_source,
        pipeline_name="my_pipeline",
        pipeline_version="1.0.0",
        source="zenodo.123456",
        dpath_bundle=dpath_bundle,
    )

    assert load_json(fpath_pipeline_source) == {
        "pipelines": {
            "my_pipeline-1.0.0": {
                "source": "zenodo.123456",
                "files": get_bundle_md5s(dpath_bundle),
            }
        }
    }


def test_save_pipeline_source_existing(tmp_path: Path, dpath_bundle: Path):
    """Test that other pipelines are kept and the same pipeline is replaced."""
    fpath_pipeline_source = tmp_path / "pipeline-source.json"
    for pipeline_name, source in [
        ("other_pipeline", "/path/to/other_pipeline"),
        ("my_pipeline", "zenodo.123456"),
        ("my_pipeline", "zenodo.654321"),
    ]:
        save_pipeline_source(
            fpath_pipeline_source,
            pipeline_name=pipeline_name,
            pipeline_version="1.0.0",
            source=source,
            dpath_bundle=dpath_bundle,
        )

    pipeline_sources = load_pipeline_sources(fpath_pipeline_source)
    assert set(pipeline_sources) == {"other_pipeline-1.0.0", "my_pipeline-1.0.0"}
    assert pipeline_sources["other_pipeline-1.0.0"]["source"] == (
        "/path/to/other_pipeline"
    )
    assert pipeline_sources["my_pipeline-1.0.0"]["source"] == "zenodo.654321"


def test_get_modified_files_unchanged(dpath_bundle: Path):
    assert get_modified_files(get_bundle_md5s(dpath_bundle), dpath_bundle) == []


def test_get_modified_files(dpath_bundle: Path):
    """Test that changed, added and removed files are all reported."""
    recorded_md5s = get_bundle_md5s(dpath_bundle)

    (dpath_bundle / "invocation.json").write_text('{"arg": 2}')
    (dpath_bundle / "new.json").write_text("{}")
    (dpath_bundle / "subdir" / "extra.txt").unlink()

    assert get_modified_files(recorded_md5s, dpath_bundle) == [
        "invocation.json",
        "new.json",
        "subdir/extra.txt",
    ]
