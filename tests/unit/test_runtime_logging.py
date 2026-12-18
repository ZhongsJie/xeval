import asyncio
import logging

import pytest

from xeval.runtime_logging import evaluation_logging, log_context


def test_log_creation_failure_preserves_logger_state(tmp_path):
    logger = logging.getLogger("xeval")
    previous = logger.handlers[:], logger.level, logger.propagate
    output = tmp_path / "not-a-directory"
    output.write_text("existing file")
    with pytest.raises(OSError):
        with evaluation_logging(output):
            pytest.fail("Execution must not start without its requested log")
    assert output.read_text() == "existing file"
    assert (logger.handlers, logger.level, logger.propagate) == previous


def test_log_overwrites_closes_and_restores_logger_even_after_failure(tmp_path):
    logger = logging.getLogger("xeval")
    previous = logger.handlers[:], logger.level, logger.propagate
    with pytest.raises(ValueError):
        with evaluation_logging(tmp_path):
            handler = logger.handlers[0]
            logging.getLogger("xeval.test").info("First invocation")
            raise ValueError("private-token raw-business-secret")
    assert handler.stream is None
    assert (logger.handlers, logger.level, logger.propagate) == previous
    first = (tmp_path / "run.log").read_text()
    assert "ValueError" in first and "Traceback" in first
    assert "private-token" not in first and "raw-business-secret" not in first
    with evaluation_logging(tmp_path):
        logging.getLogger("xeval.test").info("Second invocation")
    second = (tmp_path / "run.log").read_text()
    assert "First invocation" not in second
    assert second.count("Second invocation") == 1
    assert "Evaluation finished" in second
    assert (logger.handlers, logger.level, logger.propagate) == previous


@pytest.mark.asyncio
async def test_concurrent_trial_context_is_isolated_and_restored(tmp_path):
    logger = logging.getLogger("xeval.test")

    async def trial(identifier):
        """Interleave worker logs so an ordinary global context would mix IDs."""
        with log_context(task_id=identifier, trial_id=identifier):
            await asyncio.sleep(0)
            logger.info("Worker %s", identifier)

    with evaluation_logging(tmp_path):
        with log_context(batch_id="batch-one"):
            await asyncio.gather(trial("alpha"), trial("beta"))
        logger.info("Outside workers")
    lines = (tmp_path / "run.log").read_text().splitlines()
    for identifier in ("alpha", "beta"):
        line = next(line for line in lines if f"Worker {identifier}" in line)
        assert f"batch=batch-one task={identifier} trial={identifier}" in line
    assert "batch=- task=- trial=-" in next(line for line in lines if "Outside workers" in line)


@pytest.mark.asyncio
async def test_cancellation_closes_handler_and_omits_exception_message(tmp_path):
    with pytest.raises(asyncio.CancelledError):
        with evaluation_logging(tmp_path):
            handler = logging.getLogger("xeval").handlers[0]
            raise asyncio.CancelledError("secret-cancel-reason")
    assert handler.stream is None
    log = (tmp_path / "run.log").read_text()
    assert "CancelledError" in log
    assert "secret-cancel-reason" not in log
