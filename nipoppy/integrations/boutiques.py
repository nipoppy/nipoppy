"""Integration layer for the Boutiques Python API."""

from __future__ import annotations

import importlib.metadata
import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import ClassVar, Self

import boutiques
from boutiques.util.utils import LoadError
from packaging.version import Version
from typing_extensions import override

from nipoppy.exceptions import ConfigError
from nipoppy.logger import get_logger
from nipoppy.utils.utils import TEMPLATE_REPLACE_PATTERN, load_json

BOUTIQUES_NEXT_VERSION = Version("0.6.0")

logger = get_logger()


class JSONFile(dict):
    """Representation of a JSON file."""

    allow_json5: ClassVar[bool] = False
    json_str_kwargs = {"indent": 4}

    def __init__(self, *args, source: str | Path | dict, **kwargs):
        super().__init__(*args, **kwargs)
        self.source = source

    @property
    def json_str(self) -> str:
        """Return the JSON string representation of the Boutiques file."""
        return json.dumps(self, **self.json_str_kwargs)

    @classmethod
    def from_path(cls, path: Path, /) -> Self:
        """Create a BoutiquesFile from a path."""
        if not isinstance(path, Path):
            raise TypeError(f"Expected a Path, got {path} ({type(path).__name__}).")
        return cls(load_json(path, allow_json5=cls.allow_json5), source=path)

    @classmethod
    def from_json_str(cls, json_str: str, /) -> Self:
        """Create a BoutiquesFile from a JSON string."""
        if not isinstance(json_str, str):
            raise TypeError(
                f"Expected a string, got {json_str} ({type(json_str).__name__})."
            )
        return cls(json.loads(json_str), source=json_str)

    @classmethod
    def from_dict(cls, d: dict, /) -> Self:
        """Create a BoutiquesFile as a shallow copy of a dictionary."""
        # TODO remove once BasePipelineWorkflow.invocation and
        # BasePipelineWorkflow.descriptor are typed as InvocationFile and DescriptorFile
        # respectively
        if not isinstance(d, dict):
            raise TypeError(f"Expected a dict, got {d} ({type(d).__name__}).")
        return cls(d.copy(), source=d)


class DescriptorFile(JSONFile):
    """Representation of a Boutiques descriptor file."""

    @override
    def validate(self, strict: bool = False) -> None:
        """
        Validate the descriptor file.

        Raises
        ------
        ConfigError
            If the descriptor is invalid.        ------
        """
        boutiques_api.validate_descriptor(self)

        if TEMPLATE_REPLACE_PATTERN.search(self.json_str) is not None:
            error_message = f"Descriptor file {self.source} contains Nipoppy-specific template variables. "  # noqa E501
            if strict:
                raise ConfigError(
                    error_message
                    + 'Please remove these variables, add a "container-image" field, and update "command-line" to include the pipeline executable. '  # noqa E501
                    + "See example here: https://zenodo.org/records/16876772?preview_file=descriptor.json."  # noqa E501
                )
            else:
                logger.warning(
                    error_message
                    + "This will be deprecated in the future: you should update this file following steps listed in https://nipoppy.readthedocs.io/en/0.4.1/changelog.html#release-0-4-1."  # noqa E501
                )

    def generate_example_invocation(self) -> InvocationFile:
        """Generate an example invocation for the descriptor."""
        return boutiques_api.generate_example_invocation(self)


class InvocationFile(JSONFile):
    """Representation of a Boutiques invocation file."""

    allow_json5: ClassVar[bool] = True

    @override
    def validate(self, descriptor: DescriptorFile) -> None:
        """Validate the invocation file against a descriptor file.

        Raises
        ------
        ConfigError
            If the invocation is invalid or if the descriptor cannot be loaded.
        """
        boutiques_api.validate_invocation(self, descriptor=descriptor)


class BoutiquesAPI(ABC):
    """Interface for the Boutiques Python API."""

    @abstractmethod
    def validate_descriptor(self, descriptor: DescriptorFile, /) -> None:
        """Validate a descriptor.

        Raises
        ------
        ConfigError
            If the descriptor is invalid.
        """
        ...

    @abstractmethod
    def validate_invocation(
        self, invocation: InvocationFile, *, descriptor: DescriptorFile
    ) -> None:
        """Validate an invocation against a descriptor.

        Raises
        ------
        ConfigError
            If the invocation is invalid or if the descriptor cannot be loaded.
        """
        ...

    @abstractmethod
    def generate_example_invocation(
        self, descriptor: DescriptorFile, /
    ) -> InvocationFile:
        """Generate an example invocation for a descriptor."""
        ...


class BoutiquesLegacyAPI(BoutiquesAPI):
    """Boutiques API for versions < 0.6.0."""

    @override
    def validate_descriptor(self, descriptor: DescriptorFile, /) -> None:  # noqa: D102
        if not isinstance(descriptor, DescriptorFile):
            raise TypeError(
                f"Expected a DescriptorFile, got {descriptor} ({type(descriptor).__name__})."  # noqa: E501
            )
        try:
            boutiques.validate(descriptor.json_str)
        except (
            boutiques.DescriptorValidationError,
            LoadError,
        ) as exception:
            raise ConfigError(
                f"Descriptor {descriptor.source} is invalid: run `bosh validate` for more details"  # noqa: E501
            ) from exception

    @override
    def validate_invocation(  # noqa: D102
        self, invocation: InvocationFile, *, descriptor: DescriptorFile
    ) -> None:
        if not isinstance(invocation, InvocationFile):
            raise TypeError(
                f"Expected an InvocationFile, got {invocation} ({type(invocation).__name__})."  # noqa: E501
            )
        self.validate_descriptor(descriptor)
        try:
            boutiques.invocation(
                "--invocation", invocation.json_str, descriptor.json_str
            )
        except (
            boutiques.InvocationValidationError,
            LoadError,
        ) as exception:
            raise ConfigError(
                f"Invocation {invocation.source} is invalid: {str(exception)}"
            ) from exception

    @override
    def generate_example_invocation(  # noqa: D102
        self, descriptor: DescriptorFile, /
    ) -> InvocationFile:
        self.validate_descriptor(descriptor)
        return InvocationFile.from_json_str(boutiques.example(descriptor.json_str))


class BoutiquesNextAPI(BoutiquesAPI):
    """Boutiques API for versions >= 0.6.0."""

    @override
    def validate_descriptor(self, descriptor: DescriptorFile, /) -> None:  # noqa: D102
        raise NotImplementedError(
            f"boutiques >= {BOUTIQUES_NEXT_VERSION} is not supported yet"
        )

    @override
    def validate_invocation(  # noqa: D102
        self, invocation: InvocationFile, *, descriptor: DescriptorFile
    ) -> None:
        raise NotImplementedError(
            f"boutiques >= {BOUTIQUES_NEXT_VERSION} is not supported yet"
        )

    @override
    def generate_example_invocation(  # noqa: D102
        self, descriptor: DescriptorFile, /
    ) -> InvocationFile:
        raise NotImplementedError(
            f"boutiques >= {BOUTIQUES_NEXT_VERSION} is not supported yet"
        )


def _create_boutiques_api() -> BoutiquesAPI:
    """Return a :class:`BoutiquesAPI` matching the installed ``boutiques`` version.

    Returns
    -------
    BoutiquesAPI

    """
    version = importlib.metadata.version("boutiques")
    if Version(version) < BOUTIQUES_NEXT_VERSION:
        return BoutiquesLegacyAPI()
    else:
        return BoutiquesNextAPI()


boutiques_api = _create_boutiques_api()
