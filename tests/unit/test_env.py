"""Tests for nipoppy.env dotenv helpers."""

import os
from pathlib import Path

import pytest
import pytest_mock

from nipoppy.env import load_dotenv_files, save_env_var


class TestLoadDotenvFiles:
    def test_loads_study_over_user_dotenv(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        restore_environment,
    ):
        """Study .env takes priority over user .env without overriding runtime env."""
        dpath_home = tmp_path / "home"
        fpath_user = dpath_home / ".nipoppy" / ".env"
        fpath_user.parent.mkdir(parents=True)
        fpath_user.write_text("VAR_A=user\nVAR_B=user\n")

        dpath_study = tmp_path / "study"
        dpath_study.mkdir()
        (dpath_study / ".env").write_text("VAR_A=study\n")

        monkeypatch.setenv("HOME", str(dpath_home))
        monkeypatch.delenv("VAR_A", raising=False)
        monkeypatch.delenv("VAR_B", raising=False)

        load_dotenv_files(dpath_study)

        assert os.environ["VAR_A"] == "study"
        assert os.environ["VAR_B"] == "user"


class TestSaveEnvVar:
    def test_creates_dotenv_file(self, tmp_path: Path):
        """Write key=value without quotes when .env does not exist."""
        fpath_dotenv = tmp_path / ".env"

        saved = save_env_var(fpath_dotenv, "MY_VAR", "1")

        assert saved is True
        assert fpath_dotenv.read_text() == "MY_VAR=1\n"

    def test_preserves_existing_keys(self, tmp_path: Path):
        """Updating or adding a key preserves unrelated keys in .env."""
        fpath_dotenv = tmp_path / ".env"
        fpath_dotenv.write_text("OTHER_VAR=hello")

        saved = save_env_var(fpath_dotenv, "MY_VAR", "1")

        assert saved is True
        content = fpath_dotenv.read_text()
        assert "OTHER_VAR=hello" in content
        assert "MY_VAR=1" in content

    def test_dry_run_skips_write(self, tmp_path: Path):
        """Do not create or modify .env when dry_run=True."""
        fpath_dotenv = tmp_path / ".env"

        saved = save_env_var(fpath_dotenv, "MY_VAR", "1", dry_run=True)

        assert saved is False
        assert not fpath_dotenv.exists()

    @pytest.mark.no_xdist
    def test_os_error_logs_warning_and_returns_false(
        self,
        tmp_path: Path,
        mocker: pytest_mock.MockerFixture,
        caplog: pytest.LogCaptureFixture,
    ):
        """Read-only or unwritable .env logs a warning instead of raising."""
        fpath_dotenv = tmp_path / ".env"
        mocker.patch("nipoppy.env.set_key", side_effect=PermissionError("read-only"))

        saved = save_env_var(fpath_dotenv, "MY_VAR", "1")

        assert saved is False
        assert f"Failed to save MY_VAR to {fpath_dotenv}" in caplog.text
