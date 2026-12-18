"""Schedule a bounded worker pool and coordinate cancellation across Trials."""

import asyncio
from collections.abc import Iterator
from pathlib import Path

from xeval.adapters.base import AgentAdapter
from xeval.application.trial import execute_trial
from xeval.application.types import ProgressCallback
from xeval.config.agent import ConnectionConfig
from xeval.domain.results import TrialResult
from xeval.domain.tasks import BatchOptions, Task
from xeval.evaluation.model_client import EvaluationModel


async def schedule_trials(
    tasks: list[Task],
    options: BatchOptions,
    adapter: AgentAdapter,
    config: ConnectionConfig,
    directory: Path,
    on_progress: ProgressCallback | None,
    evaluation_model: EvaluationModel | None = None,
) -> list[TrialResult]:
    """Execute a bounded worker pool, cancelling active peers after batch cancellation.

    Only workers are scheduled, not every pending Trial. Job allocation has no await
    so workers cannot claim the same job. Results retain task/repetition order.
    """

    def iter_jobs() -> Iterator[tuple[int, tuple[Task, int]]]:
        """Yield jobs lazily in stable task/repetition order without shared awaits."""
        index = 0
        for task in tasks:
            for iteration in range(1, options.repeat + 1):
                yield index, (task, iteration)
                index += 1

    jobs = iter_jobs()
    results: dict[int, TrialResult] = {}
    stopping = asyncio.Event()
    workers: list[asyncio.Task[None]] = []

    def cancel_peers() -> None:
        """Prevent new jobs and signal cancellation to all other active workers."""
        stopping.set()
        for worker_task in workers:
            if worker_task is not asyncio.current_task() and not worker_task.done():
                worker_task.cancel()

    async def worker() -> None:
        """Claim jobs until exhausted, preserving each started Trial on cancellation."""
        while not stopping.is_set():
            job = next(jobs, None)
            if job is None:
                return
            index, (task, iteration) = job
            if on_progress is not None:
                on_progress(task, iteration, None)
            result = await execute_trial(
                task,
                iteration,
                adapter,
                config,
                directory,
                evaluation_model=evaluation_model,
                grade=options.grade,
            )
            results[index] = result
            if on_progress is not None:
                on_progress(task, iteration, result)
            if result.execution_status == "cancelled" or result.assessment_status == "cancelled":
                cancel_peers()
                return

    workers = [
        asyncio.create_task(worker())
        for _ in range(min(options.concurrency, len(tasks) * options.repeat))
    ]
    try:
        await asyncio.gather(*workers)
    except asyncio.CancelledError:
        cancel_peers()
        await asyncio.gather(*workers, return_exceptions=True)
    except BaseException:
        cancel_peers()
        await asyncio.gather(*workers, return_exceptions=True)
        raise
    return [results[index] for index in sorted(results)]
