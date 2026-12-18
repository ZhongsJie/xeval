"""Expose bounded report queries and packaged assets on a loopback HTTP server."""

import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from xeval.application.queries import ModelEvalReportQuery, ReportQuery, page
from xeval.application.report_models import ReportFilters, TrialFilters
from xeval.config.runtime import ReportSettings

logger = logging.getLogger(__name__)
_ASSETS = {
    "/": ("index.html", "text/html"),
    "/dashboard.js": ("dashboard.js", "text/javascript"),
    "/dashboard.css": ("dashboard.css", "text/css"),
    "/inter-latin.woff2": ("inter-latin.woff2", "font/woff2"),
    "/THIRD_PARTY_LICENSES.txt": ("THIRD_PARTY_LICENSES.txt", "text/plain"),
}


class ReportServer(ThreadingHTTPServer):
    """Own a loopback socket and report reader; close via a context manager."""

    daemon_threads = True

    def __init__(
        self,
        source: Path,
        port: int = 8000,
        settings: ReportSettings | None = None,
        *,
        model_eval_report: ModelEvalReportQuery | None = None,
    ) -> None:
        """Validate the source and bind; socket errors propagate to the caller."""
        self.settings = settings or ReportSettings()
        self.query = ReportQuery(source)
        self.model_eval_report = model_eval_report
        super().__init__(("127.0.0.1", port), ReportHandler)

    @property
    def url(self) -> str:
        """Return the exact browser origin of the bound loopback socket."""
        return f"http://127.0.0.1:{self.server_port}"


class ReportHandler(BaseHTTPRequestHandler):
    """Serve only explicit same-origin reads; never expose arbitrary disk files."""

    server: ReportServer

    def log_message(self, format: str, *args: Any) -> None:
        """Avoid logging paths, user query values or business content."""
        logger.debug("Report HTTP request completed")

    def _send(
        self, status: int, value: bytes, content_type: str, *, download: str | None = None
    ) -> None:
        """Send a bounded response with same-origin and content isolation headers."""
        self.send_response(status)
        if download is not None:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        else:
            content_type += "; charset=utf-8"
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(value)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        try:
            self.wfile.write(value)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, status: int, value: dict) -> None:
        """Serialize JSON responses without non-finite numbers."""
        self._send(
            status,
            json.dumps(value, ensure_ascii=False, allow_nan=False).encode(),
            "application/json",
        )

    def _error(self, status: int, code: str, message: str) -> None:
        """Return a predictable public error without original exception content."""
        self._json(status, {"error": {"code": code, "message": message}})

    def do_GET(self) -> None:
        """Dispatch safe local reads with structural errors mapped to HTTP status."""
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        if host not in allowed or (origin is not None and origin != "http://" + host):
            self._error(403, "forbidden_origin", "Use the local report URL")
            return
        url = urlsplit(self.path)
        if url.path in _ASSETS:
            name, content_type = _ASSETS[url.path]
            self._send(
                200, files("xeval.viewer").joinpath("static", name).read_bytes(), content_type
            )
            return
        try:
            params = parse_qs(url.query, keep_blank_values=True)
            if any(len(values) != 1 for values in params.values()):
                raise RequestError("Duplicate query parameters")
            values = {key: value[0] for key, value in params.items()}
            if url.path in {
                "/api/model-evals",
                "/api/model-eval",
                "/api/model-eval-detail",
                "/api/model-eval.xlsx",
            }:
                self._serve_model_eval(url.path, values)
                return
            if url.path == "/api/report.xlsx":
                self._serve_batch_excel(values)
                return
            result = self._query(url.path, values)
            self._json(200, result)
        except PermissionError:
            self._error(403, "forbidden_path", "Artifact is outside the selected report source")
        except FileNotFoundError:
            self._error(404, "not_found", "Report or artifact not found")
        except RequestError:
            self._error(400, "invalid_request", "Invalid query parameters")
        except (OSError, ValueError, TypeError, KeyError, UnicodeError):
            self._error(422, "invalid_artifact", "Report artifact is unreadable or invalid")
        except Exception:
            logger.error("Unexpected report query failure")
            self._error(500, "internal_error", "Report query failed")

    def _serve_model_eval(self, route: str, params: dict[str, str]) -> None:
        """Serve model evaluations alongside the regular batch query routes."""
        selected = self.server.model_eval_report
        if route == "/api/model-evals":
            if params:
                raise RequestError("Unexpected query parameters")
            self._json(200, {"items": self.server.query.model_evals(selected)})
            return

        if route == "/api/model-eval":
            allowed = {
                "report",
                "offset",
                "limit",
                "search",
                "column",
                "status",
                "task_id",
                "input_id",
            }
        elif route == "/api/model-eval-detail":
            allowed = {"report", "task_id", "input_id", "attempt"}
        else:
            allowed = {"report"}
        if params.keys() - allowed:
            raise RequestError("Unexpected query parameters")
        reference = params.get("report", "@selected")
        if reference == "@selected":
            if selected is None:
                raise FileNotFoundError("No model evaluation selected")
            report = selected
        else:
            report = self.server.query.model_eval(reference)
        if route == "/api/model-eval":
            try:
                result = report.view(
                    int(params.get("offset", "0")),
                    int(params.get("limit", "50")),
                    search=params.get("search", ""),
                    column=params.get("column", "all"),
                    status=params.get("status", ""),
                    task_id=params.get("task_id", ""),
                    input_id=params.get("input_id", ""),
                )
            except ValueError as error:
                raise RequestError("Invalid model trial query") from error
            self._json(200, result)
        elif route == "/api/model-eval-detail":
            task_id = params.get("task_id", "")
            input_id = params.get("input_id", "")
            if not task_id or not input_id:
                raise RequestError("Task and input identifiers are required")
            attempt: int | None = None
            if params.get("attempt"):
                try:
                    attempt = int(params["attempt"])
                    if attempt < 1:
                        raise ValueError("Attempt must be positive")
                except ValueError as error:
                    raise RequestError("Invalid trial attempt") from error
            self._json(200, report.detail(task_id, input_id, attempt=attempt))
        else:
            self._send(
                200,
                report.excel(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                download="model-eval.xlsx",
            )

    def _serve_batch_excel(self, params: dict[str, str]) -> None:
        """Export one selected saved agent evaluation batch as an Excel download."""
        if params.keys() != {"batch"} or not params.get("batch"):
            raise RequestError("Batch identifier is required")
        workbook, filename = self.server.query.batch_excel(params["batch"])
        self._send(
            200,
            workbook,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            download=filename,
        )

    def _query(self, route: str, params: dict[str, str]) -> dict:
        """Validate public query controls before any report artifacts are read."""
        query = self.server.query
        routes = {
            "/api/reports",
            "/api/report",
            "/api/tasks",
            "/api/task-input",
            "/api/trials",
            "/api/trial",
            "/api/records",
            "/api/analysis",
            "/api/trial-navigation",
        }
        if route not in routes:
            raise FileNotFoundError("Unknown route")
        required = set() if route == "/api/reports" else {"batch"}
        if route in {"/api/trial", "/api/records", "/api/trial-navigation"}:
            required.add("trial")
        if route == "/api/task-input":
            required.add("task_id")
        if route == "/api/records":
            required.add("kind")
        if route == "/api/analysis":
            required.add("section")
        filter_keys = {
            "search",
            "task_id",
            "execution",
            "assessment",
            "evaluation",
            "unstable",
            "assessment_error",
            "grader_id",
            "grader_status",
            "score_min",
            "score_max",
            "sort",
            "direction",
        }
        compact = params.get("projection") == "compact"
        allowed = set(required)
        if route in {"/api/reports", "/api/tasks", "/api/trials", "/api/records"} or (
            route == "/api/analysis" and params.get("section") == "scoring"
        ):
            allowed |= {"offset", "limit"}
        if route in {"/api/reports", "/api/report", "/api/trials", "/api/trial"}:
            allowed.add("projection")
        if route == "/api/reports":
            allowed.add("search")
        if route == "/api/report" and compact:
            allowed.add("grader_columns")
        if route == "/api/trials":
            allowed |= (
                filter_keys | {"grader_columns"}
                if compact
                else {"search", "execution", "evaluation"}
            )
        if route == "/api/tasks":
            allowed |= filter_keys | {"grader_columns", "k", "locate_trial", "include_previews"}
        if route == "/api/trials" and compact:
            allowed.add("include_previews")
        if route == "/api/trial-navigation":
            allowed |= filter_keys | {"mode", "task_limit", "trial_limit", "child_limit"}
        if route == "/api/analysis" and params.get("section") == "scoring":
            allowed.add("search")
        if route == "/api/records":
            allowed |= {"reference", "event_kind", "turn_index", "evidence_id"}
        if params.keys() - allowed or any(not params.get(key) for key in required):
            raise RequestError()
        try:
            projection = params.get("projection", "")
            if params.get("include_previews", "false") not in {"true", "false"}:
                raise ValueError("Invalid preview selection")
            include_previews = params.get("include_previews") == "true"
            permitted_projection = {"", "content"} if route == "/api/trial" else {"", "compact"}
            if projection not in permitted_projection:
                raise ValueError("Invalid projection")
            offset, limit = int(params.get("offset", "0")), int(params.get("limit", "50"))
            page([], offset, limit)
            values = {key: value for key, value in params.items() if key in filter_keys}
            for name in ("execution", "assessment", "evaluation", "grader_status", "direction"):
                if values.get(name) == "":
                    values[name] = None
            for name in ("score_min", "score_max"):
                if name in values:
                    values[name] = float(values[name])
            for name in ("unstable", "assessment_error"):
                if name in values:
                    if values[name] not in {"true", "false"}:
                        raise ValueError("Invalid boolean")
                    values[name] = values[name] == "true"
            if "grader_columns" in params:
                values["grader_columns"] = json.loads(params["grader_columns"])
            filters = ReportFilters.model_validate(values)
            filters.validate_combination()
            k = int(params["k"]) if "k" in params else None
            if k is not None and not 1 <= k <= 2147483647:
                raise ValueError("Invalid k")
            sizes = {
                name: int(params.get(name, "50"))
                for name in ("task_limit", "trial_limit", "child_limit")
            }
            for size in sizes.values():
                page([], 0, size)
            mode = params.get("mode", "tasks")
            if mode not in {"tasks", "trials"}:
                raise ValueError("Invalid mode")
            turn_index = int(params["turn_index"]) if "turn_index" in params else None
            if turn_index is not None and turn_index < 1:
                raise ValueError("Invalid turn")
            if route == "/api/analysis" and params["section"] not in {"overview", "scoring"}:
                raise ValueError("Invalid section")
            if route == "/api/records":
                kinds = {
                    "message",
                    "reasoning",
                    "tool_call",
                    "tool_result",
                    "interaction",
                    "error",
                    "end",
                    "plan",
                    "handoff",
                }
                if params["kind"] not in {"events", "evidence"} or (
                    params.get("event_kind") and params["event_kind"] not in kinds
                ):
                    raise ValueError("Invalid record kind")
                record_filters = bool(
                    params.get("event_kind") or turn_index is not None or params.get("evidence_id")
                )
                if record_filters and (params["kind"] != "events" or params.get("reference")):
                    raise ValueError("Invalid record controls")
        except (ValueError, TypeError) as error:
            raise RequestError() from error
        if route == "/api/reports":
            if compact or params.get("search"):
                return query.compact_reports(params.get("search", ""), offset, limit)
            result = query.reports()
            return {**page(result["reports"], offset, limit), "warnings": result["warnings"]}
        batch = params["batch"]
        if route == "/api/report":
            result = (
                query.compact_summary(batch, grader_columns=filters.grader_columns)
                if compact
                else {key: value for key, value in query.summary(batch).items() if key != "trials"}
            )
            return result | {"session_url_template": self.server.settings.session_url_template}
        if route == "/api/tasks":
            return query.tasks(
                batch, filters, offset, limit, k, params.get("locate_trial", ""), include_previews
            )
        if route == "/api/task-input":
            return query.task_input(batch, params["task_id"])
        if route == "/api/trials":
            if compact:
                return query.compact_trials(batch, filters, offset, limit, include_previews)
            legacy = TrialFilters(
                search=filters.search, execution=filters.execution, evaluation=filters.evaluation
            )
            return query.trials(
                batch, legacy.search, legacy.execution or "", legacy.evaluation or "", offset, limit
            )
        if route == "/api/analysis":
            return query.analysis(batch, params["section"], offset, limit, params.get("search", ""))
        if route == "/api/trial-navigation":
            return query.navigation(batch, params["trial"], filters, mode, **sizes)
        if route == "/api/trial":
            return (
                query.content(batch, params["trial"])
                if projection == "content"
                else query.detail(batch, params["trial"])
            )
        return query.records(
            batch,
            params["trial"],
            params["kind"],
            offset,
            limit,
            params.get("reference", ""),
            params.get("event_kind", ""),
            turn_index,
            params.get("evidence_id", ""),
        )


class RequestError(ValueError):
    """A malformed public HTTP query, distinct from a damaged saved artifact."""
