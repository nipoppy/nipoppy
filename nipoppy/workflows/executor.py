"""Base Executor class."""

from abc import ABC, abstractmethod
from collections import namedtuple
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Generic, TypeVar, final

from nipoppy.exceptions import InvalidArgumentError, ReturnCode

WorkItem = namedtuple("WorkItem", ["participant_id", "session_id"])

ResultT = TypeVar("ResultT")


@dataclass(frozen=True)
class ExecutorResult(Generic[ResultT]):
    """Result of an execution.

    Work items are mapped to their result, split by whether they succeeded.
    """

    return_code: ReturnCode
    successes: dict[WorkItem, ResultT]
    failures: dict[WorkItem, ResultT]


class Executor(ABC, Generic[ResultT]):
    """Abstract base class for executors."""

    @final
    def execute(self, items: Sequence[WorkItem]) -> ExecutorResult[ResultT]:
        """Validate and execute a sequence of work items."""
        if not isinstance(items, Sequence):
            raise InvalidArgumentError(
                f"{items=} ({type(items)}) is not an instance of collections.abc.Sequence."  # noqa: E501
            )
        invalid_items = [item for item in items if not isinstance(item, WorkItem)]
        if invalid_items:
            raise InvalidArgumentError(
                f"All items must be instances of WorkItem, got: {invalid_items}"
            )
        return self._execute(items)

    @abstractmethod
    def _execute(self, items: Sequence[WorkItem]) -> ExecutorResult[ResultT]:
        """Execute a sequence of validated work items."""
        raise NotImplementedError()
