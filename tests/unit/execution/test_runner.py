import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from pydantic import SecretStr

from tests.agent_helpers import SessionFixture
from xeval.application.service import run_evaluation
from xeval.config.agent import ConnectionConfig
from xeval.domain.events import Event, Evidence
from xeval.domain.tasks import BatchOptions, Task


class Fake(SessionFixture):
    """An in-memory agent tracking session isolation, stopping, and closure."""

    def __init__(self, config: ConnectionConfig) -> None:
        """Initialize session and cleanup tracking without opening resources."""
        self.sessions = []
        self.stopped = []
        self.closed = False

    async def _allocate(self) -> str:
        """Allocate a distinct in-memory session for each trial."""
        session = str(len(self.sessions))
        self.sessions.append(session)
        return session

    async def _submit(self, session: str, prompt: str) -> str | None:
        """Accept prompts except the sentinel that simulates a send failure."""
        if prompt == "fail":
            raise RuntimeError("secret")

    async def stream(self, session: str) -> AsyncIterator[Evidence]:
        """Yield fixed original frames and a terminal record for this session."""
        yield Evidence(id="one", raw="data: hello\n\n", data={"type": "chat"})
        yield Evidence(id="end", raw="data: end\n\n", data={"type": "end"}, event_id="e")

    def normalize(self, evidence: Evidence, session: str) -> list[Event]:
        """Convert fixed public text and terminal frames to canonical facts."""
        if evidence.event_id:
            return [
                Event(
                    terminal_status="completed",
                    kind="end",
                    evidence_id=evidence.id,
                    data=evidence.data,
                )
            ]
        return [Event(kind="message", evidence_id=evidence.id, output="hello")]

    async def stop(self, session: str) -> None:
        """Record cancellation requests without deleting captured evidence."""
        self.stopped.append(session)

    async def aclose(self) -> None:
        """Record the release of this shared fake adapter."""
        self.closed = True


@pytest.mark.asyncio
async def test_repetitions_fresh_sessions_evidence_and_continuation(tmp_path):
    config = ConnectionConfig(base_url="http://example.test", token=SecretStr("secret"))
    adapter = Fake(config)
    tasks = [
        Task(id="fail", input={"turns": [{"prompt": "fail"}]}),
        Task(
            id="good",
            input={"turns": [{"prompt": "ok"}]},
            graders=[
                {
                    "id": "default",
                    "type": "code",
                    "assertions": [{"kind": "text", "config": {"contains": "hello"}}],
                }
            ],
        ),
    ]
    progress = []
    summary = await run_evaluation(
        tasks,
        BatchOptions(repeat=2),
        config,
        tmp_path,
        lambda _: adapter,
        on_progress=lambda task, iteration, result: progress.append(
            (task.id, iteration, result is not None)
        ),
    )
    assert len(progress) == 8
    assert [item[2] for item in progress] == [False, True] * 4
    assert "report_html" not in summary
    assert not (Path(summary["directory"]) / "report.html").exists()
    import re
    from datetime import datetime

    assert re.fullmatch(r"\d{8}T\d{6}\.\d{6}Z-[0-9a-f]{8}", summary["batch_id"])
    assert datetime.fromisoformat(summary["started_at"]) <= datetime.fromisoformat(
        summary["finished_at"]
    )
    assert summary["duration"] >= 0
    assert all(trial["started_at"] and trial["finished_at"] for trial in summary["trials"])
    assert summary["planned"] == summary["started"] == 4
    assert summary["passed"] == 2
    assert summary["pass_rate"] == 0.5
    assert summary["task_reliability"]["good"]["estimates"][1]["all_started"] == {
        "pass_at_k": 1.0,
        "pass_pow_k": 1.0,
    }
    assert summary["task_reliability"]["fail"]["graded"] == 0
    assert len(set(adapter.sessions)) == 4
    assert adapter.closed
    assert len(adapter.stopped) == 2
    directory = tmp_path / summary["directory"]
    for result in summary["trials"]:
        trial_dir = directory / result["trial_id"]
        assert "secret" not in (trial_dir / "config.json").read_text()
        assert json.loads((trial_dir / "result.json").read_text()) == result
        assert (trial_dir / "evidence.jsonl").exists()


@pytest.mark.asyncio
async def test_timeout_stops_and_preserves_partial_evidence(tmp_path):
    class Slow(Fake):
        """An agent emitting partial evidence before its timeout."""

        async def stream(self, session: str) -> AsyncIterator[Evidence]:
            """Yield partial evidence, then block beyond the configured timeout."""
            yield Evidence(id="partial", raw="partial")
            await asyncio.sleep(5)

    config = ConnectionConfig(base_url="http://example.test", token=SecretStr("secret"))
    adapter = Slow(config)
    summary = await run_evaluation(
        [Task(id="slow", input={"turns": [{"prompt": "ok", "timeout": 0.01}]})],
        BatchOptions(),
        config,
        tmp_path,
        lambda _: adapter,
    )
    result = summary["trials"][0]
    assert result["execution_status"] == "error"
    assert result["stop_result"] == "requested"
    assert (
        "partial"
        in (tmp_path / summary["directory"] / result["trial_id"] / "evidence.jsonl").read_text()
    )


@pytest.mark.asyncio
async def test_unconfigured_interaction_blocks_and_stops(tmp_path):
    class Interactive(Fake):
        """An agent requesting a response without completing its turn."""

        async def stream(self, session: str) -> AsyncIterator[Evidence]:
            """Yield an unanswered confirmation request without a terminal frame."""
            yield Evidence(id="ask", raw="request", data={"type": "confirm", "questionId": "q"})

        def normalize(self, evidence: Evidence, session: str) -> list[Event]:
            """Expose the confirmation frame as an interactive request."""
            return [
                Event(
                    kind="interaction",
                    interaction_type="confirm",
                    interaction_id="q",
                    evidence_id=evidence.id,
                    data=evidence.data,
                )
            ]

    config = ConnectionConfig(base_url="http://example.test", token=SecretStr("secret"))
    adapter = Interactive(config)
    summary = await run_evaluation(
        [Task(id="ask", input={"turns": [{"prompt": "ok"}]})],
        BatchOptions(),
        config,
        tmp_path,
        lambda _: adapter,
    )
    assert summary["trials"][0]["execution_status"] == "blocked"
    assert adapter.stopped == ["0"]


@pytest.mark.asyncio
async def test_cancellation_preserves_trial_and_does_not_start_remaining(tmp_path):
    class Cancelled(Fake):
        """An agent cancelling during message submission."""

        async def _submit(self, session: str, prompt: str) -> str | None:
            """Cancel submission to verify partial trial persistence and cleanup."""
            raise asyncio.CancelledError()

    config = ConnectionConfig(base_url="http://example.test", token=SecretStr("secret"))
    adapter = Cancelled(config)
    summary = await run_evaluation(
        [Task(id="cancel", input={"turns": [{"prompt": "ok"}]})],
        BatchOptions(repeat=3),
        config,
        tmp_path,
        lambda _: adapter,
    )
    assert summary["planned"] == 3
    assert summary["started"] == 1
    assert summary["trials"][0]["execution_status"] == "cancelled"
    assert adapter.stopped == ["0"]


@pytest.mark.asyncio
async def test_concurrency_is_bounded_and_results_remain_in_input_order(tmp_path):
    class Concurrent(Fake):
        """Hold two active sessions until the test releases the worker pool."""

        def __init__(self, config: ConnectionConfig) -> None:
            """Initialize the fixture adapter and its concurrency tracking."""
            super().__init__(config)
            self.active = 0
            self.maximum = 0
            self.ready = asyncio.Event()
            self.release = asyncio.Event()

        async def _submit(self, session: str, prompt: str) -> str | None:
            """Count active Trials and signal when both worker slots are occupied."""
            self.active += 1
            self.maximum = max(self.maximum, self.active)
            if self.active == 2:
                self.ready.set()

        async def stream(self, session: str) -> AsyncIterator[Evidence]:
            """Wait for release and always decrement the active session count."""
            try:
                await self.release.wait()
                async for record in super().stream(session):
                    yield record
            finally:
                self.active -= 1

    config = ConnectionConfig(base_url="http://example.test", token=SecretStr("secret"))
    adapter = Concurrent(config)
    tasks = [Task(id=name, input={"turns": [{"prompt": name}]}) for name in ["a", "b"]]
    batch = asyncio.create_task(
        run_evaluation(
            tasks, BatchOptions(repeat=3, concurrency=2), config, tmp_path, lambda _: adapter
        )
    )
    await asyncio.wait_for(adapter.ready.wait(), timeout=1)
    assert len(adapter.sessions) == 2
    adapter.release.set()
    summary = await asyncio.wait_for(batch, timeout=1)
    assert adapter.maximum == 2
    assert summary["started"] == 6
    assert len(set(adapter.sessions)) == 6
    expected_order = []
    for name in ["a", "b"]:
        for iteration in [1, 2, 3]:
            expected_order.append((name, iteration))
    assert [(trial["task_id"], trial["iteration"]) for trial in summary["trials"]] == expected_order


@pytest.mark.asyncio
async def test_batch_cancellation_stops_all_active_sessions_and_keeps_report(tmp_path):
    class Waiting(Fake):
        """Keep started sessions waiting until the batch receives cancellation."""

        def __init__(self, config: ConnectionConfig) -> None:
            """Initialize the fixture adapter and its concurrency tracking."""
            super().__init__(config)
            self.ready = asyncio.Event()

        async def _submit(self, session: str, prompt: str) -> str | None:
            """Signal readiness only when both initial sessions have been started."""
            if len(self.sessions) == 2:
                self.ready.set()

        async def stream(self, session: str) -> AsyncIterator[Evidence]:
            """Persist a partial frame before waiting indefinitely."""
            yield Evidence(id="partial", raw="partial")
            await asyncio.Event().wait()

    config = ConnectionConfig(base_url="http://example.test", token=SecretStr("secret"))
    adapter = Waiting(config)
    batch = asyncio.create_task(
        run_evaluation(
            [Task(id="t", input={"turns": [{"prompt": "p"}]})],
            BatchOptions(repeat=6, concurrency=2),
            config,
            tmp_path,
            lambda _: adapter,
        )
    )
    await asyncio.wait_for(adapter.ready.wait(), timeout=1)
    batch.cancel()
    summary = await asyncio.wait_for(batch, timeout=1)
    assert summary["planned"] == 6
    assert summary["started"] == len(adapter.sessions) == 2
    assert summary["execution"] == {"cancelled": 2}
    assert set(adapter.stopped) == set(adapter.sessions)
    assert adapter.closed
    assert "report_html" not in summary
    assert not (Path(summary["directory"]) / "report.html").exists()
    for trial in summary["trials"]:
        path = Path(summary["directory"]) / trial["trial_id"] / "evidence.jsonl"
        assert "partial" in path.read_text()


@pytest.mark.asyncio
async def test_cancelled_trial_cancels_peer_and_does_not_dequeue_more(tmp_path):
    class Cancelling(Fake):
        """Cancel one session after its peer has started streaming."""

        def __init__(self, config: ConnectionConfig) -> None:
            """Initialize the fixture adapter and its concurrency tracking."""
            super().__init__(config)
            self.ready = asyncio.Event()

        async def stream(self, session: str) -> AsyncIterator[Evidence]:
            """Synchronize the first two sessions before simulating cancellation."""
            yield Evidence(id="partial", raw="partial")
            if session == "0":
                await self.ready.wait()
                raise asyncio.CancelledError()
            self.ready.set()
            await asyncio.Event().wait()

    config = ConnectionConfig(base_url="http://example.test", token=SecretStr("secret"))
    adapter = Cancelling(config)
    summary = await asyncio.wait_for(
        run_evaluation(
            [Task(id="t", input={"turns": [{"prompt": "p"}]})],
            BatchOptions(repeat=5, concurrency=2),
            config,
            tmp_path,
            lambda _: adapter,
        ),
        timeout=1,
    )
    assert summary["started"] == 2
    assert summary["execution"] == {"cancelled": 2}
    assert len(adapter.stopped) == 2


@pytest.mark.asyncio
async def test_task_package_grades_and_transcript_leave_task_resources_untouched(tmp_path):
    from xeval.config.loading import load_tasks

    package = tmp_path / "task"
    (package / "files").mkdir(parents=True)
    (package / "environment").mkdir()
    (package / "files" / "input.txt").write_text("original")
    (package / "environment" / "config.yaml").write_text("mode: test\n")
    (package / "task.yaml").write_text(
        "id: packaged\n"
        "input:\n"
        "  turns:\n"
        "  - prompt: hello\n"
        "graders:\n"
        "- id: greeting\n"
        "  assertions:\n"
        "  - kind: text\n"
        "    config:\n"
        "      contains: hello\n"
        "  - kind: event\n"
        "    config:\n"
        "      require:\n"
        "        kind:\n"
        "          equals: end\n"
        "  type: code\n"
        "- id: absent\n"
        "  assertions:\n"
        "  - kind: text\n"
        "    config:\n"
        "      contains: missing\n"
        "  type: code\n"
    )
    config = ConnectionConfig(base_url="http://example.test", token=SecretStr("secret"))
    summary = await run_evaluation(
        load_tasks(package), BatchOptions(repeat=2), config, package / "results", Fake
    )
    assert "runs" not in summary
    for trial in summary["trials"]:
        assert "run_id" not in trial
        assert trial["evaluation_status"] == "failed"
        assert trial["outcome"] == {"status": "unknown", "state": None}
        assert [grade["score"] for grade in trial["grades"]] == [1.0, 0.0]
        assert [(grade["grader_id"], grade["status"]) for grade in trial["grades"]] == [
            ("greeting", "passed"),
            ("absent", "failed"),
        ]
        directory = Path(summary["directory"]) / trial["trial_id"]
        saved = json.loads((directory / "result.json").read_text())
        assert [grade["score"] for grade in saved["grades"]] == [1.0, 0.0]
        transcript = json.loads((directory / "transcript.json").read_text())
        assert transcript["terminal_observed"] is True
        assert transcript["initial_input"] == {"turns": [{"prompt": "hello", "timeout": 600}]}
        assert transcript["session_id"] == trial["session_id"]
        assert [item["id"] for item in transcript["evidence"]] == ["one", "end"]
        assert [event["kind"] for event in transcript["events"]] == ["message", "end"]
        assert not (directory / "workspace").exists()
    assert (package / "files" / "input.txt").read_text() == "original"
    assert (package / "environment" / "config.yaml").read_text() == "mode: test\n"
