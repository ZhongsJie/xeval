"""Reject ambiguous control facts before they enter execution policy."""

import pytest
from pydantic import ValidationError

from xeval.domain.events import Event


@pytest.mark.parametrize(
    "facts",
    [
        {"kind": "end"},
        {"kind": "message", "terminal_status": "completed"},
        {"kind": "interaction"},
    ],
)
def test_control_events_require_canonical_facts(facts):
    with pytest.raises(ValidationError):
        Event(evidence_id="frame", **facts)
