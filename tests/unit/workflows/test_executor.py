"""Tests for the base Executor class."""

import dataclasses
from collections.abc import Sequence

import pytest
import pytest_mock

from nipoppy.exceptions import InvalidArgumentError, ReturnCode
from nipoppy.workflows.executor import Executor, ExecutorResult, WorkItem


class DummyExecutor(Executor[None]):
    """Minimal concrete executor that succeeds on every item."""

    def _execute(self, items: Sequence[WorkItem]) -> ExecutorResult[None]:
        return ExecutorResult(
            return_code=ReturnCode.SUCCESS,
            _successes=dict.fromkeys(items),
            _failures={},
        )


class TestWorkItem:
    def test_fields(self):
        """Test that WorkItem exposes participant and session IDs."""
        item = WorkItem(participant_id="P01", session_id="1")
        assert item.participant_id == "P01"
        assert item.session_id == "1"

    def test_immutable_and_hashable(self):
        """Test that WorkItem is immutable and usable as a dict key."""
        item = WorkItem(participant_id="P01", session_id="1")
        with pytest.raises(AttributeError):
            item.participant_id = "P02"
        assert hash(item) == hash(WorkItem("P01", "1"))
        assert {item: "result"}[WorkItem("P01", "1")] == "result"


class TestExecutorResult:
    def test_frozen(self):
        """Test that assigning to a field raises an error."""
        result = ExecutorResult(ReturnCode.SUCCESS, {}, {})
        with pytest.raises(dataclasses.FrozenInstanceError):
            result.return_code = ReturnCode.FAILURE

    @pytest.mark.parametrize("n_successes,n_failures", [(0, 0), (2, 0), (0, 3), (2, 3)])
    def test_counts(self, n_successes: int, n_failures: int):
        """Test that n_success and n_total count the successes and all items."""
        successes = {WorkItem(f"P{i}", "S1"): None for i in range(n_successes)}
        failures = {WorkItem(f"P{i}", "S1"): None for i in range(n_failures)}
        result = ExecutorResult(ReturnCode.SUCCESS, successes, failures)
        assert result.n_success == n_successes
        assert result.n_total == n_successes + n_failures


class TestExecute:
    @pytest.mark.parametrize(
        "items",
        [
            [],
            [WorkItem("01", "1")],
            (WorkItem("01", "1"), WorkItem("01", "2")),
            [WorkItem(None, None)],
        ],
    )
    def test_valid_items(self, items):
        """Test that valid items are passed through to _execute."""
        result = DummyExecutor().execute(items)
        assert result._successes == dict.fromkeys(items)
        assert result._failures == {}

    def test_delegates_to_execute(self, mocker: pytest_mock.MockFixture):
        """Test that execute calls _execute with the validated items."""
        executor = DummyExecutor()
        spy = mocker.spy(executor, "_execute")
        items = [WorkItem("01", "1")]
        executor.execute(items)
        spy.assert_called_once_with(items)

    @pytest.mark.parametrize(
        "items",
        [
            [("01", "1")],
            [WorkItem("01", "1"), ("01", "2")],
            ["01"],
            "01",
        ],
    )
    def test_error_if_not_work_item(self, items):
        """Test that an error is raised when an item is not a WorkItem."""
        with pytest.raises(
            InvalidArgumentError, match="All items must be instances of WorkItem"
        ):
            DummyExecutor().execute(items)

    def test_no_execution_on_invalid_input(self, mocker: pytest_mock.MockFixture):
        """Test that _execute is not called if validation fails."""
        executor = DummyExecutor()
        spy = mocker.spy(executor, "_execute")
        with pytest.raises(InvalidArgumentError):
            executor.execute([("01", "1")])
        spy.assert_not_called()
