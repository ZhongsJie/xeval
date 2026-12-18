"""Verify execution, assessment and presentation can vary independently."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from pydantic import SecretStr

from xeval.adapters.base import SessionContext, SubmissionReceipt
from xeval.application.batch import run_batch
from xeval.application.service import run_evaluation
from xeval.config.agent import ConnectionConfig
from xeval.config.loading import load_tasks
from xeval.domain.events import Event, Evidence, TokenUsage
from xeval.domain.results import Grade
from xeval.domain.tasks import BatchOptions, Task
from xeval.evaluation.assessment import assess_execution
from xeval.evaluation.model_client import ModelAssessment, ModelEvaluationVerdict
from xeval.evaluation.runners import GradingContext
from xeval.execution.lifecycle import capture_trial
from xeval.storage.artifacts import ArtifactStore, read_json


class CanonicalAgent:
    """Expose a protocol with no x-agent field names or terminal envelopes."""

    def __init__(self, interactive: bool = False) -> None:
        """Select an optional question before the final response."""
        self.interactive = interactive
        self.responses = []
        self.submissions = []

    async def open_session(self) -> SessionContext:
        """Allocate a known fixture identity."""
        return SessionContext(session_id="canonical-session")

    async def submit(self, context: SessionContext, prompt: str) -> SubmissionReceipt:
        """Accept one input using only the explicit context contract."""
        self.submissions.append(prompt)
        return SubmissionReceipt(session_id=context.session_id)

    async def stream(self, session: str) -> AsyncIterator[Evidence]:
        """Emit opaque original records; execution cannot interpret vendor fields."""
        for identifier in (["question"] if self.interactive else []) + ["answer", "terminal"]:
            yield Evidence(id=identifier, raw="opaque:" + identifier)

    def normalize(self, evidence: Evidence, session: str) -> list[Event]:
        """Provide complete canonical control facts independently of raw data."""
        if evidence.id == "question":
            return [
                Event(
                    kind="interaction",
                    evidence_id=evidence.id,
                    interaction_id="question-1",
                    interaction_type="confirm",
                    input={"questions": [{"text": "Choose environment"}]},
                )
            ]
        if evidence.id == "terminal":
            return [Event(kind="end", evidence_id=evidence.id, terminal_status="completed")]
        return [Event(kind="message", evidence_id=evidence.id, output="Observed answer")]

    async def respond(self, session: str, request: Event, response: dict) -> None:
        """Accept canonical requests without exposing vendor correlation to execution."""
        assert request.interaction_id == "question-1"
        assert request.data == {}
        self.responses.append(response)

    async def stop(self, session: str) -> None:
        """Accept fixture cleanup without external effects."""

    async def aclose(self) -> None:
        """Release the fixture without external resources."""


def connection() -> ConnectionConfig:
    """Return explicit test-only connection settings with no actual transport."""
    return ConnectionConfig(base_url="http://unused.test", token=SecretStr("not-used"))


def task() -> Task:
    """Define a deterministic requirement over the captured public answer."""
    return Task(
        id="architecture",
        input={"turns": [{"prompt": "Question"}]},
        graders=[
            {
                "id": "answer",
                "type": "code",
                "assertions": [{"kind": "text", "config": {"contains": "Observed answer"}}],
            }
        ],
    )


async def test_capture_and_offline_reassessment_preserve_execution_bytes(tmp_path, monkeypatch):
    execution = await capture_trial(task(), 1, CanonicalAgent(), connection(), tmp_path)
    directory = tmp_path / execution.trial_id
    assert not (directory / "result.json").exists()
    original = {
        name: (directory / name).read_bytes()
        for name in (
            "execution.json",
            "transcript.json",
            "evidence.jsonl",
            "events.jsonl",
            "config.json",
        )
    }

    def forbidden(*args, **kwargs):
        """Reject any attempt to acquire HTTP resources during deterministic scoring."""
        raise AssertionError("Offline scoring must not acquire a client")

    monkeypatch.setattr("httpx.AsyncClient", forbidden)
    first = await assess_execution(directory)
    revised = task()
    revised.graders[0].assertions[0].config.contains = "Missing answer"
    second = await assess_execution(directory, task=revised)
    assert first.evaluation_status == "passed" and second.evaluation_status == "failed"
    assert first.assessment_id != second.assessment_id
    assert first.grader_fingerprint != second.grader_fingerprint
    assert first.execution_fingerprint == second.execution_fingerprint
    assert ArtifactStore(directory).assessment(first.assessment_id) == first
    assert all((directory / name).read_bytes() == content for name, content in original.items())
    revised.input.turns[0].prompt = "Different experiment"
    with pytest.raises(ValueError, match="graders only"):
        await assess_execution(directory, task=revised)


async def test_protocol_control_uses_canonical_interaction_and_terminal_fields(tmp_path):
    selected = task()
    selected.interactions = Task.model_validate(
        {
            **selected.model_dump(),
            "interactions": [
                {
                    "event_type": "confirm",
                    "where": {"input.questions.0.text": {"equals": "Choose environment"}},
                    "response": {"answer": "staging"},
                }
            ],
        }
    ).interactions
    agent = CanonicalAgent(interactive=True)
    summary = await run_batch([selected], BatchOptions(), connection(), tmp_path, lambda _: agent)
    assert summary["passed"] == 1
    assert agent.responses == [{"answer": "staging"}]
    assert "report_html" not in summary


async def test_grader_bug_cannot_erase_completed_execution(tmp_path, monkeypatch):
    execution = await capture_trial(task(), 1, CanonicalAgent(), connection(), tmp_path)
    directory = tmp_path / execution.trial_id
    before = (directory / "execution.json").read_bytes()

    def broken(*args, **kwargs):
        """Simulate an implementation bug rather than a missing observation."""
        raise RuntimeError("private diagnostic")

    monkeypatch.setattr("xeval.evaluation.runners.evaluate", broken)
    with pytest.raises(RuntimeError):
        await assess_execution(directory)
    assessment = read_json(next(directory.glob("assessments/*/assessment.json")))
    assert assessment["status"] == "error"
    assert "private diagnostic" not in assessment["error"]
    assert (directory / "execution.json").read_bytes() == before
    assert (directory / "transcript.json").exists()


async def test_model_template_snapshot_survives_source_deletion(tmp_path):
    package = tmp_path / "task"
    package.mkdir()
    (package / "task.yaml").write_text(
        "id: snapshot\ninput:\n  turns:\n    - prompt: Question\ngraders:\n"
        "  - id: quality\n    type: llm\n    evaluator: Custom\n    template: rubric.yaml\n"
    )
    rubric = package / "rubric.yaml"
    rubric.write_text(
        'name: Quality\nversion: "1"\ndescription: Quality check.\n'
        'required: [output]\ncriteria: Check the answer.\nprompt: "{{output}} {{criteria}}"\n'
    )
    selected = load_tasks(package)[0]
    execution = await capture_trial(
        selected, 1, CanonicalAgent(), connection(), tmp_path / "results"
    )
    rubric.unlink()

    class Model:
        """Return a known verdict while checking the frozen template is rendered."""

        def snapshot(self) -> dict:
            """Identify the deterministic grading fixture."""
            return {"model": "fixture"}

        async def assess(self, request) -> ModelAssessment:
            """Verify exact captured criteria without reopening the source file."""
            assert "Check the answer." in request.user_prompt
            return ModelAssessment(
                ModelEvaluationVerdict(status="scored", score=1.0, reason="Verified"),
                "original",
                TokenUsage(),
                "fixture",
                0,
            )

    assessment = await assess_execution(tmp_path / "results" / execution.trial_id, Model())
    assert assessment.evaluation_status == "passed"


async def test_evaluation_persists_data_without_generating_html(tmp_path):
    summary = await run_evaluation(
        [task()], BatchOptions(), connection(), tmp_path, lambda _: CanonicalAgent()
    )
    assert summary["passed"] == 1
    assert "report_error" not in summary
    assert not list(tmp_path.rglob("*.html"))
    assert read_json(Path(summary["directory"]) / "summary.json")["passed"] == 1
    directory = Path(summary["directory"]) / summary["trials"][0]["trial_id"]
    assert ArtifactStore(directory).execution().execution_status == "completed"


async def test_new_runner_uses_same_assessment_contract_and_records_version(tmp_path):
    class ReferenceRunner:
        """Replace the code implementation through the actual grader interface."""

        version = "reference-v2"

        async def run(self, definition, context: GradingContext) -> Grade:
            """Return a dimension result using public observations only."""
            assert context.record.output == "Observed answer"
            assert context.outcome.status == "unknown"
            return Grade(grader_id=definition.id, status="passed", score=1.0)

    execution = await capture_trial(task(), 1, CanonicalAgent(), connection(), tmp_path)
    result = await assess_execution(
        tmp_path / execution.trial_id, runners={"code": ReferenceRunner()}
    )
    assert result.grades[0].grader_version == "reference-v2"
    assert result.evaluation_status == "passed"


async def test_evidence_write_failure_stops_remote_without_fabricating_result(
    tmp_path, monkeypatch
):
    from xeval.storage.evidence import ArtifactWriteError, EvidenceWriter

    agent = CanonicalAgent()
    stopped = []

    async def stop(session: str) -> None:
        """Track cleanup even though evidence persistence failed."""
        stopped.append(session)

    def broken(*args, **kwargs):
        """Simulate an identified filesystem failure while appending evidence."""
        raise ArtifactWriteError("disk full")

    agent.stop = stop
    monkeypatch.setattr(EvidenceWriter, "append_evidence", broken)
    with pytest.raises(ArtifactWriteError):
        await capture_trial(task(), 1, agent, connection(), tmp_path)
    assert stopped == ["canonical-session"]
    assert not list(tmp_path.rglob("execution.json"))
    assert not list(tmp_path.rglob("result.json"))
