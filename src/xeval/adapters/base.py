"""Define the protocol-independent Agent execution interface."""

from collections.abc import AsyncIterator
from typing import Literal, Protocol

from pydantic import Field

from xeval.domain.base import StrictModel
from xeval.domain.events import Event, Evidence


class SessionContext(StrictModel):
    """A session allocation; None explicitly means creation occurs on submission."""

    session_id: str | None = Field(default=None, min_length=1)


class SubmissionReceipt(StrictModel):
    """An accepted input with an explicit, nonempty session identity."""

    session_id: str = Field(min_length=1)
    acceptance: Literal["accepted"] = "accepted"


class AdapterError(RuntimeError):
    """An Agent protocol or transport contract could not be satisfied."""


class SubmissionError(AdapterError):
    """A rejected or uncertain submission that must never be automatically resent."""

    def __init__(self, message: str, acceptance: Literal["rejected", "unknown"]) -> None:
        """Preserve acceptance uncertainty without exposing request credentials."""
        super().__init__(message)
        self.acceptance = acceptance


class AgentAdapter(Protocol):
    """Own protocol details and independent per-session state for a batch.

    The caller owns and closes the adapter. Concurrent Trials have independent
    contexts. A known allocated session remains available for cleanup even when
    submission fails; an unknown remote identity cannot be safely stopped.
    """

    async def open_session(self) -> SessionContext:
        """Allocate context, explicitly declaring deferred remote allocation."""
        ...

    async def submit(self, context: SessionContext, prompt: str) -> SubmissionReceipt:
        """Submit once; return acceptance or raise without retrying user input."""
        ...

    def stream(self, session: str) -> AsyncIterator[Evidence]:
        """Capture one turn, preserving raw replay and per-session cursors."""
        ...

    def normalize(self, evidence: Evidence, session: str) -> list[Event]:
        """Return deduplicated facts with canonical terminal and interaction data."""
        ...

    async def stop(self, session: str) -> None:
        """Request cancellation without deleting captured evidence."""
        ...

    async def respond(self, session: str, request: Event, response: dict) -> None:
        """Resolve a canonical interaction, owning all wire correlation details."""
        ...

    async def aclose(self) -> None:
        """Release resources owned by this adapter."""
        ...
