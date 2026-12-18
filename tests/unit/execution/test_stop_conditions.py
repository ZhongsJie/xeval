"""Verify observable stopping, total deadlines, cleanup and audit provenance."""

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from tests.agent_helpers import SessionFixture
from xeval.application.service import run_evaluation
from xeval.config.agent import ConnectionConfig
from xeval.domain.events import Event, Evidence
from xeval.domain.tasks import BatchOptions, Task


class CheckpointAgent(SessionFixture):
    """Replay event groups and optionally wait, fail or cancel during cleanup."""

    def __init__(
        self,
        groups: list[list[dict]],
        *,
        delay: float = 0,
        wait: bool = False,
        stop_mode: str = "success",
        allocation_wait: bool = False,
        malformed: bool = False,
    ) -> None:
        """Configure deterministic observations without opening external resources."""
        self.groups = groups
        self.delay = delay
        self.wait = wait
        self.stop_mode = stop_mode
        self.allocation_wait = allocation_wait
        self.malformed = malformed
        self.sent: list[tuple[str, str]] = []
        self.stopped: list[str] = []
        self.closed_streams: list[str] = []
        self.responses: list[dict] = []
        self.sessions: list[str] = []
        self.closed = False
        self.ready = asyncio.Event()

    async def _allocate(self) -> str:
        """Allocate fresh sessions or wait to verify allocation is budgeted."""
        if self.allocation_wait:
            await asyncio.Event().wait()
        session = str(len(self.sessions))
        self.sessions.append(session)
        return session

    async def _submit(self, session: str, prompt: str) -> str:
        """Track submitted prompts and signal when execution has started."""
        self.sent.append((session, prompt))
        self.ready.set()
        return session

    async def stream(self, session: str) -> AsyncIterator[Evidence]:
        """Replay frame groups, then optionally block until the harness interrupts."""
        try:
            if self.malformed:
                yield Evidence(id="malformed", raw="bad json", parse_error="Invalid JSON")
            for index, group in enumerate(self.groups):
                await asyncio.sleep(self.delay)
                yield Evidence(id=f"frame-{index}", raw="original", data=group)
            if self.wait:
                await asyncio.Event().wait()
        finally:
            self.closed_streams.append(session)

    def normalize(self, record: Evidence, session: str) -> list[Event]:
        """Return public fields, retaining malformed evidence without fake events."""
        if record.parse_error:
            return []
        return [
            Event(
                evidence_id=record.id,
                terminal_status=(
                    "cancelled"
                    if item.get("data", {}).get("stopReason") == "cancelled"
                    else "error"
                    if item.get("data", {}).get("error")
                    else "completed"
                )
                if item["kind"] == "end"
                else None,
                **item,
            )
            for item in record.data
        ]

    async def respond(self, session: str, request: dict, response: dict) -> None:
        """Record interaction responses so stopping precedence is observable."""
        self.responses.append(response)

    async def stop(self, session: str) -> None:
        """Verify triggers were persisted before simulating a cleanup result."""
        self.stopped.append(session)
        if self.stop_mode == "slow":
            await asyncio.sleep(0.03)
        if self.stop_mode == "failed":
            raise RuntimeError("private cleanup error")
        if self.stop_mode == "cancelled":
            raise asyncio.CancelledError
        if self.stop_mode == "timeout":
            raise TimeoutError

    async def aclose(self) -> None:
        """Record the shared adapter's closure."""
        self.closed = True


def event_condition(**where: dict) -> dict:
    """Build a named event condition using the public configuration contract."""
    return {
        "id": "checkpoint",
        "name": "Observed checkpoint",
        "kind": "event",
        "config": {"where": where},
    }


def timeout_condition(seconds: float, identifier: str = "deadline") -> dict:
    """Build a named total execution deadline."""
    return {
        "id": identifier,
        "name": "Total execution deadline",
        "kind": "timeout",
        "config": {"seconds": seconds},
    }


async def execute(
    path: Path, agent: CheckpointAgent, **definition: object
) -> tuple[dict, Path, dict]:
    """Run one task without network access and expose its saved artifacts."""
    if "assertions" in definition:
        definition["graders"] = [
            {"id": "default", "type": "code", "assertions": definition.pop("assertions")}
        ]
    task = Task.model_validate(
        {"id": "checkpoint", "input": {"turns": [{"prompt": "hello"}]}, **definition}
    )
    summary = await run_evaluation(
        [task],
        BatchOptions(),
        ConnectionConfig(base_url="http://agent.test", token=SecretStr("secret")),
        path,
        lambda _: agent,
    )
    trial = summary["trials"][0]
    return trial, Path(summary["directory"]) / trial["trial_id"], summary


@pytest.mark.parametrize("stop_mode", ["ok", "failed", "timeout"])
@pytest.mark.parametrize("target,expected", [("xquick", "passed"), ("wrong", "failed")])
async def test_first_handoff_stops_on_correct_and_incorrect_route(
    tmp_path, target, expected, stop_mode
):
    agent = CheckpointAgent(
        [
            [
                {"kind": "handoff", "source_agent": "orchestrator", "target_agent": target},
                {"kind": "message", "output": "must not be normalized beyond checkpoint"},
            ],
            [{"kind": "end"}],
        ],
        stop_mode=stop_mode,
    )
    trial, directory, summary = await execute(
        tmp_path,
        agent,
        stop_conditions=[event_condition(kind={"equals": "handoff"})],
        assertions=[
            {
                "kind": "event",
                "config": {
                    "match": "first",
                    "where": {"kind": {"equals": "handoff"}},
                    "require": {"target_agent": {"equals": "xquick"}},
                },
            }
        ],
    )
    assert trial["execution_status"] == "completed"
    assert trial["evaluation_status"] == expected
    assert trial["termination_reason"] == "condition_stop"
    assert trial["stop_result"] == ("requested" if stop_mode == "ok" else "failed")
    assert agent.stopped == agent.closed_streams == ["0"] and agent.closed
    assert trial["outcome"]["status"] == "unknown"
    transcript = json.loads((directory / "transcript.json").read_text())
    record = json.loads(
        (directory / "assessments" / trial["assessment_id"] / "evaluation_record.json").read_text()
    )
    assert transcript["terminal_observed"] is False
    assert len(transcript["events"]) == 1
    assert len(transcript["evidence"][0]["data"]) == 2
    assert (
        transcript["stop_trigger"] == record["execution"]["stop_trigger"] == trial["stop_trigger"]
    )
    assert record["execution"]["capture_complete"] is True
    assert record["input"] == "Turn 1 user input:\nhello"
    audit = [json.loads(line) for line in (directory / "stops.jsonl").read_text().splitlines()]
    assert [item["status"] for item in audit] == [
        "requested",
        "submitted" if stop_mode == "ok" else "failed",
    ]
    assert audit[0]["evidence_id"] == "frame-0"


async def test_route_fields_are_conjunctive_and_first_matching_rule_wins(tmp_path):
    agent = CheckpointAgent(
        [
            [{"kind": "handoff", "source_agent": "other", "target_agent": "xquick"}],
            [{"kind": "handoff", "source_agent": "orchestrator", "target_agent": "wrong"}],
            [{"kind": "handoff", "source_agent": "orchestrator", "target_agent": "xquick"}],
        ]
    )
    condition = event_condition(
        kind={"equals": "handoff"},
        source_agent={"equals": "orchestrator"},
        target_agent={"equals": "xquick"},
    )
    trial, directory, _ = await execute(
        tmp_path,
        agent,
        stop_conditions=[condition, {**condition, "id": "second"}],
    )
    assert trial["stop_trigger"]["condition_id"] == "checkpoint"
    assert trial["stop_trigger"]["evidence_id"] == "frame-2"
    assert len((directory / "events.jsonl").read_text().splitlines()) == 3


@pytest.mark.parametrize(
    "event,where",
    [
        (
            {"kind": "tool_result", "tool_name": "oa-search", "output": {"items": [1]}},
            {
                "kind": {"equals": "tool_result"},
                "tool_name": {"equals": "oa-search"},
                "output.items": {"non_empty": True},
            },
        ),
        (
            {"kind": "message", "output": "found result"},
            {"kind": {"equals": "message"}, "output": {"contains": "result"}},
        ),
        (
            {"kind": "tool_call", "tool_name": "search", "input": {"a.b": None}},
            {
                "kind": {"equals": "tool_call"},
                "/input/a.b": {"equals": None},
                "input.absent": {"exists": False},
            },
        ),
    ],
)
async def test_other_canonical_fields_can_trigger_stopping(tmp_path, event, where):
    trial, _, _ = await execute(
        tmp_path,
        CheckpointAgent([[event]]),
        stop_conditions=[event_condition(**where)],
    )
    assert trial["termination_reason"] == "condition_stop"


async def test_event_stop_precedes_interaction_response_and_stops_future_turns(tmp_path):
    agent = CheckpointAgent(
        [
            [
                {
                    "kind": "interaction",
                    "interaction_type": "confirm",
                    "data": {"type": "confirm"},
                }
            ]
        ]
    )
    trial, _, _ = await execute(
        tmp_path,
        agent,
        input={"turns": [{"prompt": "first"}, {"prompt": "unsubmitted"}]},
        stop_conditions=[event_condition(kind={"equals": "interaction"})],
        interactions=[{"event_type": "confirm", "response": {"answer": "yes"}}],
    )
    assert len(trial["turns"]) == len(agent.sent) == 1
    assert trial["termination_reason"] == "condition_stop"
    assert not agent.responses


@pytest.mark.parametrize(
    "stop_mode,status",
    [
        ("failed", "completed"),
        ("timeout", "completed"),
        ("cancelled", "cancelled"),
    ],
)
async def test_cleanup_failure_preserves_observed_checkpoint_unless_cancelled(
    tmp_path, stop_mode, status
):
    trial, directory, summary = await execute(
        tmp_path,
        CheckpointAgent([[{"kind": "handoff"}]], stop_mode=stop_mode),
        stop_conditions=[event_condition(kind={"equals": "handoff"})],
        assertions=[{"kind": "event", "config": {"require": {"kind": {"equals": "handoff"}}}}],
    )
    completed = status == "completed"
    assert trial["execution_status"] == status
    assert summary["passed"] == int(completed)
    assert trial["evaluation_status"] == ("passed" if completed else "indeterminate")
    assert (
        json.loads(
            (
                directory / "assessments" / trial["assessment_id"] / "evaluation_record.json"
            ).read_text()
        )["execution"]["capture_complete"]
        is completed
    )
    assert trial["stop_result"] == ("cancelled" if stop_mode == "cancelled" else "failed")
    assert len((directory / "stops.jsonl").read_text().splitlines()) == 2


async def test_total_timeout_crosses_turns_and_records_no_fake_event_reference(
    tmp_path, monkeypatch
):
    clock = [0.0]
    monkeypatch.setattr("xeval.execution.lifecycle.monotonic", lambda: clock[0])

    class TimedTurnsAgent(CheckpointAgent):
        """Advance the execution clock per send without relying on wall-clock jitter."""

        async def _submit(self, session: str, prompt: str) -> str:
            """Spend a fixed budget on each turn to cross the shared deadline."""
            clock[0] += 0.6
            return await super()._submit(session, prompt)

    agent = TimedTurnsAgent([[{"kind": "end"}]])
    trial, directory, _ = await execute(
        tmp_path,
        agent,
        input={
            "turns": [
                {"prompt": "one", "timeout": 10},
                {"prompt": "two", "timeout": 10},
                {"prompt": "three"},
            ]
        },
        stop_conditions=[timeout_condition(1)],
    )
    assert trial["termination_reason"] == "task_timeout"
    assert [turn["execution_status"] for turn in trial["turns"]] == ["completed", "error"]
    assert len(agent.sent) == 2 and agent.stopped == ["0"]
    trigger = trial["stop_trigger"]
    assert trigger["condition_kind"] == "timeout" and trigger["turn_index"] == 2
    assert trigger["evidence_id"] is trigger["event_id"] is trigger["event_kind"] is None
    assert trigger["elapsed_seconds"] >= 1
    record = json.loads(
        (directory / "assessments" / trial["assessment_id"] / "evaluation_record.json").read_text()
    )
    assert record["execution"]["capture_complete"] is False
    assert record["execution"]["stop_trigger"] == trigger


@pytest.mark.parametrize("allocation_wait", [False, True])
async def test_total_timeout_fires_without_any_incoming_events(tmp_path, allocation_wait):
    agent = CheckpointAgent([], wait=True, allocation_wait=allocation_wait)
    trial, directory, _ = await execute(
        tmp_path,
        agent,
        stop_conditions=[timeout_condition(0.01)],
    )
    assert trial["execution_status"] == "error"
    assert trial["termination_reason"] == "task_timeout"
    assert trial["stop_trigger"]["evidence_id"] is None
    assert agent.stopped == ([] if allocation_wait else ["0"])
    audit = [json.loads(line) for line in (directory / "stops.jsonl").read_text().splitlines()]
    assert audit[-1]["status"] == ("not_requested" if allocation_wait else "submitted")


async def test_input_timeout_remains_independent_of_total_conditions(tmp_path):
    trial, _, _ = await execute(
        tmp_path,
        CheckpointAgent([], wait=True),
        input={"turns": [{"prompt": "hello", "timeout": 0.01}]},
        stop_conditions=[timeout_condition(1)],
    )
    assert trial["termination_reason"] == "turn_timeout"
    assert trial["stop_trigger"] is None and trial["execution_status"] == "error"


async def test_timeout_conditions_are_or_with_order_breaking_equal_deadlines(tmp_path):
    trial, _, _ = await execute(
        tmp_path,
        CheckpointAgent([], wait=True),
        stop_conditions=[
            timeout_condition(1, "later"),
            timeout_condition(0.01, "first"),
            timeout_condition(0.01, "equal"),
        ],
    )
    assert trial["stop_trigger"]["condition_id"] == "first"


@pytest.mark.parametrize(
    "error,cancelled,status",
    [(True, False, "error"), (False, True, "cancelled"), (False, False, "completed")],
)
async def test_natural_terminal_is_not_replaced_by_event_condition(
    tmp_path, error, cancelled, status
):
    trial, _, _ = await execute(
        tmp_path,
        CheckpointAgent(
            [
                [
                    {
                        "kind": "end",
                        "data": {"error": error, "stopReason": "cancelled" if cancelled else "end"},
                    }
                ]
            ]
        ),
        stop_conditions=[event_condition(kind={"equals": "end"})],
    )
    assert trial["termination_reason"] == "agent_end"
    assert trial["execution_status"] == status and trial["stop_trigger"] is None


async def test_delta_does_not_trigger_and_malformed_prefix_remains_uncertain(tmp_path):
    agent = CheckpointAgent(
        [
            [{"kind": "message", "output": "ready", "message_format": "delta"}],
            [{"kind": "handoff", "target_agent": "xquick"}],
        ],
        malformed=True,
    )
    trial, _, _ = await execute(
        tmp_path,
        agent,
        stop_conditions=[
            event_condition(kind={"equals": "message"}),
            {**event_condition(kind={"equals": "handoff"}), "id": "handoff"},
        ],
        assertions=[
            {
                "kind": "event",
                "config": {
                    "match": "first",
                    "where": {"kind": {"equals": "handoff"}},
                    "require": {"target_agent": {"equals": "xquick"}},
                },
            }
        ],
    )
    assert trial["stop_trigger"]["condition_id"] == "handoff"
    assert trial["evaluation_status"] == "indeterminate"


async def test_external_cancellation_preserves_partial_capture_and_cleanup(tmp_path):
    agent = CheckpointAgent([], wait=True)
    running = asyncio.create_task(execute(tmp_path, agent, stop_conditions=[timeout_condition(10)]))
    await asyncio.wait_for(agent.ready.wait(), timeout=1)
    running.cancel()
    trial, _, _ = await asyncio.wait_for(running, timeout=1)
    assert trial["execution_status"] == "cancelled"
    assert trial["stop_trigger"] is None
    assert agent.stopped == ["0"] and agent.closed


@pytest.mark.parametrize(
    "condition",
    [
        {"id": "x", "name": "x", "kind": "other", "config": {}},
        {"id": "x", "name": "x", "kind": "event", "config": {"where": {}}},
        {"id": "x", "kind": "event", "config": {"where": {"kind": {"equals": "handoff"}}}},
        {"name": "x", "kind": "timeout", "config": {"seconds": 1}},
        {"id": " ", "name": "x", "kind": "timeout", "config": {"seconds": 1}},
        {"id": "x", "name": " ", "kind": "timeout", "config": {"seconds": 1}},
        timeout_condition(0),
        timeout_condition(-1),
        timeout_condition(float("inf")),
        timeout_condition(float("nan")),
        timeout_condition(True),
        timeout_condition("1"),
        {**timeout_condition(1), "where": {"kind": {"equals": "handoff"}}},
        {**event_condition(kind={"equals": "handoff"}), "seconds": 1},
        {"id": "x", "name": "x", "kind": "event"},
        {"id": "x", "name": "x", "kind": "timeout"},
        {"id": "x", "name": "x", "kind": "event", "where": {"kind": {"equals": "handoff"}}},
        {"id": "x", "name": "x", "kind": "timeout", "seconds": 1},
        {**timeout_condition(1), "config": None},
        {**timeout_condition(1), "config": {}},
        {**timeout_condition(1), "config": {"where": {"kind": {"equals": "handoff"}}}},
        {**event_condition(kind={"equals": "handoff"}), "config": {"seconds": 1}},
        {**timeout_condition(1), "config": {"seconds": 1, "unknown": True}},
        {
            **event_condition(kind={"equals": "handoff"}),
            "config": {
                "where": {"kind": {"equals": "handoff"}},
                "seconds": 1,
            },
        },
        event_condition(**{"data.target": {"equals": "xquick"}}),
        event_condition(**{"output..field": {"exists": True}}),
    ],
)
def test_invalid_condition_configuration_is_rejected_before_execution(condition):
    with pytest.raises(ValidationError):
        Task(id="invalid", input={"turns": [{"prompt": "hello"}]}, stop_conditions=[condition])


def test_condition_ids_are_unique():
    with pytest.raises(ValidationError, match="IDs must be unique"):
        Task(
            id="duplicate",
            input={"turns": [{"prompt": "hello"}]},
            stop_conditions=[timeout_condition(1), timeout_condition(2)],
        )


async def test_unmatched_condition_reaches_natural_end_and_missing_assertion_fails(tmp_path):
    agent = CheckpointAgent([[{"kind": "message", "output": "no route"}], [{"kind": "end"}]])
    trial, directory, _ = await execute(
        tmp_path,
        agent,
        stop_conditions=[event_condition(kind={"equals": "handoff"})],
        assertions=[
            {
                "kind": "event",
                "config": {
                    "match": "first",
                    "where": {"kind": {"equals": "handoff"}},
                    "require": {"target_agent": {"equals": "xquick"}},
                },
            }
        ],
    )
    assert trial["termination_reason"] == "agent_end" and trial["stop_trigger"] is None
    assert trial["evaluation_status"] == "failed" and not agent.stopped
    assert not (directory / "stops.jsonl").exists()


async def test_checkpoint_still_evaluates_requirements_for_unobserved_later_actions(tmp_path):
    trial, _, _ = await execute(
        tmp_path,
        CheckpointAgent([[{"kind": "handoff"}]]),
        stop_conditions=[event_condition(kind={"equals": "handoff"}), timeout_condition(1)],
        assertions=[{"kind": "tool_called", "config": {"tool": "later-tool"}}],
    )
    assert trial["termination_reason"] == "condition_stop"
    assert trial["evaluation_status"] == "failed"


async def test_expired_deadline_beats_terminal_from_synchronous_adapter(tmp_path, monkeypatch):
    from time import monotonic

    agent = CheckpointAgent([[{"kind": "end"}]])
    normalize = agent.normalize
    expired_at = monotonic() + 100

    def normalize_after_deadline(record: Evidence, session: str) -> list[Event]:
        """Move the execution clock after decoding, without yielding to asyncio."""
        events = normalize(record, session)
        monkeypatch.setattr("xeval.execution.lifecycle.monotonic", lambda: expired_at)
        return events

    monkeypatch.setattr(agent, "normalize", normalize_after_deadline)
    trial, directory, _ = await execute(
        tmp_path,
        agent,
        stop_conditions=[timeout_condition(1)],
    )
    assert trial["termination_reason"] == "task_timeout"
    assert not trial["turns"][0]["terminal_observed"]
    assert len((directory / "events.jsonl").read_text().splitlines()) == 1


async def test_condition_state_is_isolated_across_repeated_concurrent_trials(tmp_path):
    agent = CheckpointAgent([[{"kind": "handoff"}]])
    task = Task(
        id="isolated",
        input={"turns": [{"prompt": "hello"}]},
        stop_conditions=[event_condition(kind={"equals": "handoff"}), timeout_condition(1)],
    )
    summary = await run_evaluation(
        [task],
        BatchOptions(repeat=3, concurrency=2),
        ConnectionConfig(base_url="http://agent.test", token=SecretStr("secret")),
        tmp_path,
        lambda _: agent,
    )
    assert len(set(agent.sessions)) == len(agent.stopped) == 3
    assert all(trial["termination_reason"] == "condition_stop" for trial in summary["trials"])
    assert all(trial["stop_trigger"]["condition_id"] == "checkpoint" for trial in summary["trials"])


async def test_adapter_timeout_does_not_falsely_trigger_configured_deadline(tmp_path):
    class RequestTimeoutAgent(CheckpointAgent):
        """Simulate an independent transport timeout before the task deadline."""

        async def _submit(self, session: str, prompt: str) -> str:
            """Fail immediately without waiting for the configured execution limit."""
            raise TimeoutError

    trial, directory, _ = await execute(
        tmp_path,
        RequestTimeoutAgent([]),
        stop_conditions=[timeout_condition(60)],
    )
    assert trial["execution_status"] == "error"
    assert trial["stop_trigger"] is trial["termination_reason"] is None
    assert not (directory / "stops.jsonl").exists()


async def test_checkpoint_cleanup_uses_its_own_time_budget(tmp_path):
    trial, _, _ = await execute(
        tmp_path,
        CheckpointAgent([[{"kind": "handoff"}]], stop_mode="slow"),
        stop_conditions=[event_condition(kind={"equals": "handoff"}), timeout_condition(0.02)],
    )
    assert trial["execution_status"] == "completed"
    assert trial["termination_reason"] == "condition_stop"
    assert trial["duration"] >= 0.03
    assert trial["stop_trigger"]["elapsed_seconds"] < 0.02
