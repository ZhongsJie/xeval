"""Check assertion score denominators without changing verdict semantics."""

import pytest

from tests.grading_helpers import grade_task
from xeval.domain.events import Event, Evidence
from xeval.domain.tasks import Task


@pytest.mark.parametrize(
    "texts,complete,expected_score,expected_status",
    [
        (["observed"], True, 1.0, "passed"),
        (["missing"], True, 0.0, "failed"),
        (["observed", "missing"], True, 0.5, "failed"),
        (["observed", "missing", "another"], True, 1 / 3, "failed"),
        (["observed", "missing"], False, 0.5, "indeterminate"),
        (["missing", "another"], False, 0.0, "indeterminate"),
    ],
)
async def test_code_score_counts_every_assertion(texts, complete, expected_score, expected_status):
    task = Task(
        id="score",
        input={"turns": [{"prompt": "hello"}]},
        graders=[
            {
                "type": "code",
                "id": "behavior",
                "assertions": [{"kind": "text", "config": {"contains": text}} for text in texts],
            }
        ],
    )
    grades, cancelled = await grade_task(
        task,
        [Evidence(id="one", raw="original")],
        [Event(kind="message", evidence_id="one", output="observed")],
        complete,
        {"status": "completed" if complete else "error"},
        None,
        lambda _: None,
    )
    assert not cancelled
    grade = grades[0]
    assert grade.score == pytest.approx(expected_score)
    assert grade.status == expected_status
    assert len(grade.assertions) == len(texts)
    assert grade.model_dump(mode="json")["score"] == pytest.approx(expected_score)


async def test_code_graders_score_their_own_assertions_independently():
    task = Task(
        id="separate",
        input={"turns": [{"prompt": "hello"}]},
        graders=[
            {
                "type": "code",
                "id": "first",
                "assertions": [{"kind": "text", "config": {"contains": "observed"}}],
            },
            {
                "type": "code",
                "id": "second",
                "assertions": [
                    {"kind": "text", "config": {"contains": "observed"}},
                    {"kind": "text", "config": {"contains": "missing"}},
                ],
            },
        ],
    )
    grades, _ = await grade_task(
        task,
        [],
        [Event(kind="message", evidence_id="one", output="observed")],
        True,
        {"status": "completed"},
        None,
        lambda _: None,
    )
    assert [(grade.grader_id, grade.score) for grade in grades] == [("first", 1.0), ("second", 0.5)]


async def test_evidence_only_task_does_not_invent_an_empty_grader_score():
    task = Task(id="capture", input={"turns": [{"prompt": "hello"}]})
    grades, cancelled = await grade_task(
        task,
        [],
        [],
        True,
        {"status": "completed"},
        None,
        lambda _: None,
    )
    assert grades == [] and not cancelled
