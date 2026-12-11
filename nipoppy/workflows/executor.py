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
    _successes: dict[WorkItem, ResultT]
    _failures: dict[WorkItem, ResultT]

    @property
    def n_success(self) -> int:
        """Number of work items that succeeded."""
        return len(self._successes)

    @property
    def n_total(self) -> int:
        """Total number of work items."""
        return len(self._successes) + len(self._failures)


class Executor(ABC, Generic[ResultT]):
    """Abstract base class for executors."""

    @final
    def execute(self, items: Sequence[WorkItem]) -> ExecutorResult[ResultT]:
        """Validate and execute a sequence of work items."""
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
