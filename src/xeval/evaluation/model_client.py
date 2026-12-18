"""Replaceable Evaluation model protocol and bounded Chat Completions transport."""

import asyncio
import json
import logging
from dataclasses import dataclass
from time import monotonic
from typing import Literal, Protocol

import httpx
from pydantic import Field, model_validator

from xeval.config.evaluation_model import EvaluationModelConfig
from xeval.domain.base import DisplayName, StrictModel
from xeval.domain.events import TokenUsage
from xeval.domain.templates import EvaluationRequest
from xeval.evaluation.diagnostics import format_model_request_error

logger = logging.getLogger(__name__)


class ModelEvaluationVerdict(StrictModel):
    """A structured model assessment; unknown never carries a fabricated score."""

    status: Literal["scored", "unknown"]
    score: float | None = Field(ge=0, le=1, allow_inf_nan=False)
    reason: DisplayName

    @model_validator(mode="after")
    def validate_score(self) -> "ModelEvaluationVerdict":
        """Require a score exactly when the model reports a scored verdict."""
        if (self.status == "scored") != (self.score is not None):
            raise ValueError("score must be present only for a scored verdict")
        return self


@dataclass
class ModelAssessment:
    """One parsed model assessment with its original assistant content and usage."""

    verdict: ModelEvaluationVerdict
    raw_output: str
    token_usage: TokenUsage
    model: str
    duration: float


class ModelEvaluationError(Exception):
    """A sanitized failure with optional model text for the local audit only."""

    def __init__(
        self, message: str, raw_output: str | None = None, token_usage: TokenUsage | None = None
    ) -> None:
        """Keep raw model data out of the displayed exception message."""
        super().__init__(message)
        self.raw_output = raw_output
        self.token_usage = token_usage


class EvaluationModel(Protocol):
    """Caller-owned model grading boundary independent of the Agent adapter."""

    def snapshot(self) -> dict:
        """Return nonsecret model/version/settings metadata for this evaluation model."""
        ...

    async def assess(self, request: EvaluationRequest) -> ModelAssessment:
        """Assess selected observations or raise ModelEvaluationError/CancelledError."""
        ...


class ChatCompletionsEvaluator:
    """An independent grading client for compatible Chat Completions APIs."""

    def __init__(
        self, settings: EvaluationModelConfig, client: httpx.AsyncClient | None = None
    ) -> None:
        """Create bounded grading slots; injected HTTP clients remain caller-owned.

        Owned clients apply settings.verify_tls and ignore proxy environment
        variables. Injected clients retain their TLS and environment policies.
        There are no automatic retries
        or paid calls beyond one request per grader/trial. Headers are not saved.
        """
        self.settings = settings
        self._owned = client is None
        self._client = client or httpx.AsyncClient(verify=settings.verify_tls, trust_env=False)
        self._slots = asyncio.Semaphore(settings.concurrency)

    def snapshot(self) -> dict:
        """Return the transport contract version and credential-free profile."""
        return {
            "protocol": "chat-completions",
            **self.settings.snapshot(),
        }

    def _log_payload(self, label: str, payload: str) -> None:
        """Log model bodies at DEBUG without configured API or header secrets."""
        if not logger.isEnabledFor(logging.DEBUG):
            return
        secrets = [value.get_secret_value() for value in self.settings.headers.values()]
        if self.settings.api_key:
            secrets.append(self.settings.api_key.get_secret_value())
        for secret in sorted(set(secrets), key=len, reverse=True):
            if secret:
                payload = payload.replace(secret, "<REDACTED>")
        logger.debug("Evaluation model %s: %s", label, payload)

    async def assess(self, request: EvaluationRequest) -> ModelAssessment:
        """Send only selected observations and parse a strict JSON verdict.

        Raises:
            ModelEvaluationError: On excess input, timeout, HTTP or invalid model output.
            asyncio.CancelledError: When grading is externally cancelled.
        """
        if len(request.user_prompt) + len(request.system_prompt) > self.settings.max_input_chars:
            raise ModelEvaluationError(
                "Evaluation model input exceeds max_input_chars; no data was truncated or sent"
            )
        headers = {
            name: secret.get_secret_value() for name, secret in self.settings.headers.items()
        }
        if self.settings.api_key:
            headers["authorization"] = "Bearer " + self.settings.api_key.get_secret_value()
        request_payload = {
            "model": self.settings.model,
            self.settings.token_limit_parameter: self.settings.max_tokens,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
        }
        if self.settings.send_temperature and self.settings.temperature is not None:
            request_payload["temperature"] = self.settings.temperature
        started = monotonic()
        assistant_content = None
        token_usage = None
        try:
            async with self._slots, asyncio.timeout(self.settings.timeout):
                self._log_payload("request", json.dumps(request_payload, ensure_ascii=False))
                response = await self._client.post(
                    self.settings.base_url + "/chat/completions",
                    json=request_payload,
                    headers=headers,
                    timeout=self.settings.timeout,
                )
                self._log_payload("response", f"HTTP {response.status_code} {response.text}")
                response.raise_for_status()
                if len(response.text) > self.settings.max_response_chars:
                    raise ModelEvaluationError(
                        "Evaluation model response exceeds max_response_chars"
                    )
                response_data = response.json()
                token_usage = _response_usage(response_data)
                choice = response_data["choices"][0]
                assistant_content = choice["message"]["content"]
                if not isinstance(assistant_content, str):
                    raise ModelEvaluationError(
                        "Evaluation model response must contain JSON text", token_usage=token_usage
                    )
                if choice.get("finish_reason") not in {None, "stop"}:
                    raise ModelEvaluationError(
                        "Evaluation model response did not finish normally",
                        assistant_content,
                        token_usage,
                    )
                verdict = _parse_verdict(assistant_content, request.choice_scores)
        except (httpx.HTTPError, TimeoutError) as error:
            raise ModelEvaluationError(
                format_model_request_error(
                    error, self.settings, use_environment_proxy=self._client.trust_env
                )
            ) from None
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise ModelEvaluationError(
                "Evaluation model returned an invalid structured verdict",
                assistant_content,
                token_usage,
            ) from None
        return ModelAssessment(
            verdict,
            assistant_content,
            token_usage or TokenUsage(),
            self.settings.model,
            monotonic() - started,
        )

    async def aclose(self) -> None:
        """Release only the HTTP client created by this transport."""
        if self._owned:
            await self._client.aclose()


def _response_usage(response_data: object) -> TokenUsage:
    """Normalize model token counts, including malformed assessment replies."""
    token_usage = response_data.get("usage") if isinstance(response_data, dict) else None
    token_usage = token_usage if isinstance(token_usage, dict) else {}
    counts = {
        target: token_usage[source]
        for target, source in (
            ("input_tokens", "prompt_tokens"),
            ("output_tokens", "completion_tokens"),
            ("total_tokens", "total_tokens"),
        )
        if type(token_usage.get(source)) is int and token_usage[source] >= 0
    }
    return TokenUsage(**counts)


class ModelChoiceVerdict(StrictModel):
    """A label-based assessment mapped to a score by the template, not the model."""

    status: Literal["scored", "unknown"]
    choice: str | None
    reason: DisplayName

    @model_validator(mode="after")
    def validate_choice(self) -> "ModelChoiceVerdict":
        """Require a label exactly when the model reports a scored assessment."""
        if (self.status == "scored") != (self.choice is not None):
            raise ValueError("choice must be present only for scored assessments")
        return self


def _parse_verdict(content: str, choice_scores: dict[str, float] | None) -> ModelEvaluationVerdict:
    """Strictly parse numeric scores or map a known classification label."""
    if choice_scores is None:
        return ModelEvaluationVerdict.model_validate_json(content)
    assessment = ModelChoiceVerdict.model_validate_json(content)
    score = choice_scores[assessment.choice] if assessment.status == "scored" else None
    return ModelEvaluationVerdict(status=assessment.status, score=score, reason=assessment.reason)
