"""Generate real saved batches with controlled local outcomes and usage."""

from collections import Counter
from pathlib import Path

from tests.integration.test_architecture import CanonicalAgent, connection, task
from tests.unit.evaluation.test_experiments import identity
from xeval.adapters.base import SessionContext, SubmissionReceipt
from xeval.application.service import run_evaluation
from xeval.domain.events import Event, Evidence, TokenUsage
from xeval.domain.tasks import BatchOptions
from xeval.evaluation.policy import trial_passed
from xeval.storage.artifacts import write_json


class ScenarioAgent(CanonicalAgent):
    """Replay one configured success/failure per sequential Trial without HTTP."""

    def __init__(self, outcomes: list[bool], tokens: int | None) -> None:
        """Bind the finite scenario and explicit terminal usage."""
        super().__init__()
        self.outcomes = iter(outcomes)
        self.tokens = tokens
        self.passing = True

    async def submit(self, context: SessionContext, prompt: str) -> SubmissionReceipt:
        """Advance exactly once for each newly submitted fixture Trial."""
        self.passing = next(self.outcomes)
        return await super().submit(context, prompt)

    def normalize(self, evidence: Evidence, session: str) -> list[Event]:
        """Expose normalized answers and known or missing terminal usage."""
        if evidence.id == "terminal":
            return [
                Event(
                    kind="end",
                    evidence_id=evidence.id,
                    terminal_status="completed",
                    token_usage=TokenUsage(total_tokens=self.tokens),
                )
            ]
        return [
            Event(
                kind="message",
                evidence_id=evidence.id,
                output="Observed answer" if self.passing else "Different answer",
            )
        ]


async def saved_batch(
    root: Path,
    outcomes: list[bool],
    *,
    tokens: int | None = 10,
    members: int = 1,
    target_version: str = "agent-v1",
) -> dict:
    """Execute a controlled batch using the real capture/scoring/persistence path."""
    tasks = []
    for index in range(members):
        selected = task()
        selected.id = f"task-{index + 1}"
        tasks.append(selected)
    return await run_evaluation(
        tasks,
        BatchOptions(repeat=len(outcomes) // members),
        connection(),
        root,
        lambda _: ScenarioAgent(outcomes, tokens),
        experiment=identity(target_version=target_version),
    )


def rewrite_summary(summary: dict) -> Path:
    """Recompute public counts after explicitly damaging a fixture's sample set."""
    summary["started"] = len(summary["trials"])
    summary["passed"] = sum(trial_passed(trial) for trial in summary["trials"])
    summary["pass_rate"] = summary["passed"] / summary["started"] if summary["started"] else None
    for field in ("execution", "assessment", "evaluation"):
        summary[field] = dict(Counter(trial[f"{field}_status"] for trial in summary["trials"]))
    path = Path(summary["directory"]) / "summary.json"
    write_json(path, summary)
    return path
