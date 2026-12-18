"""Direct x-agent protocol: allocate a session before sending its first input."""

from uuid import uuid4

from xeval.adapters.base import AdapterError, SessionContext, SubmissionError, SubmissionReceipt
from xeval.adapters.http import AgentHttpAdapter


class XAgentAdapter(AgentHttpAdapter):
    """Direct backend adapter, also used through TestLab's transparent proxy."""

    async def open_session(self) -> SessionContext:
        """Allocate a fresh backend session or raise AdapterError on invalid identity."""
        result = await self._post(
            self.config.session_url or self.config.base_url + "/v1/agent/chat/sessionId", {}
        )
        data = result.get("data")
        session = data.get("sessionId") if isinstance(data, dict) else None
        if not isinstance(session, str) or not session.strip():
            raise AdapterError("x-agent response lacks sessionId")
        return SessionContext(session_id=session)

    async def submit(self, context: SessionContext, prompt: str) -> SubmissionReceipt:
        """Submit input once to a preallocated session and retain its identity."""
        session = context.session_id
        if session is None:
            raise SubmissionError("Direct Agent requires an allocated session", "rejected")
        await self._submit_post(
            self._send_url,
            {
                "type": "userInput",
                "sessionId": session,
                "origin": self.config.origin,
                "data": {
                    **self.config.send_data,
                    "contents": [{"type": "text", "value": prompt}],
                    "feUserInputMessageId": uuid4().hex,
                },
            },
            message=True,
        )
        return SubmissionReceipt(session_id=session)

    @property
    def _send_url(self) -> str:
        """The direct message endpoint, optionally overridden for a proxy."""
        return self.config.send_messages_url or self.config.base_url + "/v1/agent/chat/sendMessages"

    @property
    def _stream_url(self) -> str:
        """The direct event endpoint template, optionally overridden for a proxy."""
        return (
            self.config.stream_events_url
            or self.config.base_url + "/v1/agent/chat/sessions/{sessionId}/streamEvents"
        )
