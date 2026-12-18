"""Project canonical execution events into provider-independent evaluation records."""

from collections.abc import Sequence

from xeval.domain.events import Event
from xeval.domain.observations import (
    EvaluationRecord,
    ExecutionCoverage,
    ExecutionMetadata,
    ObservedStep,
)
from xeval.domain.tasks import Task
from xeval.evaluation.output import observed_output


def build_evaluation_record(
    task: Task, events: Sequence[Event], metadata: ExecutionMetadata
) -> EvaluationRecord:
    """Select public canonical fields without consulting Event.data or raw evidence.

    Tool business arguments/results remain JSON values, but transport envelopes,
    credentials and hidden reasoning are never selected. Root user/system messages
    are excluded; delegated user messages retain their role and parent linkage.
    Delta fragments are excluded; an incomplete stream cannot invent a snapshot.
    Only explicit root plan snapshots establish the Trial's observed plan.
    Conversation input lists configured prompts, while transcript turn indices
    and coverage distinguish attempted turns from inputs never submitted.
    """
    transcript = []
    plan = []
    for event in events:
        if event.message_format == "delta":
            continue
        if event.kind == "end" or (
            event.kind == "message"
            and event.message_role != "assistant"
            and not (event.scope == "subagent" and event.message_role == "user")
        ):
            continue
        if event.kind == "plan" and event.scope == "root":
            plan = event.plan_steps.copy()
        transcript.append(
            ObservedStep(**{field: getattr(event, field) for field in ObservedStep.model_fields})
        )
    return EvaluationRecord(
        input=task.input.text,
        output=observed_output(
            [event.model_dump(mode="json") for event in events if event.message_format != "delta"],
            turn_index=metadata.get("attempted_turns") or None,
        ),
        transcript=transcript,
        steps=[step for step in transcript if step.kind not in {"message", "reasoning"}],
        plan=plan,
        execution=ExecutionCoverage(
            **{
                field: metadata[field]
                for field in ExecutionCoverage.model_fields
                if field in metadata
            }
        ),
    )
