"""Own one isolated Trial, its interaction decisions, and persistent evidence."""

import asyncio
import logging
from contextlib import aclosing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Literal
from uuid import uuid4

from xeval.adapters.base import AdapterError, AgentAdapter, SessionContext, SubmissionError
from xeval.config.agent import ConnectionConfig
from xeval.domain.events import Event, Evidence
from xeval.domain.identity import content_fingerprint
from xeval.domain.matching import matches_fields
from xeval.domain.results import ExecutionRecord, TurnResult
from xeval.domain.tasks import (
    EventStopCondition,
    LLMGrader,
    StopTrigger,
    Task,
    TimeoutStopCondition,
)
from xeval.evaluation.usage import usage_from_events
from xeval.runtime_logging import log_context
from xeval.storage.artifacts import ArtifactStore
from xeval.storage.evidence import ArtifactWriteError, EvidenceWriter

logger = logging.getLogger(__name__)


@dataclass
class _TrialExecution:
    """Mutable lifecycle state owned by exactly one Trial and its fresh session."""

    task: Task
    iteration: int
    adapter: AgentAdapter
    writer: EvidenceWriter
    context: SessionContext | None = None
    submission_acceptance: Literal["accepted", "rejected", "unknown"] | None = None
    finished_at: datetime | None = None
    execution_duration: float = 0
    started: float = field(default_factory=monotonic)
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    session: str | None = None
    status: Literal["completed", "error", "blocked", "cancelled"] = "error"
    error: str | None = None
    stop_result: str | None = None
    termination_reason: str | None = None
    stop_trigger: StopTrigger | None = None
    deadline: float = 0
    timeout_condition: TimeoutStopCondition | None = None
    complete: bool = False
    evidence: list[Evidence] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    answered: set[tuple[str | None, str]] = field(default_factory=set)
    turn_index: int = 0
    turn_complete: bool = False
    turns: list[TurnResult] = field(default_factory=list)

    async def execute(self) -> None:
        """Run inputs under total and per-turn deadlines, then stop remote work."""
        self.started = monotonic()
        total_timeout = min(
            (item for item in self.task.stop_conditions if isinstance(item, TimeoutStopCondition)),
            key=lambda item: item.config.seconds,
            default=None,
        )
        for self.turn_index, turn in enumerate(self.task.input.turns, start=1):
            started_at = datetime.now(UTC)
            started = monotonic()
            timeout = turn.timeout
            self.deadline = started + timeout
            self.timeout_condition = None
            if total_timeout and self.started + total_timeout.config.seconds <= self.deadline:
                self.deadline = self.started + total_timeout.config.seconds
                self.timeout_condition = total_timeout
            self.status, self.error = "error", None
            self.termination_reason = None
            self.turn_complete = False
            self.complete = False
            self.answered.clear()
            logger.info(
                "Turn started timeout=%.3fs", timeout, extra={"turn_index": self.turn_index}
            )
            try:
                async with asyncio.timeout(max(0, self.deadline - monotonic())):
                    self._check_deadline()
                    await self._capture(turn.prompt)
            except asyncio.CancelledError:
                logger.warning("Turn cancelled", extra={"turn_index": self.turn_index})
                self.status, self.error = "cancelled", "Execution cancelled"
            except TimeoutError:
                logger.warning(
                    "Turn timed out", exc_info=True, extra={"turn_index": self.turn_index}
                )
                if monotonic() >= self.deadline:
                    self._expire_deadline()
                else:
                    self.status, self.error = "error", "Execution failed (TimeoutError)"
            except AdapterError as exc:
                if isinstance(exc, SubmissionError):
                    self.submission_acceptance = exc.acceptance
                logger.exception("Agent execution failed", extra={"turn_index": self.turn_index})
                self.status, self.error = "error", f"Execution failed: {exc}"
            except ArtifactWriteError:
                self.status, self.error = "error", "Execution artifact persistence failed"
                try:
                    await self._stop_if_needed()
                except ArtifactWriteError:
                    logger.exception("Cleanup audit persistence also failed")
                raise
            except Exception as exc:
                logger.exception("Turn execution failed", extra={"turn_index": self.turn_index})
                self.status, self.error = "error", f"Execution failed ({type(exc).__name__})"
            logger.info(
                "Turn finished status=%s reason=%s events=%d duration=%.3fs",
                self.status,
                self.termination_reason,
                len(self.events),
                monotonic() - started,
                extra={"turn_index": self.turn_index},
            )
            self.turns.append(
                TurnResult(
                    turn_index=self.turn_index,
                    prompt=turn.prompt,
                    timeout=timeout,
                    execution_status=self.status,
                    terminal_observed=self.turn_complete,
                    error=self.error,
                    started_at=started_at.isoformat(),
                    finished_at=datetime.now(UTC).isoformat(),
                    duration=monotonic() - started,
                )
            )
            self.complete = self.turn_complete and self.turn_index == len(self.task.input.turns)
            if self.status != "completed" or self.termination_reason != "agent_end":
                break
        await self._stop_if_needed()
        if self.turns:
            self.turns[-1].execution_status = self.status
            self.turns[-1].error = self.error
        self.finished_at = datetime.now(UTC)
        self.execution_duration = monotonic() - self.started

    def _check_deadline(self) -> None:
        """Enforce deadlines even when an adapter yields without suspending."""
        if monotonic() >= self.deadline:
            raise TimeoutError

    def _expire_deadline(self) -> None:
        """Record the winning total condition or independent input timeout."""
        self.status = "error"
        self.turn_complete = False
        if self.timeout_condition is None:
            self.error = f"Turn {self.turn_index} timed out"
            self.termination_reason = "turn_timeout"
            return
        condition = self.timeout_condition
        self.error = f"Task timed out ({condition.id})"
        self.termination_reason = "task_timeout"
        self.stop_trigger = StopTrigger(
            condition_id=condition.id,
            condition_name=condition.name,
            condition_kind=condition.kind,
            turn_index=self.turn_index,
            elapsed_seconds=monotonic() - self.started,
        )
        self.writer.append_stop(
            {**self.stop_trigger.model_dump(mode="json"), "status": "requested"}
        )

    def _match_stop(self, event: Event) -> bool:
        """Select the first configured event condition after persisting its facts."""
        if event.message_format == "delta":
            return False
        canonical = event.model_dump(mode="json", exclude={"data"})
        for condition in self.task.stop_conditions:
            if not isinstance(condition, EventStopCondition):
                continue
            if not matches_fields(canonical, condition.config.where):
                continue
            self.stop_trigger = StopTrigger(
                condition_id=condition.id,
                condition_name=condition.name,
                condition_kind=condition.kind,
                evidence_id=event.evidence_id,
                event_id=event.event_id,
                turn_index=self.turn_index,
                event_kind=event.kind,
                elapsed_seconds=monotonic() - self.started,
            )
            self.writer.append_stop(
                {**self.stop_trigger.model_dump(mode="json"), "status": "requested"}
            )
            self.status = "completed"
            self.termination_reason = "condition_stop"
            logger.info(
                "Stop condition matched condition=%s",
                condition.id,
                extra={"turn_index": self.turn_index},
            )
            return True
        return False

    async def _capture(self, prompt: str) -> None:
        """Send one input in the Trial's session and capture until this turn ends."""
        if self.turn_index == 1:
            logger.debug("Creating Agent session")
            self.context = await self.adapter.open_session()
            self.session = self.context.session_id
            logger.debug("Agent session created")
        self._check_deadline()
        previous_session = self.session
        logger.debug("Sending turn input", extra={"turn_index": self.turn_index})
        if self.context is None:
            raise AdapterError("Agent session context is unavailable")
        self.submission_acceptance = "unknown"
        receipt = await self.adapter.submit(self.context, prompt)
        self.session = receipt.session_id
        self.context = SessionContext(session_id=self.session)
        self.submission_acceptance = receipt.acceptance
        self._check_deadline()
        if not self.session:
            raise AdapterError("Agent did not return a session ID")
        if previous_session and self.session != previous_session:
            raise AdapterError("Agent changed session ID during a conversation")
        async with aclosing(self.adapter.stream(self.session)) as stream:
            async for record in stream:
                record.turn_index = self.turn_index
                self.writer.append_evidence(record)
                self.evidence.append(record)
                if record.parse_error:
                    logger.warning(
                        "Malformed evidence captured", extra={"turn_index": self.turn_index}
                    )
                self._check_deadline()
                if await self._process_record(record):
                    return
        self._check_deadline()
        self.error = "Event stream ended without a terminal event"

    async def _process_record(self, record: Evidence) -> bool:
        """Persist normalized events, returning whether this Trial must stop reading."""
        for event in self.adapter.normalize(record, self.session):
            event.turn_index = self.turn_index
            self.writer.append_event(event)
            self.events.append(event)
            logger.debug(
                "Event captured kind=%s tool=%s",
                event.kind,
                event.tool_name,
                extra={"turn_index": self.turn_index},
            )
            self._check_deadline()
            if event.kind == "end":
                self.turn_complete = True
                self.termination_reason = "agent_end"
                if event.terminal_status == "cancelled":
                    self.status = "cancelled"
                elif event.terminal_status == "error":
                    self.status, self.error = "error", "Agent reported terminal error"
                elif event.terminal_status == "completed":
                    self.status = "completed"
                else:
                    raise AdapterError("Terminal event lacks a canonical execution status")
                return True
            if record.parse_error is None and self._match_stop(event):
                return True
            if event.kind == "interaction" and not await self._respond(event):
                return True
        return False

    async def _respond(self, event: Event) -> bool:
        """Reply to a configured interaction or block the current Trial."""
        canonical = event.model_dump(mode="json", exclude={"data"})
        key = (event.interaction_type, event.interaction_id or event.event_id or event.evidence_id)
        if key in self.answered:
            logger.debug("Duplicate interaction ignored", extra={"turn_index": self.turn_index})
            return True
        match = next(
            (
                (index, rule)
                for index, rule in enumerate(self.task.interactions)
                if rule.event_type == event.interaction_type
                and matches_fields(canonical, rule.where)
            ),
            None,
        )
        if match is None:
            logger.warning(
                "Interaction blocked: no matching rule", extra={"turn_index": self.turn_index}
            )
            self.status, self.error = (
                "blocked",
                "No configured interaction rule matched the request",
            )
            return False
        index, rule = match
        logger.info(
            "Interaction response requested type=%s rule=%d",
            rule.event_type,
            index,
            extra={"turn_index": self.turn_index},
        )
        action = {
            "evidence_id": event.evidence_id,
            "event_type": event.interaction_type,
            "rule_index": index,
            "response": rule.response,
        }
        self.writer.append_interaction({**action, "status": "requested"})
        try:
            await self.adapter.respond(self.session, event, rule.response)
        except BaseException:
            logger.exception("Interaction response failed", extra={"turn_index": self.turn_index})
            self.writer.append_interaction({**action, "status": "failed"})
            raise
        self.writer.append_interaction({**action, "status": "submitted"})
        logger.info("Interaction response submitted", extra={"turn_index": self.turn_index})
        self.answered.add(key)
        return True

    async def _stop_if_needed(self) -> None:
        """Stop remote work, preserving checkpoint failures and cancellation.

        An observed event checkpoint completes independently of remote cleanup.
        Cleanup failures remain in stop_result and the stop audit. Explicit
        caller cancellation still propagates into the execution status.
        No terminal Agent event is synthesized; the transcript remains a prefix.
        """
        checkpoint = self.termination_reason == "condition_stop"
        if not self.session:
            if self.stop_trigger:
                self.writer.append_stop(
                    {**self.stop_trigger.model_dump(mode="json"), "status": "not_requested"}
                )
            return
        if self.status == "completed" and not checkpoint:
            return
        logger.info(
            "Remote stop requested status=%s reason=%s", self.status, self.termination_reason
        )
        try:
            await asyncio.wait_for(self.adapter.stop(self.session), timeout=3)
            self.stop_result = "requested"
        except asyncio.CancelledError:
            self.status, self.stop_result = "cancelled", "cancelled"
            self.error = (
                f"{self.error}; Execution cancelled" if self.error else "Execution cancelled"
            )
        except Exception:
            logger.exception("Remote stop failed")
            self.stop_result = "failed"
            if checkpoint:
                logger.warning("Observed checkpoint preserved despite remote stop failure")
        logger.info("Remote stop finished result=%s", self.stop_result)
        if self.stop_trigger:
            self.writer.append_stop(
                {
                    **self.stop_trigger.model_dump(mode="json"),
                    "status": "submitted" if self.stop_result == "requested" else self.stop_result,
                    "stop_result": self.stop_result,
                }
            )

    def record(self) -> ExecutionRecord:
        """Return captured execution facts without running or inspecting graders."""
        return ExecutionRecord(
            trial_id=self.writer.directory.name,
            task_id=self.task.id,
            task_name=self.task.name,
            iteration=self.iteration,
            session_id=self.session,
            execution_status=self.status,
            error=self.error,
            stop_result=self.stop_result,
            termination_reason=self.termination_reason,
            stop_trigger=self.stop_trigger,
            started_at=self.started_at.isoformat(),
            finished_at=self.finished_at.isoformat() if self.finished_at else None,
            duration=self.execution_duration,
            token_usage=usage_from_events(self.events, attempted_turns=len(self.turns)),
            turns=self.turns,
            terminal_observed=self.complete,
            capture_complete=self.complete
            or (self.termination_reason == "condition_stop" and self.status == "completed"),
            planned_turns=len(self.task.input.turns),
            task_fingerprint=content_fingerprint(
                self.task.model_dump(mode="json", exclude={"tags"})
            ),
            submission_acceptance=self.submission_acceptance,
        )


async def capture_trial(
    task: Task,
    iteration: int,
    adapter: AgentAdapter,
    config: ConnectionConfig,
    directory: Path,
) -> ExecutionRecord:
    """Capture and persist execution facts before any scoring is allowed.

    The caller owns the adapter. Evidence handles close under cancellation and
    failures. No grading model, renderer or scoring policy is required.
    """
    writer = EvidenceWriter(directory / uuid4().hex)
    with log_context(task_id=task.id, trial_id=writer.directory.name):
        logger.info("Trial started iteration=%d", iteration)
        try:
            writer.snapshot(
                {
                    "task": task.model_dump(mode="json", exclude_unset=True),
                    "connection": config.snapshot(),
                    "iteration": iteration,
                    "templates": {
                        grader.id: grader.resolved_template.snapshot()
                        for grader in task.graders
                        if isinstance(grader, LLMGrader) and grader.resolved_template is not None
                    },
                }
            )
            execution = _TrialExecution(task, iteration, adapter, writer)
            await execution.execute()
            result = execution.record()
            writer.transcript(
                execution.evidence,
                execution.events,
                execution.complete,
                task.input.model_dump(mode="json"),
                execution.session,
                execution.termination_reason,
                execution.turns,
                execution.stop_trigger,
            )
            ArtifactStore(writer.directory).save_execution(result)
            logger.info(
                "Execution finished execution=%s duration=%.3fs",
                result.execution_status,
                result.duration,
            )
            return result
        except BaseException:
            logger.exception("Trial failed before result persistence")
            raise
        finally:
            writer.close()
