"""Workstation protocol: send the first input to create its session."""

from uuid import uuid4

import httpx

from xeval.adapters.base import SessionContext, SubmissionError, SubmissionReceipt
from xeval.adapters.http import AgentHttpAdapter
from xeval.config.agent import ConnectionConfig


class WorkstationAdapter(AgentHttpAdapter):
    """A workstation connection with independently tracked session conversations."""

    def __init__(
        self,
        config: ConnectionConfig,
        client: httpx.AsyncClient | None = None,
        reconnects: int = 3,
        reconnect_delay: float = 0.2,
    ) -> None:
        """Configure shared transport and per-session conversation state.

        Injected clients remain caller-owned. Reconnection applies only to event
        subscriptions, never to accepted user input or session creation.
        """
        super().__init__(config, client, reconnects, reconnect_delay)
        self._conversations: dict[str, str] = {}

    async def open_session(self) -> SessionContext:
        """Declare allocation deferred until the first input is submitted."""
        return SessionContext()

    async def submit(self, context: SessionContext, prompt: str) -> SubmissionReceipt:
        """Send once and return the session ID supplied by the workstation.

        Initial input carries empty session IDs. Subsequent input uses the
        supplied session and its retained conversation ID. An accepted response
        without a nonempty session ID raises SubmissionError with unknown acceptance.
        """
        session = context.session_id or ""
        data = {
            **self.config.send_data,
            "contents": [{"type": "text", "value": prompt}],
            "feUserInputMessageId": uuid4().hex,
            "sessionId": session,
        }
        if session in self._conversations:
            data["conversationId"] = self._conversations[session]
        result = await self._submit_post(
            self._send_url,
            {"type": "userInput", "sessionId": session, "origin": self.config.origin, "data": data},
            message=True,
        )
        response_data = result.get("data")
        identifier = response_data.get("sessionId") if isinstance(response_data, dict) else None
        if not isinstance(identifier, str) or not identifier.strip():
            raise SubmissionError("workstation send response lacks sessionId", "unknown")
        conversation = response_data.get("conversationId")
        if isinstance(conversation, str) and conversation:
            self._conversations[identifier] = conversation
        return SubmissionReceipt(session_id=identifier)

    @property
    def _send_url(self) -> str:
        """The workstation message endpoint."""
        return (
            self.config.send_messages_url
            or self.config.base_url + "/service_api/api/v1/workstationMng/sendMessages"
        )

    @property
    def _stream_url(self) -> str:
        """The workstation event endpoint template."""
        return (
            self.config.stream_events_url
            or self.config.base_url
            + "/stream_events_api/api/v1/workstationMng/sessions/{sessionId}/streamEvents"
        )
