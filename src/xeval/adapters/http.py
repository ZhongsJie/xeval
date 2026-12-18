"""Shared HTTP transport and public x-agent SSE event handling."""

import asyncio
import json
import logging
import re
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from time import monotonic, time
from typing import Any
from urllib.parse import quote
from uuid import uuid4

import httpx

from xeval.adapters.base import AdapterError, SubmissionError
from xeval.adapters.sse import data_text, frames
from xeval.config.agent import ConnectionConfig
from xeval.domain.events import Event, Evidence, TokenUsage

logger = logging.getLogger(__name__)


class _RequestRejectedError(AdapterError):
    """A protocol response explicitly rejected a request before acceptance."""


class AgentHttpAdapter(ABC):
    """Shared transport; subclasses own session allocation and message protocols."""

    def __init__(
        self,
        config: ConnectionConfig,
        client: httpx.AsyncClient | None = None,
        reconnects: int = 3,
        reconnect_delay: float = 0.2,
    ) -> None:
        """Configure transport; injected clients remain owned by their caller.

        reconnects counts retries after the first stream connection. All HTTP
        operations use configured endpoints and id-token, even with injection.
        Extra message headers apply only to sendMessages, including cancellation
        and interaction replies; userInput data defaults apply only to send.
        Owned clients use a 60-second HTTP timeout; event streaming is bounded
        by the current conversation turn's timeout instead. Environment proxies and certificate
        settings are ignored unless use_environment_proxy enables HTTPX environment settings.
        """
        if reconnects < 0 or reconnect_delay < 0:
            raise ValueError("reconnection settings must be nonnegative")
        self.config = config
        self._owned = client is None
        self._client = client or httpx.AsyncClient(
            verify=config.verify_tls, timeout=60, trust_env=config.use_environment_proxy
        )
        self._reconnects = reconnects
        self._delay = reconnect_delay
        self._sequence = 0
        self._seen: dict[str, set[str]] = {}
        self._received: dict[str, set[str]] = {}
        self._cursors: dict[str, str] = {}

    @property
    @abstractmethod
    def _send_url(self) -> str:
        """The message endpoint used for input, cancellation and interaction replies."""

    @property
    @abstractmethod
    def _stream_url(self) -> str:
        """The event endpoint template containing the runtime session placeholder."""

    @property
    def _headers(self) -> dict[str, str]:
        """The configured authentication header, excluded from captured evidence."""
        return {
            **{
                header_name: header_value.get_secret_value()
                for header_name, header_value in self.config.common_headers.items()
            },
            "id-token": self.config.token.get_secret_value(),
        }

    async def _post(self, url: str, value: dict, *, message: bool = False) -> dict:
        """Submit once, applying message-only headers when requested.

        HTTP failures and invalid or unsuccessful business envelopes raise
        AdapterError without exposing header values in the error message.
        """
        headers = self._headers
        if message:
            headers.update(
                {
                    header_name: header_value.get_secret_value()
                    for header_name, header_value in self.config.send_headers.items()
                }
            )
        response = None
        try:
            response = await self._client.post(url, json=value, headers=headers)
            response.raise_for_status()
            result = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            detail = self._response_failure(response, type(exc).__name__)
            raise AdapterError(detail) from exc
        if not isinstance(result, dict):
            raise AdapterError(self._response_failure(response, "Non-object response"))
        code = result.get("returnCode")
        if (code is not None and code != "SUC0000") or result.get("success") is False:
            raise _RequestRejectedError(self._response_failure(response, "Request rejected"))
        if code != "SUC0000" and result.get("success") is not True:
            raise AdapterError(self._response_failure(response, "Missing success indicator"))
        return result

    def _response_failure(self, response: httpx.Response | None, reason: str) -> str:
        """Log response diagnostics while removing configured credentials and auth fields."""
        body = response.text if response is not None else "No response received"
        secrets = [self.config.token.get_secret_value()]
        secrets.extend(value.get_secret_value() for value in self.config.common_headers.values())
        secrets.extend(value.get_secret_value() for value in self.config.send_headers.values())
        for secret in sorted(set(secrets), key=len, reverse=True):
            if secret:
                body = body.replace(secret, "<REDACTED>")
        body = re.sub(
            r'(?i)("(?:authorization|id[-_]?token|access[-_]?token|refresh[-_]?token|api[-_]?key|password|cookie|secret)"\s*:\s*)"(?:[^"\\]|\\.)*"',
            r'\1"<REDACTED>"',
            body,
        )
        status = response.status_code if response is not None else "unavailable"
        detail = f"x-agent request failed: {reason}; HTTP status={status}; response body={body}"
        logger.error("%s", detail)
        return detail

    async def _submit_post(self, url: str, value: dict, *, message: bool = False) -> dict:
        """Submit once and classify explicit rejection versus uncertain acceptance."""
        try:
            return await self._post(url, value, message=message)
        except AdapterError as error:
            rejected = isinstance(error, _RequestRejectedError)
            if isinstance(error.__cause__, httpx.HTTPStatusError):
                status = error.__cause__.response.status_code
                rejected = 400 <= status < 500 and status not in {408, 409}
            raise SubmissionError(str(error), "rejected" if rejected else "unknown") from error

    async def stop(self, session: str) -> None:
        """Request cancellation once, without removing the server session."""
        await self._post(
            self._send_url, {"type": "stopSession", "sessionId": session}, message=True
        )

    async def respond(self, session: str, request: Event, response: dict) -> None:
        """Resolve an active interaction using explicit response data.

        A confirm answer shorthand is mapped to answers[questionId].
        Request routing and correlation identifiers always come from the captured
        request, never from task-supplied response data.
        """
        wire_request = request.data
        kind = wire_request.get("type")
        data = dict(response)
        payload: dict[str, Any] = {"sessionId": session, "origin": self.config.origin, "data": data}
        if kind == "approvalRequest":
            identifier = wire_request.get("interactionId")
            decision = data.get("decision")
            options = wire_request.get("options", [])
            allowed = {item.get("optionId") for item in options if isinstance(item, dict)}
            if not identifier or not decision or decision not in allowed:
                raise AdapterError("approval response does not match request options")
            payload["type"] = "resolveApproval"
            data.update(interactionId=identifier, clientRequestId=uuid4().hex)
        elif kind == "confirm":
            if "answer" in data and "answers" not in data:
                data["answers"] = {wire_request.get("questionId"): data.pop("answer")}
            if not wire_request.get("questionId") or "answers" not in data:
                raise AdapterError("question response requires questionId and explicit answers")
            payload["type"] = "userAnswerQuestion"
            data["questionId"] = wire_request["questionId"]
        elif kind == "pendingTool":
            if not wire_request.get("toolUseId") or "toolResult" not in data:
                raise AdapterError("pending tool response requires explicit toolResult")
            payload.update(type="resolvePending", toolUseId=wire_request["toolUseId"])
        else:
            raise AdapterError("unsupported interactive request")
        await self._post(self._send_url, payload, message=True)

    async def stream(self, session: str) -> AsyncIterator[Evidence]:
        """Yield original frames until a persisted end, reconnecting only the stream.

        Cursors survive subscriptions between turns. Replay duplicates remain in
        raw evidence and cannot end a new turn; normalize omits duplicate facts
        by eventId. Exhausted retries and invalid cursors raise AdapterError; an
        idle synthetic end without eventId never proves execution completion.
        """
        cursor = self._cursors.get(session)
        received = self._received.setdefault(session, set())
        encoded_session = quote(session, safe="")
        url = self._stream_url.replace("{sessionId}", encoded_session)
        for attempt in range(self._reconnects + 1):
            headers = self._headers
            if cursor:
                headers["Last-Event-ID"] = cursor
            try:
                async with self._client.stream(
                    "GET", url, headers=headers, timeout=None
                ) as response:
                    if response.status_code >= 400:
                        raise AdapterError(f"x-agent stream rejected (HTTP {response.status_code})")
                    async for raw in frames(response.aiter_text()):
                        evidence = self._parse(raw)
                        duplicate = evidence.event_id in received
                        if evidence.event_id and not evidence.parse_error:
                            if not duplicate:
                                cursor = evidence.event_id
                                self._cursors[session] = cursor
                                received.add(evidence.event_id)
                        yield evidence
                        value = evidence.data
                        if isinstance(value, dict) and value.get("type") == "end" and cursor:
                            if evidence.event_id and not evidence.parse_error and not duplicate:
                                return
            except httpx.TransportError:
                pass
            if attempt < self._reconnects:
                await asyncio.sleep(self._delay)
        raise AdapterError("x-agent event stream ended before a persisted end; retries exhausted")

    def _parse(self, raw: str) -> Evidence:
        """Parse data without changing its original frame or accepting non-JSON numbers.

        Stamps the receive time from wall-clock and monotonic clocks so downstream
        consumers can measure per-step latency without a separate timing source.
        """
        captured_at = time()
        captured_monotonic = monotonic()
        self._sequence += 1
        text = data_text(raw)
        value = None
        error = None
        if text is not None:
            try:
                value = json.loads(text, parse_constant=_reject_constant)
            except (ValueError, TypeError):
                error = "invalid JSON event data"
        if not re.search(r"(?:\r\n\r\n|\n\n|\r\r|\r\n\n|\n\r\n)$", raw):
            error = "incomplete SSE frame"
        event_id = value.get("eventId") if isinstance(value, dict) else None
        return Evidence(
            id=f"e{self._sequence:08d}",
            raw=raw,
            data_present=text is not None,
            data=value,
            parse_error=error,
            event_id=event_id if isinstance(event_id, str) and event_id else None,
            captured_at=captured_at,
            captured_monotonic=captured_monotonic,
        )

    def normalize(self, evidence: Evidence, session: str) -> list[Event]:
        """Convert semantic snapshots and deltas into correlated public events.

        Evaluation projection excludes deltas. Protocol boundaries, hooks, memory
        notices and unknown event types remain raw evidence only. Only a persisted
        end is terminal; streamEnd closes a text block, not a conversation turn.
        Each fact inherits its source frame receive timestamps for latency analysis.
        """
        data = evidence.data
        if not isinstance(data, dict) or evidence.parse_error:
            return []
        if evidence.event_id:
            seen = self._seen.setdefault(session, set())
            if evidence.event_id in seen:
                return []
            seen.add(evidence.event_id)
        kind = data.get("type")
        kwargs: dict[str, Any] = {
            "evidence_id": evidence.id,
            "session_id": session,
            "event_id": evidence.event_id,
            "captured_at": evidence.captured_at,
            "captured_monotonic": evidence.captured_monotonic,
            "turn_id": _string(data.get("turnId")),
            "call_id": _string(data.get("toolUseId")),
            "parent_call_id": _string(data.get("parentToolUseId")),
            "scope": "subagent"
            if str(kind).startswith("subagent") or data.get("parentToolUseId")
            else "root",
            "source_agent": _string(data.get("agent")),
            "data": data,
        }
        if kind in {"toolUsed", "subagentToolUsed", "toolResult", "subagentToolResult"}:
            name = data.get("tool") if kind.endswith("Used") else data.get("toolName")
            name = _string(name)
            kwargs.update(
                kind="tool_call" if kind.endswith("Used") else "tool_result",
                tool_name=self.config.tool_aliases.get(name, name) if name else None,
                input=data.get("input"),
                output=data.get("output"),
                status="error"
                if data.get("error")
                else "success"
                if data.get("error") is False
                else "unknown",
            )
        elif kind in {"chat", "contactCard", "subagentChat", "delta", "streamDelta", "textDelta"}:
            role = data.get("role", "assistant")
            if role not in {"assistant", "user", "tool", "system"}:
                return []
            kwargs.update(
                kind="message",
                output=data.get("text") if kind == "textDelta" else data.get("content"),
                message_role=role,
                message_format="delta"
                if kind in {"delta", "streamDelta", "textDelta"}
                else "snapshot",
            )
        elif kind in {"userInput", "subagentUserText"}:
            kwargs.update(
                kind="message",
                message_role="user",
                output=_user_text(data) if kind == "userInput" else data.get("content"),
            )
        elif kind in {"thinking", "subagentThinking"}:
            kwargs.update(kind="reasoning", output=data.get("content", data.get("text")))
        elif kind == "handoff":
            kwargs.update(
                kind="handoff",
                source_agent=_string(data.get("from")),
                target_agent=_string(data.get("to")),
            )
        elif kind in {"plan", "planUpdate", "subagentPlanUpdate"}:
            steps, statuses = _plan_snapshot(data)
            kwargs.update(
                kind="plan",
                plan_steps=steps,
                plan_statuses=statuses,
            )
        elif kind in {"approvalRequest", "confirm", "pendingTool"}:
            if data.get("active") is False:
                return []
            kwargs.update(
                kind="interaction",
                interaction_type=kind,
                interaction_id=_string(
                    data.get("interactionId") or data.get("questionId") or data.get("toolUseId")
                ),
                tool_name=_string(data.get("toolName")),
                input={
                    **_interaction_content(data),
                    "approval_type": data.get("approvalType"),
                    "request": data.get("request"),
                },
            )
        elif kind == "end" and evidence.event_id:
            kwargs["token_usage"] = _token_usage(data.get("usage"), evidence.id)
            kwargs.update(
                kind="end",
                status="error" if data.get("error") else "unknown",
                terminal_status="cancelled"
                if data.get("stopReason") == "cancelled"
                else "error"
                if data.get("error")
                else "completed",
            )
        elif kind == "error":
            kwargs.update(kind="error", status="error", output=data.get("content"))
        else:
            return []
        return [Event(**kwargs)]

    async def aclose(self) -> None:
        """Close the HTTP client only when this adapter created it."""
        if self._owned:
            await self._client.aclose()


def _string(value: Any) -> str | None:
    """Keep string identifiers unchanged; treat other JSON types as unknown."""
    return value if isinstance(value, str) else None


def _user_text(data: dict[str, Any]) -> str:
    """Select submitted text without forwarding configuration or environment data."""
    payload = data.get("data")
    if not isinstance(payload, dict) or not isinstance(payload.get("contents"), list):
        return ""
    return "\n".join(
        item["value"]
        for item in payload["contents"]
        if isinstance(item, dict)
        and item.get("type") == "text"
        and isinstance(item.get("value"), str)
    )


def _plan_snapshot(data: dict[str, Any]) -> tuple[list[str], list[str | None]]:
    """Select ordered public plan titles and aligned statuses from a full snapshot."""
    tasks = data.get("tasks", data.get("steps"))
    titles = []
    statuses = []
    if not isinstance(tasks, list):
        return titles, statuses
    for task in tasks:
        if isinstance(task, str):
            titles.append(task)
            statuses.append(None)
        elif isinstance(task, dict) and isinstance(task.get("title"), str):
            titles.append(task["title"])
            statuses.append(_string(task.get("status")))
    return titles, statuses


def _interaction_content(data: dict) -> dict:
    """Select public question text and choice labels without routing metadata."""
    questions = data.get("questions")
    if isinstance(questions, dict):
        questions = list(questions.values())
    if not isinstance(questions, list):
        questions = [data] if isinstance(data.get("question"), str) else []
    normalized = []
    for question in questions:
        if isinstance(question, str):
            normalized.append({"text": question, "choices": []})
            continue
        if not isinstance(question, dict):
            continue
        text = question.get("question") or question.get("text") or question.get("title")
        if not isinstance(text, str):
            continue
        choices = []
        options = question.get("options")
        for option in options if isinstance(options, list) else []:
            label = (
                option.get("label") or option.get("text") if isinstance(option, dict) else option
            )
            if isinstance(label, str):
                choices.append(label)
        normalized.append({"text": text, "choices": choices})
    return {"questions": normalized} if normalized else {}


def _reject_constant(value: str) -> None:
    """Reject NaN and infinity accepted by the default JSON decoder.

    Raises:
        ValueError: Always, so non-JSON numeric constants become parse errors.
    """
    raise ValueError("non-JSON numeric constant")


def _token_usage(value: Any, evidence_id: str) -> TokenUsage:
    """Normalize final x-agent usage without estimating absent breakdowns."""
    value = value if isinstance(value, dict) else {}
    counts = {
        field: value[field]
        for field in TokenUsage.model_fields
        if field != "evidence_ids" and type(value.get(field)) is int and value[field] >= 0
    }
    if "total_tokens" not in counts and {"input_tokens", "output_tokens"} <= counts.keys():
        counts["total_tokens"] = counts["input_tokens"] + counts["output_tokens"]
    return TokenUsage(**counts, evidence_ids=[evidence_id] if counts else [])
