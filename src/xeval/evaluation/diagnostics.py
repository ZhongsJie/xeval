"""Explain model request failures using safe metadata and configuration hints."""

import errno
import socket
import ssl
from dataclasses import dataclass

import httpx

from xeval.config.evaluation_model import EvaluationModelConfig


@dataclass(frozen=True)
class _FailureAdvice:
    """A controlled failure label and remedy, never arbitrary provider text."""

    reason: str
    action: str


def format_model_request_error(
    error: Exception, settings: EvaluationModelConfig, *, use_environment_proxy: bool
) -> str:
    """Describe endpoint, native cause and remedies without copying error text.

    Only configured endpoint, exception classes, numeric OS codes and fixed hints
    are included. Known API/header secrets are redacted from the endpoint. Raw
    exception messages, request payloads, response bodies and headers are omitted.
    use_environment_proxy describes the actual HTTP client's environment-proxy policy.
    """
    causes = _exception_chain(error)
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        title = f"Evaluation model HTTP error {status}"
        advice = _http_advice(status)
    elif isinstance(error, (httpx.TimeoutException, TimeoutError)):
        title = f"Evaluation model request timed out ({type(error).__name__})"
        advice = _timeout_advice(error)
    else:
        title = f"Evaluation model transport failed ({type(error).__name__})"
        advice = _transport_advice(causes)
    endpoint = settings.base_url + "/chat/completions"
    secrets = [secret.get_secret_value() for secret in settings.headers.values()]
    if settings.api_key is not None:
        secrets.append(settings.api_key.get_secret_value())
    for secret in sorted(secrets, key=len, reverse=True):
        if secret:
            endpoint = endpoint.replace(secret, "<REDACTED>")
    policy = "allowed" if use_environment_proxy else "ignored"
    lines = [
        title,
        f"Endpoint: POST {endpoint}",
        f"Cause: {advice.reason}",
        "Exception chain: " + " -> ".join(_safe_exception_label(cause) for cause in causes),
        f"Settings: evaluation_model.timeout={settings.timeout:g}s; "
        f"evaluation_model.verify_tls={str(settings.verify_tls).lower()}; "
        f"environment proxy variables {policy}.",
        f"Action: {advice.action}",
    ]
    if not use_environment_proxy and (
        not isinstance(error, httpx.HTTPStatusError) or error.response.status_code == 407
    ):
        lines.append(
            "Proxy note: HTTP_PROXY/HTTPS_PROXY do not affect this client. "
            "evaluation_model currently has no proxy option; if your network requires a proxy, "
            "use a directly reachable model endpoint/network or gateway."
        )
    return "\n".join(lines)


def _exception_chain(error: BaseException) -> list[BaseException]:
    """Follow explicit/native causes safely, including cyclic exception chains."""
    causes = []
    visited: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in visited and len(causes) < 16:
        visited.add(id(current))
        causes.append(current)
        current = current.__cause__ or current.__context__
    return causes


def _safe_exception_label(error: BaseException) -> str:
    """Keep native numeric error codes without exposing arbitrary exception text."""
    label = type(error).__name__
    if isinstance(error, OSError) and type(error.errno) is int:
        label += f"(errno={error.errno})"
    if isinstance(error, ssl.SSLCertVerificationError):
        verify_code = getattr(error, "verify_code", None)
        if type(verify_code) is int:
            label += f"(verify_code={verify_code})"
    return label


def _transport_advice(causes: list[BaseException]) -> _FailureAdvice:
    """Classify native causes; leave unproven network failures explicitly generic."""
    for cause in causes:
        if isinstance(cause, ssl.SSLCertVerificationError):
            return _FailureAdvice(
                "TLS certificate verification failed.",
                "Check the model service certificate chain, hostname and TLS interception; "
                "use a trusted server certificate or correct evaluation_model.base_url. "
                "Check evaluation_model.verify_tls (default true) for certificate verification.",
            )
        if isinstance(cause, ssl.SSLError):
            return _FailureAdvice(
                "TLS handshake failed.",
                "Check the HTTPS scheme in evaluation_model.base_url and the gateway TLS settings.",
            )
        if isinstance(cause, socket.gaierror):
            return _FailureAdvice(
                "DNS lookup failed for the evaluation model service.",
                "Check the hostname in evaluation_model.base_url, DNS resolution and VPN access.",
            )
        if isinstance(cause, ConnectionRefusedError) or (
            isinstance(cause, OSError) and cause.errno == errno.ECONNREFUSED
        ):
            return _FailureAdvice(
                "Connection refused by the model service host/port.",
                "Check evaluation_model.base_url and its port; start the model service "
                "or verify the gateway listener and firewall.",
            )
        if isinstance(cause, OSError) and cause.errno in {errno.ENETUNREACH, errno.EHOSTUNREACH}:
            return _FailureAdvice(
                "Network or host unreachable.",
                "Check routing, VPN and firewall access to evaluation_model.base_url.",
            )
        if isinstance(cause, ConnectionResetError):
            return _FailureAdvice(
                "Connection reset before the model response completed.",
                "Check the model service/gateway health and network connection.",
            )
        if isinstance(cause, httpx.ProxyError):
            return _FailureAdvice(
                "Proxy connection failed.",
                "Check the HTTP client's proxy reachability and authentication; "
                "Agent proxy settings do not configure the evaluation model client.",
            )
        if isinstance(cause, httpx.ProtocolError):
            return _FailureAdvice(
                "HTTP protocol exchange failed or the service closed the connection unexpectedly.",
                "Check evaluation_model.base_url points to the HTTP Chat Completions API "
                "and check gateway forwarding and model service health.",
            )
    return _FailureAdvice(
        "The model request failed; no classified native cause was supplied.",
        "Check evaluation_model.base_url, DNS, service port, network/VPN and TLS trust. "
        "Use the exception chain to distinguish this from an API authentication error.",
    )


def _timeout_advice(error: Exception) -> _FailureAdvice:
    """Identify timeout phases without implying that a retry is safe or automatic."""
    if isinstance(error, httpx.ConnectTimeout):
        return _FailureAdvice(
            "Connection establishment timed out.",
            "Check evaluation_model.base_url, DNS, port, routing and VPN; "
            "increase evaluation_model.timeout only if connection setup is legitimately slow.",
        )
    if isinstance(error, httpx.PoolTimeout):
        return _FailureAdvice(
            "Timed out waiting for an HTTP connection slot.",
            "Reduce evaluation_model.concurrency or check the injected HTTP client's pool limits.",
        )
    if isinstance(error, httpx.WriteTimeout):
        return _FailureAdvice(
            "Sending the evaluation request timed out.",
            "Check network/gateway throughput, reduce selected template inputs or "
            "increase evaluation_model.timeout.",
        )
    return _FailureAdvice(
        "Waiting for the model response or the overall request deadline timed out.",
        "Check model service load; increase evaluation_model.timeout or reduce "
        "evaluation_model.max_tokens/evaluation_model.concurrency.",
    )


def _http_advice(status: int) -> _FailureAdvice:
    """Map HTTP status categories to existing configuration fields and service checks."""
    actions = {
        400: "Check evaluation_model.model, token_limit_parameter and send_temperature.",
        401: "Check evaluation_model.auth.api_key and authentication in evaluation_model.headers.",
        403: "Check model/workspace permissions and required evaluation_model.headers.",
        404: "Check evaluation_model.base_url; xeval appends /chat/completions automatically.",
        407: "Check proxy authentication and the HTTP client's proxy configuration.",
        413: "Reduce selected template inputs and check the service's request-size limits.",
        422: "Check evaluation_model.model, token_limit_parameter and send_temperature.",
        426: "Check evaluation_model.base_url targets the HTTP API, not an upgrade-only endpoint.",
        429: "Reduce evaluation_model.concurrency and check model quota/rate limits.",
    }
    if status in actions:
        action = actions[status]
    elif status in {408, 504}:
        action = "Check gateway/model response time and evaluation_model.timeout."
    elif status >= 500:
        action = "Check model service/gateway health and availability before trying again."
    else:
        action = (
            "Check evaluation_model.base_url, model API compatibility and service access policy."
        )
    return _FailureAdvice(f"The evaluation model service returned HTTP {status}.", action)
