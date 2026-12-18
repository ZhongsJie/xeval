"""Append-only evidence capture and local trial artifact persistence."""

import json
from pathlib import Path
from typing import Any, TextIO

from xeval.domain.events import Event, Evidence
from xeval.domain.results import TurnResult
from xeval.domain.tasks import StopTrigger
from xeval.storage.artifacts import read_jsonl, write_json


class ArtifactWriteError(OSError):
    """A persistence failure that cannot be interpreted as Agent behavior."""


def _append(stream: TextIO, value: str) -> None:
    """Flush one record, distinguishing filesystem failure from protocol failure."""
    try:
        stream.write(value + "\n")
        stream.flush()
    except OSError as error:
        raise ArtifactWriteError("Artifact append failed") from error


class EvidenceWriter:
    """A trial directory whose evidence and normalized facts flush on each append."""

    def __init__(self, directory: Path) -> None:
        """Create a new trial directory, refusing to overwrite existing evidence."""
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=False)
        self._raw = (directory / "evidence.jsonl").open("x", encoding="utf-8", newline="")
        try:
            self._events = (directory / "events.jsonl").open("x", encoding="utf-8", newline="")
        except BaseException:
            self._raw.close()
            raise

    def append_evidence(self, evidence: Evidence) -> None:
        """Persist one untouched raw frame and its parsed representation."""
        _append(self._raw, evidence.model_dump_json())

    def append_event(self, event: Event) -> None:
        """Persist a normalized fact referencing an already written frame."""
        _append(self._events, event.model_dump_json())

    def _append_audit(self, name: str, record: dict[str, Any]) -> None:
        """Append a versioned decision, keeping failed file opens distinguishable."""
        try:
            with (self.directory / name).open("a", encoding="utf-8") as stream:
                _append(stream, json.dumps({"schema_version": 1, **record}, ensure_ascii=False))
        except OSError as error:
            raise ArtifactWriteError("Artifact audit append failed") from error

    def append_interaction(self, record: dict[str, Any]) -> None:
        """Append an automatic response decision without changing Agent evidence."""
        self._append_audit("interactions.jsonl", record)

    def append_stop(self, record: dict[str, Any]) -> None:
        """Append a stopping decision and cleanup result separately from evidence."""
        self._append_audit("stops.jsonl", record)

    def snapshot(self, value: dict[str, Any]) -> None:
        """Save a caller-sanitized configuration snapshot without altering evidence."""
        write_json(self.directory / "config.json", {"schema_version": 1, **value})

    def transcript(
        self,
        evidence: list[Evidence],
        events: list[Event],
        complete: bool,
        initial_input: dict[str, Any],
        session_id: str | None,
        termination_reason: str | None = None,
        turns: list[TurnResult] | None = None,
        stop_trigger: StopTrigger | None = None,
    ) -> None:
        """Save observed trial interactions without claiming hidden reasoning.

        complete marks receipt of every configured turn's terminal event, not
        access to all internal activity. The configured input, attempted turns and replies are
        included separately from received evidence; input alone does not prove
        that the target accepted it. termination_reason distinguishes configured
        checkpoints, task/turn timeouts and observed Agent terminal events.
        stop_trigger links a configured event or total timeout to its audit facts.
        """
        path = self.directory / "interactions.jsonl"
        interactions = read_jsonl(path) if path.exists() else []
        write_json(
            self.directory / "transcript.json",
            {
                "schema_version": 1,
                "scope": "adapter-observed interactions; internal activity may be unavailable",
                "terminal_observed": complete,
                "initial_input": initial_input,
                "session_id": session_id,
                "termination_reason": termination_reason,
                "stop_trigger": stop_trigger.model_dump(mode="json") if stop_trigger else None,
                "evidence": [item.model_dump(mode="json") for item in evidence],
                "events": [item.model_dump(mode="json") for item in events],
                "interactions": interactions,
                "turns": [turn.model_dump(mode="json") for turn in turns or []],
            },
        )

    def close(self) -> None:
        """Close append handles, including on interrupted execution."""
        try:
            self._raw.close()
        finally:
            self._events.close()
