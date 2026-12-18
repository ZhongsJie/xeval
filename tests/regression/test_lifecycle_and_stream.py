import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import IO, Any, NoReturn

import httpx
import pytest
from pydantic import SecretStr

import xeval.application.trial as lifecycle
from tests.agent_helpers import SessionFixture
from xeval.adapters.base import AdapterError
from xeval.adapters.xagent import XAgentAdapter
from xeval.application.service import run_evaluation
from xeval.config.agent import ConnectionConfig
from xeval.domain.events import Evidence
from xeval.domain.rules import EventAssertion
from xeval.domain.tasks import BatchOptions, Task
from xeval.evaluation.assertions import evaluate
from xeval.storage.evidence import EvidenceWriter


@pytest.mark.asyncio
async def test_read_error_preserves_partial_frame_before_reconnect():
    class Broken(httpx.AsyncByteStream):
        """A stream interrupted after receiving part of an event."""

        async def __aiter__(self) -> AsyncIterator[bytes]:
            """Yield partial content, then simulate a failed connection."""
            yield b'data: {"type":"handoff",'
            raise httpx.ReadError("connection lost")

    config = ConnectionConfig(base_url="http://agent", token=SecretStr("token"))
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=Broken()))
    ) as client:
        adapter = XAgentAdapter(config, client, reconnects=0)
        captured = []
        with pytest.raises(AdapterError):
            async for item in adapter.stream("s"):
                captured.append(item)
    assert captured[0].raw == 'data: {"type":"handoff",'
    assert captured[0].parse_error == "incomplete SSE frame"


def test_comments_are_not_json_candidates_but_json_null_is():
    config = ConnectionConfig(base_url="http://agent", token=SecretStr("token"))
    adapter = XAgentAdapter(config)
    assertion = EventAssertion(kind="event", config={"require": {"missing": {"exists": False}}})
    comment = adapter._parse(": heartbeat\n\n")
    null = adapter._parse("data: null\n\n")
    assert not comment.data_present
    assert null.data_present
    assert evaluate(assertion, [comment], [], True).status == "failed"
    assert evaluate(assertion, [null], [], True).status == "failed"
    asyncio.run(adapter.aclose())


@pytest.mark.asyncio
async def test_cancellation_during_stop_does_not_start_more_trials(tmp_path):
    class Failing(SessionFixture):
        """An adapter whose cleanup is cancelled after its input fails."""

        def __init__(self, config: ConnectionConfig) -> None:
            """Initialize an independent session counter."""
            self.sessions = 0

        async def _allocate(self) -> str:
            """Allocate a counted session."""
            self.sessions += 1
            return str(self.sessions)

        async def _submit(self, session: str, prompt: str) -> str | None:
            """Fail before event collection so cleanup trials."""
            raise RuntimeError("send failed")

        async def stop(self, session: str) -> None:
            """Simulate Ctrl-C arriving during cleanup."""
            raise asyncio.CancelledError()

        async def aclose(self) -> None:
            """Release the fixture without additional I/O."""

    config = ConnectionConfig(base_url="http://agent", token=SecretStr("token"))
    adapter = Failing(config)
    summary = await run_evaluation(
        [Task(id="t", input={"turns": [{"prompt": "p"}]})],
        BatchOptions(repeat=3),
        config,
        tmp_path,
        lambda _: adapter,
    )
    assert adapter.sessions == summary["started"] == 1
    assert summary["trials"][0]["execution_status"] == "cancelled"
    assert summary["trials"][0]["stop_result"] == "cancelled"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["snapshot", "evaluate"])
async def test_writer_closed_if_snapshot_or_evaluation_raises(tmp_path, monkeypatch, failure):
    writers = []
    original_init = EvidenceWriter.__init__

    def remember(self, directory: Path) -> None:
        """Capture opened handles so cleanup can be asserted after failure."""
        original_init(self, directory)
        writers.append(self)

    def fail(*args: Any) -> NoReturn:
        """Simulate a storage failure while writing the configuration snapshot."""
        raise OSError("disk failure")

    class Completed(SessionFixture):
        """An adapter that completes without producing frames."""

        async def _allocate(self) -> str:
            """Return its fixed session identifier."""
            return "s"

        async def _submit(self, session: str, prompt: str) -> str | None:
            """Accept the fixture input."""

        async def stream(self, session: str) -> AsyncIterator[Evidence]:
            """Finish the fixture stream without events."""
            if False:
                yield

        async def stop(self, session: str) -> None:
            """Accept cleanup after the incomplete fixture stream."""

    monkeypatch.setattr(EvidenceWriter, "__init__", remember)
    if failure == "snapshot":
        monkeypatch.setattr(EvidenceWriter, "snapshot", fail)
    else:
        monkeypatch.setattr("xeval.evaluation.runners.evaluate", fail)
    config = ConnectionConfig(base_url="http://agent", token=SecretStr("token"))
    task = Task(
        id="t",
        input={"turns": [{"prompt": "p"}]},
        graders=[
            {
                "id": "default",
                "type": "code",
                "assertions": [{"kind": "text", "config": {"contains": "x"}}],
            }
        ],
    )
    with pytest.raises(OSError):
        await lifecycle.execute_trial(task, 1, Completed(), config, tmp_path)
    assert writers[0]._raw.closed
    assert writers[0]._events.closed


def test_partial_writer_initialization_closes_first_handle(tmp_path, monkeypatch):
    original_open = type(tmp_path).open
    handles = []

    def open_second_fails(path: Path, *args: Any, **kwargs: Any) -> IO[Any]:
        """Fail the second file open while retaining the first handle."""
        if path.name == "events.jsonl":
            raise OSError("disk failure")
        handle = original_open(path, *args, **kwargs)
        handles.append(handle)
        return handle

    monkeypatch.setattr(type(tmp_path), "open", open_second_fails)
    with pytest.raises(OSError):
        EvidenceWriter(tmp_path / "trial")
    assert handles[0].closed
