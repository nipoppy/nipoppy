"""Unit tests for the Boutiques Python API integration."""

import importlib.metadata
import json
import logging
from pathlib import Path

import pytest
import pytest_mock

from nipoppy.exceptions import ConfigError, JSONError
from nipoppy.integrations.boutiques import (
    BoutiquesAPI,
    BoutiquesLegacyAPI,
    BoutiquesNextAPI,
    DescriptorFile,
    InvocationFile,
    JSONFile,
    _create_boutiques_api,
    boutiques_api,
)
from tests.conftest import DPATH_TEST_DATA


@pytest.fixture
def descriptor() -> DescriptorFile:
    # valid descriptor file
    return DescriptorFile.from_path(DPATH_TEST_DATA / "descriptor-valid.json")


@pytest.fixture
def invocation() -> InvocationFile:
    # valid invocation file
    return InvocationFile.from_path(DPATH_TEST_DATA / "invocation-valid.json5")


class TestJSONFile:
    @pytest.mark.parametrize(
        ("args", "source", "kwargs", "expected_dict"),
        [
            ([], "source", {}, {}),
            ([{"key1": "value1"}], Path("source"), {}, {"key1": "value1"}),
            ([], {}, {"key2": "value2"}, {"key2": "value2"}),
        ],
    )
    def test_init(self, args, source, kwargs, expected_dict):
        json_file = JSONFile(*args, source=source, **kwargs)

        assert json_file == expected_dict
        assert json_file.source == source

    def test_json_str(self):
        json_file = JSONFile({"key": "value"}, source="source")
        assert json_file.json_str == '{\n    "key": "value"\n}'

    @pytest.mark.parametrize("allow_json5", [True, False])
    def test_from_path_valid(
        self,
        allow_json5: bool,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        mocker: pytest_mock.MockerFixture,
    ):
        import nipoppy.integrations.boutiques

        monkeypatch.setattr(JSONFile, "allow_json5", allow_json5)
        mocked_load_json = mocker.spy(nipoppy.integrations.boutiques, "load_json")

        path = tmp_path / "test.json"
        content = '{"key": "value"}'
        path.write_text(content)

        json_file = JSONFile.from_path(path)

        assert isinstance(json_file, JSONFile)
        assert json_file.source == path
        assert json_file == {"key": "value"}
        mocked_load_json.assert_called_once_with(path, allow_json5=allow_json5)

    def test_from_path_invalid(self):
        with pytest.raises(
            TypeError,
            match="Expected a Path, got string_instead_of_path \\(str\\)\\.",
        ):
            JSONFile.from_path("string_instead_of_path")

    def test_from_json_str_valid(self, mocker: pytest_mock.MockerFixture):
        mocked_json_loads = mocker.spy(json, "loads")

        json_str = '{"key": "value"}'
        json_file = JSONFile.from_json_str(json_str)

        assert isinstance(json_file, JSONFile)
        assert json_file.source == json_str
        assert json_file == {"key": "value"}
        mocked_json_loads.assert_called_once_with(json_str)

    def test_from_json_str_invalid(self):
        with pytest.raises(
            TypeError,
            match="Expected a string, got 123 \\(int\\)\\.",
        ):
            JSONFile.from_json_str(123)

    def test_from_dict_valid(self):

        d = {"key": "value"}
        json_file = JSONFile.from_dict(d)

        assert isinstance(json_file, JSONFile)
        assert json_file.source == d
        assert json_file == {"key": "value"}

    def test_from_dict_invalid(self):
        with pytest.raises(
            TypeError,
            match="Expected a dict, got 123 \\(int\\)\\.",
        ):
            JSONFile.from_dict(123)


class TestDescriptorFile:
    @pytest.fixture
    def deprecated_descriptor(self) -> DescriptorFile:
        return DescriptorFile.from_path(DPATH_TEST_DATA / "descriptor-deprecated.json")

    def test_from_path_errors_with_json5(self, tmp_path: Path):
        path = tmp_path / "descriptor.json"
        content = "{name: 'test_app'}"  # Invalid JSON, valid JSON5 (single quotes)
        path.write_text(content)

        with pytest.raises(
            JSONError,
            match=f"Expecting property name enclosed in double quotes: {path}",
        ):
            DescriptorFile.from_path(path)

        assert DescriptorFile.allow_json5 is False

    @pytest.mark.parametrize("strict", [True, False])
    def test_validate(
        self,
        descriptor: DescriptorFile,
        strict: bool,
        mocker: pytest_mock.MockerFixture,
        caplog: pytest.LogCaptureFixture,
    ):
        mocked_validate_descriptor = mocker.spy(boutiques_api, "validate_descriptor")
        descriptor.validate(strict=strict)
        mocked_validate_descriptor.assert_called_once_with(descriptor)
        assert len(caplog.records) == 0

    def test_validate_deprecation_warning(
        self, deprecated_descriptor: DescriptorFile, caplog: pytest.LogCaptureFixture
    ):
        deprecated_descriptor.validate(strict=False)
        assert any(
            [
                record.levelno == logging.WARNING
                and "This will be deprecated in the future" in record.message
                for record in caplog.records
            ]
        )

    def test_validate_deprecation_error(self, deprecated_descriptor: DescriptorFile):
        with pytest.raises(
            ConfigError,
            match="Descriptor file .* contains Nipoppy-specific template variables",
        ):
            deprecated_descriptor.validate(strict=True)

    def test_generate_example_invocation(
        self, descriptor: DescriptorFile, mocker: pytest_mock.MockerFixture
    ):
        mocked_generate_example_invocation = mocker.spy(
            boutiques_api, "generate_example_invocation"
        )
        invocation_file = descriptor.generate_example_invocation()
        mocked_generate_example_invocation.assert_called_once_with(descriptor)
        assert isinstance(invocation_file, InvocationFile)


class TestInvocationFile:
    def test_from_path_allows_json5(self, tmp_path: Path):
        path = tmp_path / "invocation.json5"
        content = "{name: 'Invalid JSON, valid JSON5 (single quotes)'}"
        path.write_text(content)

        boutiques_file = InvocationFile.from_path(path)

        # valid
        assert boutiques_file == {"name": "Invalid JSON, valid JSON5 (single quotes)"}
        assert InvocationFile.allow_json5 is True

    def test_validate(
        self, descriptor: DescriptorFile, mocker: pytest_mock.MockerFixture
    ):
        mocked_validate_invocation = mocker.spy(boutiques_api, "validate_invocation")
        invocation = InvocationFile.from_path(
            DPATH_TEST_DATA / "invocation-valid.json5"
        )
        invocation.validate(descriptor=descriptor)
        mocked_validate_invocation.assert_called_once_with(
            invocation, descriptor=descriptor
        )


class TestBoutiquesAPI:
    def test_validate_descriptor(self, descriptor: DescriptorFile):
        assert boutiques_api.validate_descriptor(descriptor) is None

    @pytest.mark.parametrize(
        ("input_descriptor", "exception_class", "error_message"),
        [
            (
                "{}",
                TypeError,
                "Expected a DescriptorFile, got .",
            ),
            (
                "descriptor.json",
                TypeError,
                "Expected a DescriptorFile, got .",
            ),
            (
                DescriptorFile.from_json_str("{}"),
                ConfigError,
                "Descriptor {} is invalid",
            ),
            (
                DescriptorFile.from_path(DPATH_TEST_DATA / "descriptor-invalid.json"),
                ConfigError,
                f"Descriptor {DPATH_TEST_DATA / 'descriptor-invalid.json'} is invalid",
            ),
        ],
    )
    def test_validate_descriptor_error(
        self,
        input_descriptor: DescriptorFile,
        exception_class: type[Exception],
        error_message: str,
    ):
        with pytest.raises(exception_class, match=error_message):
            boutiques_api.validate_descriptor(input_descriptor)

    def test_validate_invocation(
        self, invocation: InvocationFile, descriptor: DescriptorFile
    ):
        assert (
            boutiques_api.validate_invocation(invocation, descriptor=descriptor) is None
        )

    @pytest.mark.parametrize(
        ("input_invocation", "exception_class", "error_message"),
        [
            (
                "{}",
                TypeError,
                "Expected an InvocationFile, got .",
            ),
            (
                "invocation.json",
                TypeError,
                "Expected an InvocationFile, got .",
            ),
            (
                InvocationFile.from_json_str('{"invalid_key": "value"}'),
                ConfigError,
                'Invocation {"invalid_key": "value"} is invalid',
            ),
            (
                InvocationFile.from_path(DPATH_TEST_DATA / "invocation-invalid.json"),
                ConfigError,
                f"Invocation {DPATH_TEST_DATA / 'invocation-invalid.json'} is invalid",
            ),
        ],
    )
    def test_validate_invocation_error(
        self,
        input_invocation: InvocationFile,
        descriptor: DescriptorFile,
        exception_class: type[Exception],
        error_message: str,
    ):
        with pytest.raises(exception_class, match=error_message):
            boutiques_api.validate_invocation(input_invocation, descriptor=descriptor)

    def test_generate_example_invocation(self, descriptor: DescriptorFile):
        invocation_file = boutiques_api.generate_example_invocation(descriptor)
        assert isinstance(invocation_file, InvocationFile)
        boutiques_api.validate_invocation(invocation_file, descriptor=descriptor)


class TestCreateBoutiquesAPI:
    @pytest.mark.parametrize(
        ("version", "api_class"),
        [("0.5.31", BoutiquesLegacyAPI), ("0.6.0", BoutiquesNextAPI)],
    )
    def test_create_boutiques_api(
        self,
        version: str,
        api_class: type[BoutiquesAPI],
        mocker: pytest_mock.MockerFixture,
    ):
        mocker.patch.object(importlib.metadata, "version", return_value=version)

        api = _create_boutiques_api()

        assert isinstance(api, api_class)
