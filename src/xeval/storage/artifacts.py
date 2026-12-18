"""Own local artifact formats, validation, atomic writes and diagnostic reads."""

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from xeval.domain.events import Event, Evidence
from xeval.domain.observations import EvaluationRecord
from xeval.domain.results import AssessmentRecord, ExecutionRecord, TrialResult
from xeval.domain.tasks import LLMGrader, Task
from xeval.domain.templates import EvaluationTemplate, ResolvedTemplate


def create_batch_directory(output: Path, started_at: datetime) -> Path:
    """Create one unique, chronologically sortable UTC batch artifact directory."""
    batch_id = started_at.astimezone(UTC).strftime("%Y%m%dT%H%M%S.%fZ") + "-" + uuid4().hex[:8]
    directory = output / batch_id
    directory.mkdir(parents=True, exist_ok=False)
    return directory


def write_json(path: Path, value: Any) -> None:
    """Atomically replace a JSON document without leaving a partial destination.

    Temporary files are created alongside the destination, flushed and synced
    before replacement. Failure retains the previous destination unchanged.
    """
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".xeval-", delete=False
        ) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def read_json(path: Path) -> Any:
    """Read one JSON document; malformed content and I/O errors propagate."""
    return json.loads(path.read_text(encoding="utf-8"))


def read_json_object(path: Path) -> dict:
    """Read a JSON object; malformed documents and non-object values fail."""
    value = read_json(path)
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return value


def inspect_records(path: Path) -> list[dict]:
    """Read JSONL for inspection, preserving invalid lines and original ordering."""
    records = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            records.append({"line": number, "data": json.loads(line), "raw": line, "error": None})
        except ValueError:
            records.append({"line": number, "data": None, "raw": line, "error": "Invalid JSON"})
    return records


def read_jsonl(path: Path) -> list[dict]:
    """Read JSONL objects strictly; never silently discard damaged evidence."""
    values = []
    for record in inspect_records(path):
        if record["error"] or not isinstance(record["data"], dict):
            raise ValueError(f"Invalid record in {path} at line {record['line']}")
        value = record["data"]
        values.append(value)
    return values


class AssessmentStore:
    """Persist one independent scoring attempt with its exact inputs and audit."""

    def __init__(self, directory: Path) -> None:
        """Bind to an already allocated assessment directory."""
        self.directory = directory

    def prepare(self, configuration: dict, observations: EvaluationRecord) -> None:
        """Save public scoring configuration and the single selected input view."""
        write_json(self.directory / "config.json", {"schema_version": 1, **configuration})
        write_json(
            self.directory / "evaluation_record.json",
            {
                "schema_version": 1,
                **observations.model_dump(mode="json"),
            },
        )

    def append_audit(self, record: dict) -> None:
        """Append a requested or completed model assessment without credentials."""
        with (self.directory / "model_evaluations.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"schema_version": 1, **record}, ensure_ascii=False) + "\n")

    def save(self, assessment: AssessmentRecord) -> None:
        """Atomically commit the completed, cancelled or failed scoring record."""
        write_json(self.directory / "assessment.json", assessment.model_dump(mode="json"))


class ArtifactStore:
    """Read and persist one Trial's execution and independent assessments.

    Only this module knows the authoritative filenames and schema validation.
    Records are decoded directly using the current models. Reading never contacts an Agent.
    """

    def __init__(self, directory: Path) -> None:
        """Bind to an existing Trial directory without creating or changing it."""
        self.directory = directory

    def snapshot(self) -> dict:
        """Read the current-format configuration snapshot for diagnostics."""
        return read_json_object(self.directory / "config.json")

    def files(self) -> tuple[Path, ...]:
        """List known root artifacts and all independently saved assessment files."""
        names = (
            "execution.json",
            "result.json",
            "transcript.json",
            "config.json",
            "evidence.jsonl",
            "events.jsonl",
            "interactions.jsonl",
            "stops.jsonl",
        )
        roots = tuple(self.directory / name for name in names if (self.directory / name).exists())
        return roots + tuple(sorted((self.directory / "assessments").glob("*/*.json*")))

    def save_execution(self, execution: ExecutionRecord) -> None:
        """Commit execution facts before any grading begins."""
        destination = self.directory / "execution.json"
        if destination.exists():
            raise FileExistsError("Execution facts have already been committed")
        write_json(destination, execution.model_dump(mode="json"))

    def execution(self) -> ExecutionRecord:
        """Load current-format execution facts independently of grading."""
        return ExecutionRecord.model_validate(read_json_object(self.directory / "execution.json"))

    def task(self) -> Task:
        """Load the exact task definition captured before execution."""
        snapshot = self.snapshot()
        task = Task.model_validate(snapshot["task"])
        for grader in task.graders:
            if isinstance(grader, LLMGrader):
                template = snapshot["templates"][grader.id]
                definition = EvaluationTemplate.model_validate(template["definition"])
                grader.resolved_template = ResolvedTemplate(
                    definition, template["sha256"], template["source"]
                )
        return task

    def evidence(self) -> list[Evidence]:
        """Load all original frames, validating current-format evidence records."""
        return [
            Evidence.model_validate(value)
            for value in read_jsonl(self.directory / "evidence.jsonl")
        ]

    def events(self) -> list[Event]:
        """Load normalized facts without reconstructing them from a vendor protocol."""
        return [
            Event.model_validate(value) for value in read_jsonl(self.directory / "events.jsonl")
        ]

    def save_result(self, result: TrialResult) -> None:
        """Persist the explicitly selected execution/assessment presentation join."""
        write_json(self.directory / "result.json", result.model_dump(mode="json"))

    def create_assessment(self, identifier: str) -> AssessmentStore:
        """Allocate a new scoring directory, refusing to overwrite earlier attempts."""
        if not identifier or Path(identifier).name != identifier or identifier in {".", ".."}:
            raise ValueError("Assessment identifier must be one path component")
        directory = self.directory / "assessments" / identifier
        directory.mkdir(parents=True, exist_ok=False)
        return AssessmentStore(directory)

    def assessment(self, identifier: str) -> AssessmentRecord:
        """Read one explicitly selected scoring attempt."""
        return AssessmentRecord.model_validate(
            read_json_object(self.directory / "assessments" / identifier / "assessment.json")
        )


def trial_directory(directory: Path, trial: dict) -> Path:
    """Resolve execution artifacts for a live batch or an independent regrade."""
    return directory / (trial["artifact_path"] or trial["trial_id"])
