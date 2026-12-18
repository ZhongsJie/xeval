"""Own the file and correlation context for one CLI evaluation invocation."""

import logging
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from time import gmtime
from types import TracebackType

_CONTEXT: ContextVar[dict[str, str | int]] = ContextVar("evaluation_log_context", default={})
_LOGGER = logging.getLogger("xeval")


class _RuntimeFormatter(logging.Formatter):
    """Render correlation fields and exception locations without sensitive values."""

    converter = gmtime

    def format(self, record: logging.LogRecord) -> str:
        """Fill correlation defaults without mutating shared logging records."""
        safe_record = logging.makeLogRecord(record.__dict__.copy())
        for field in ("batch_id", "task_id", "trial_id", "turn_index"):
            safe_record.__dict__.setdefault(field, _CONTEXT.get().get(field, "-"))
        safe_record.exc_text = None
        return super().format(safe_record)

    def formatException(
        self, exc_info: tuple[type[BaseException], BaseException, TracebackType | None]
    ) -> str:
        """Include stack locations and exception type, excluding messages and locals."""
        exception_type, _, stack = exc_info
        locations = [
            f'  File "{frame.filename}", line {frame.lineno}, in {frame.name}'
            for frame in traceback.extract_tb(stack)
        ]
        return "\n".join(["Traceback (messages omitted):", *locations, exception_type.__name__])


@contextmanager
def log_context(**fields: str | int) -> Iterator[None]:
    """Bind correlation fields to the current async task and restore on exit."""
    token = _CONTEXT.set({**_CONTEXT.get(), **fields})
    try:
        yield
    finally:
        _CONTEXT.reset(token)


@contextmanager
def evaluation_logging(output: Path, *, debug: bool = False) -> Iterator[Path]:
    """Overwrite output/run.log for this invocation and close it on every exit.

    Only project logs are captured. Existing project handlers and levels are
    restored afterwards. Concurrent processes using the same output may overwrite
    each other's log; callers should use separate outputs for independent runs.
    Directory/file creation failures propagate as OSError before execution starts.
    """
    output.mkdir(parents=True, exist_ok=True)
    path = output / "run.log"
    handler = logging.FileHandler(path, mode="w", encoding="utf-8")
    handler.setFormatter(
        _RuntimeFormatter(
            "%(asctime)sZ %(levelname)s %(name)s "
            "batch=%(batch_id)s task=%(task_id)s trial=%(trial_id)s turn=%(turn_index)s "
            "%(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S",
        )
    )
    console = logging.StreamHandler()
    console.setLevel(logging.DEBUG if debug else logging.ERROR)
    console.setFormatter(handler.formatter)
    previous_handlers = _LOGGER.handlers[:]
    previous_level, previous_propagate = _LOGGER.level, _LOGGER.propagate
    _LOGGER.handlers = [handler, console]
    _LOGGER.setLevel(logging.DEBUG if debug else logging.INFO)
    _LOGGER.propagate = False
    try:
        _LOGGER.info("Evaluation started")
        yield path
    except BaseException:
        _LOGGER.exception("Evaluation interrupted or failed")
        raise
    else:
        _LOGGER.info("Evaluation finished")
    finally:
        _LOGGER.handlers = previous_handlers
        _LOGGER.setLevel(previous_level)
        _LOGGER.propagate = previous_propagate
        handler.close()
        console.close()
