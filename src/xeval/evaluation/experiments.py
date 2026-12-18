"""Compute stable experiment identities and controlled-comparison eligibility."""

from collections.abc import Sequence

from xeval.domain.experiments import Comparability, ExperimentIdentity, ExperimentManifest
from xeval.domain.identity import content_fingerprint
from xeval.domain.suites import SuiteDefinition
from xeval.domain.tasks import LLMGrader, Task
from xeval.evaluation.policy import POLICY_VERSION
from xeval.evaluation.runners import CodeGraderRunner, ModelGraderRunner
from xeval.evaluation.template_engine import resolve_template


def grader_definitions(task: Task) -> list[dict]:
    """Snapshot resolved rubric contents alongside their grading configuration."""
    definitions = []
    for grader in task.graders:
        definition = grader.model_dump(mode="json")
        if isinstance(grader, LLMGrader):
            template = resolve_template(grader).snapshot()
            definition["resolved_template"] = {
                "sha256": template["sha256"],
                "definition": template["definition"],
            }
        definitions.append(definition)
    return definitions


def experiment_manifest(
    tasks: Sequence[Task],
    connection: dict,
    identity: ExperimentIdentity,
    model: dict | None,
    repeat: int,
    concurrency: int,
    *,
    suite: SuiteDefinition | None = None,
) -> ExperimentManifest:
    """Hash credential-free definitions; never infer versions from an endpoint."""
    if suite is not None and {member.id for member in suite.tasks} != {task.id for task in tasks}:
        raise ValueError("Resolved Tasks do not match declared Suite membership")
    scoring = {task.id: grader_definitions(task) for task in tasks}
    fingerprints = {
        task.id: content_fingerprint(
            {"task": task.model_dump(mode="json", exclude={"tags"}), "graders": scoring[task.id]}
        )
        for task in tasks
    }
    uses_model = any(grader.type == "llm" for task in tasks for grader in task.graders)
    return ExperimentManifest(
        fingerprint_version="explicit-predicates-v1",
        suite=suite,
        identity=identity,
        task_fingerprints=fingerprints,
        suite_fingerprint=content_fingerprint(fingerprints),
        connection_fingerprint=content_fingerprint(connection),
        target_fingerprint=content_fingerprint(
            {"version": identity.target_version, "connection": connection}
        )
        if identity.target_version is not None
        else None,
        tools_fingerprint=content_fingerprint(identity.tool_definitions)
        if identity.tool_definitions is not None
        else None,
        policy_version=POLICY_VERSION,
        scoring_fingerprint=content_fingerprint(
            {
                "graders": scoring,
                "runners": {"code": CodeGraderRunner.version, "llm": ModelGraderRunner.version},
                "model": model if uses_model else None,
            }
        ),
        concurrency=concurrency,
        repeat=repeat,
    )


def compare_experiments(
    baseline: ExperimentManifest, candidate: ExperimentManifest, variable: str | None = None
) -> Comparability:
    """Check controlled conditions, allowing one explicitly named target variable.

    Missing identities are unknown even when endpoints happen to match. Known
    mismatches take precedence. Repeat counts are recorded sample sizes, while
    concurrency is a controlled condition. No statistical improvement is inferred.
    """
    allowed = {"target_version", "tools_version"}
    if variable is not None and variable not in allowed:
        raise ValueError("Comparison variable must be target_version or tools_version")
    differences, unknown = [], []
    if baseline.fingerprint_version is None or candidate.fingerprint_version is None:
        unknown.append("fingerprint_version")
    elif baseline.fingerprint_version != candidate.fingerprint_version:
        differences.append("fingerprint_version")
    if (baseline.suite is None) != (candidate.suite is None):
        unknown.append("suite")
    elif baseline.suite is not None and candidate.suite is not None:
        for field in ("id", "version", "purpose"):
            if getattr(baseline.suite, field) != getattr(candidate.suite, field):
                differences.append(f"suite.{field}")
    for field in (
        "task_fingerprints",
        "suite_fingerprint",
        "connection_fingerprint",
        "policy_version",
        "scoring_fingerprint",
        "concurrency",
    ):
        if getattr(baseline, field) != getattr(candidate, field):
            differences.append(field)
    for field in ExperimentIdentity.model_fields:
        left, right = getattr(baseline.identity, field), getattr(candidate.identity, field)
        if left is None or right is None:
            unknown.append(field)
        elif (
            left != right
            and field != variable
            and not (field == "tool_definitions" and variable == "tools_version")
        ):
            differences.append(field)
    status = "not_comparable" if differences else "unknown" if unknown else "comparable"
    return Comparability(status=status, variable=variable, differences=differences, unknown=unknown)
