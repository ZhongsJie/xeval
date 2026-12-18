import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from pydantic import SecretStr

from tests.agent_helpers import SessionFixture
from xeval.application.service import run_evaluation
from xeval.config.agent import ConnectionConfig
from xeval.domain.events import Event, Evidence, TokenUsage
from xeval.domain.tasks import BatchOptions, Task


class ConversationAgent(SessionFixture):
    """Track sequential sends, closed streams and interruptions in each session."""

    def __init__(self, mode: str = "normal", delay: float = 0) -> None:
        """Select the second turn's behavior and each successful turn's latency."""
        self.mode = mode
        self.delay = delay
        self.sessions: list[str] = []
        self.sent: list[tuple[str, str]] = []
        self.closed_streams: list[tuple[str, int]] = []
        self.stopped: list[str] = []
        self.responses: list[dict] = []
        self.closed = False

    async def _allocate(self) -> str:
        """Allocate a fresh conversation for each independent Trial."""
        session = f"session-{len(self.sessions)}"
        self.sessions.append(session)
        return session

    async def _submit(self, session: str, prompt: str) -> str:
        """Verify prior capture closed before accepting another input."""
        prior = sum(identifier == session for identifier, _ in self.sent)
        if prior:
            assert (session, prior) in self.closed_streams
        self.sent.append((session, prompt))
        if prior == 1 and self.mode == "send_failure":
            raise RuntimeError("private failure")
        return session

    async def stream(self, session: str) -> AsyncIterator[Evidence]:
        """Emit partial evidence, then a terminal or the selected interruption."""
        index = sum(identifier == session for identifier, _ in self.sent)
        prefix = f"{session}-{index}"
        try:
            yield Evidence(id=prefix, raw="original", data={"type": "chat", "index": index})
            if index == 2:
                if self.mode == "timeout":
                    await asyncio.Event().wait()
                if self.mode == "cancelled":
                    raise asyncio.CancelledError()
                if self.mode == "stream_end":
                    return
                if self.mode in {"blocked", "checkpoint", "respond"}:
                    yield Evidence(
                        id=prefix + "-question",
                        raw="question",
                        data={"type": "confirm", "questionId": "question"},
                    )
            await asyncio.sleep(self.delay)
            yield Evidence(
                id=prefix + "-end",
                raw="end",
                event_id=prefix + "-end",
                data={"type": "end", "error": index == 2 and self.mode == "error"},
            )
        finally:
            self.closed_streams.append((session, index))

    def normalize(self, evidence: Evidence, session: str) -> list[Event]:
        """Expose canonical messages, confirmations and per-turn terminal usage."""
        kind = evidence.data["type"]
        return [
            Event(
                kind={"chat": "message", "confirm": "interaction", "end": "end"}[kind],
                evidence_id=evidence.id,
                session_id=session,
                output=f"answer {evidence.data['index']}" if kind == "chat" else None,
                token_usage=TokenUsage(total_tokens=10, evidence_ids=[evidence.id])
                if kind == "end"
                else None,
                interaction_type="confirm" if kind == "confirm" else None,
                terminal_status=("error" if evidence.data.get("error") else "completed")
                if kind == "end"
                else None,
                interaction_id="question" if kind == "confirm" else None,
                data=evidence.data,
            )
        ]

    async def respond(self, session: str, request: dict, response: dict) -> None:
        """Record the explicit reply without starting another conversation turn."""
        self.responses.append(response)

    async def stop(self, session: str) -> None:
        """Track remote cleanup after an incomplete turn or checkpoint."""
        self.stopped.append(session)

    async def aclose(self) -> None:
        """Record closure of the shared batch adapter."""
        self.closed = True


async def run_conversation(
    path: Path, task: Task, adapter: ConversationAgent, repeat: int = 1
) -> dict:
    """Execute without external connections and return persisted batch results."""
    return await run_evaluation(
        [task],
        BatchOptions(repeat=repeat, concurrency=2),
        ConnectionConfig(base_url="http://agent.test", token=SecretStr("secret")),
        path,
        lambda _: adapter,
    )


@pytest.mark.asyncio
async def test_ordered_turns_share_context_but_repetitions_have_fresh_sessions(tmp_path):
    task = Task(
        id="conversation",
        input={"turns": [{"prompt": "first"}, {"prompt": "second", "timeout": 10}]},
        graders=[
            {
                "type": "code",
                "id": "second-answer",
                "assertions": [
                    {
                        "kind": "event",
                        "config": {
                            "where": {"turn_index": {"equals": 2}, "kind": {"equals": "message"}},
                            "require": {"output": {"equals": "answer 2"}},
                        },
                    }
                ],
            }
        ],
    )
    adapter = ConversationAgent()
    summary = await run_conversation(tmp_path, task, adapter, repeat=2)
    assert summary["passed"] == 2
    assert len(adapter.sessions) == 2
    assert adapter.stopped == [] and adapter.closed
    for trial in summary["trials"]:
        assert [prompt for session, prompt in adapter.sent if session == trial["session_id"]] == [
            "first",
            "second",
        ]
        assert [turn["timeout"] for turn in trial["turns"]] == [600, 10]
        assert all(turn["terminal_observed"] for turn in trial["turns"])
        assert trial["token_usage"]["total_tokens"] == 20
        directory = Path(summary["directory"]) / trial["trial_id"]
        transcript = json.loads((directory / "transcript.json").read_text())
        record = json.loads(
            (
                directory / "assessments" / trial["assessment_id"] / "evaluation_record.json"
            ).read_text()
        )
        assert transcript["terminal_observed"] is True
        assert transcript["turns"] == trial["turns"]
        assert [event["turn_index"] for event in transcript["events"]] == [1, 1, 2, 2]
        assert {frame["raw"] for frame in transcript["evidence"]} == {"original", "end"}
        assert record["input"] == "Turn 1 user input:\nfirst\n\nTurn 2 user input:\nsecond"
        assert [step["turn_index"] for step in record["transcript"]] == [1, 2]
        assert record["execution"]["attempted_turns"] == 2
        assert record["output"] == "answer 2"


@pytest.mark.asyncio
async def test_timeout_budget_restarts_for_each_turn(tmp_path):
    task = Task(
        id="fresh-deadlines",
        input={
            "turns": [
                {"prompt": "first", "timeout": 0.15},
                {"prompt": "second", "timeout": 0.15},
            ]
        },
    )
    summary = await run_conversation(tmp_path, task, ConversationAgent(delay=0.09))
    trial = summary["trials"][0]
    assert trial["execution_status"] == "completed"
    assert trial["duration"] > 0.15
    assert [turn["timeout"] for turn in trial["turns"]] == [0.15, 0.15]


@pytest.mark.asyncio
async def test_turns_use_their_own_explicit_timeouts(tmp_path):
    task = Task(
        id="override",
        input={"turns": [{"prompt": "first", "timeout": 1}, {"prompt": "second", "timeout": 1}]},
    )
    summary = await run_conversation(tmp_path, task, ConversationAgent(delay=0.01))
    assert summary["trials"][0]["execution_status"] == "completed"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "status"),
    [
        ("timeout", "error"),
        ("error", "error"),
        ("cancelled", "cancelled"),
        ("stream_end", "error"),
        ("send_failure", "error"),
        ("blocked", "blocked"),
        ("checkpoint", "completed"),
    ],
)
async def test_second_turn_interruption_preserves_prefix_and_prevents_third(tmp_path, mode, status):
    task = Task(
        id="interruption",
        input={
            "turns": [
                {"prompt": "first"},
                {"prompt": "second", "timeout": 0.02},
                {"prompt": "third"},
            ]
        },
        stop_conditions=[
            {
                "id": "confirm-observed",
                "name": "Confirmation observed",
                "kind": "event",
                "config": {
                    "where": {
                        "kind": {"equals": "interaction"},
                        "interaction_type": {"equals": "confirm"},
                    },
                },
            }
        ]
        if mode == "checkpoint"
        else [],
    )
    adapter = ConversationAgent(mode)
    summary = await run_conversation(tmp_path, task, adapter)
    trial = summary["trials"][0]
    assert trial["execution_status"] == status
    assert [prompt for _, prompt in adapter.sent] == ["first", "second"]
    assert adapter.stopped == [trial["session_id"]]
    assert len(trial["turns"]) == 2
    assert trial["turns"][-1]["execution_status"] == status
    assert trial["turns"][-1]["timeout"] == 0.02
    directory = Path(summary["directory"]) / trial["trial_id"]
    transcript = json.loads((directory / "transcript.json").read_text())
    record = json.loads(
        (directory / "assessments" / trial["assessment_id"] / "evaluation_record.json").read_text()
    )
    assert transcript["terminal_observed"] is False
    assert record["execution"]["planned_turns"] == 3
    assert record["execution"]["attempted_turns"] == 2
    if mode == "send_failure":
        assert record["output"] == ""
    else:
        assert (trial["session_id"], 2) in adapter.closed_streams
    if mode == "timeout":
        assert trial["error"] == "Turn 2 timed out"
        assert trial["token_usage"]["total_tokens"] is None


@pytest.mark.asyncio
async def test_interaction_reply_stays_in_current_turn_before_next_input(tmp_path):
    task = Task(
        id="reply",
        input={"turns": [{"prompt": "first"}, {"prompt": "second"}, {"prompt": "third"}]},
        interactions=[{"event_type": "confirm", "response": {"answer": "yes"}}],
    )
    adapter = ConversationAgent("respond")
    summary = await run_conversation(tmp_path, task, adapter)
    assert summary["trials"][0]["execution_status"] == "completed"
    assert len(summary["trials"][0]["turns"]) == 3
    assert adapter.responses == [{"answer": "yes"}]
    assert not adapter.stopped


@pytest.mark.asyncio
async def test_external_cancellation_during_second_turn_closes_stream_and_saves_partial(tmp_path):
    class WaitingAgent(ConversationAgent):
        """Signal the active second input so the caller can cancel the batch."""

        async def _submit(self, session: str, prompt: str) -> str:
            """Accept the input before exposing readiness to the cancelling caller."""
            identifier = await super()._submit(session, prompt)
            if prompt == "second":
                ready.set()
            return identifier

    ready = asyncio.Event()
    adapter = WaitingAgent("timeout")
    task = Task(
        id="cancel-second",
        input={"turns": [{"prompt": "first"}, {"prompt": "second"}, {"prompt": "third"}]},
    )
    batch = asyncio.create_task(run_conversation(tmp_path, task, adapter))
    await asyncio.wait_for(ready.wait(), timeout=1)
    batch.cancel()
    summary = await asyncio.wait_for(batch, timeout=1)
    trial = summary["trials"][0]
    assert trial["execution_status"] == "cancelled"
    assert [turn["execution_status"] for turn in trial["turns"]] == ["completed", "cancelled"]
    assert [prompt for _, prompt in adapter.sent] == ["first", "second"]
    assert adapter.closed_streams == [("session-0", 1), ("session-0", 2)]
    assert adapter.stopped == ["session-0"] and adapter.closed
    directory = Path(summary["directory"]) / trial["trial_id"]
    assert json.loads((directory / "transcript.json").read_text())["turns"] == trial["turns"]


@pytest.mark.asyncio
async def test_first_turn_deadline_includes_session_allocation(tmp_path):
    class SlowAllocation(ConversationAgent):
        """Wait before acquiring any remote session identity."""

        async def _allocate(self) -> str:
            """Block until the first turn's timeout cancels allocation."""
            await asyncio.Event().wait()
            return "unreachable"

    adapter = SlowAllocation()
    task = Task(id="allocation", input={"turns": [{"prompt": "first", "timeout": 0.01}]})
    summary = await run_conversation(tmp_path, task, adapter)
    trial = summary["trials"][0]
    assert trial["execution_status"] == "error"
    assert trial["error"] == "Turn 1 timed out"
    assert trial["turns"][0]["terminal_observed"] is False
    assert not adapter.sent and not adapter.stopped and adapter.closed
