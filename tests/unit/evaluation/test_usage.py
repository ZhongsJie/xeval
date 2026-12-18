from pydantic import SecretStr

from xeval.adapters.xagent import XAgentAdapter
from xeval.config.agent import ConnectionConfig
from xeval.domain.events import Event, TokenUsage
from xeval.evaluation.usage import aggregate_usage, usage_from_events


def test_only_final_usage_is_counted_and_subsets_are_not_added_twice():
    events = [
        Event(kind="message", evidence_id="chat", token_usage=TokenUsage(total_tokens=120)),
        Event(
            terminal_status="completed",
            kind="end",
            evidence_id="end",
            token_usage=TokenUsage(
                input_tokens=100,
                output_tokens=20,
                total_tokens=120,
                cache_read_input_tokens=80,
                reasoning_output_tokens=5,
                evidence_ids=["end"],
            ),
        ),
    ]
    usage = usage_from_events(events)
    assert usage.total_tokens == 120
    assert usage.evidence_ids == ["end"]
    result = aggregate_usage([{"token_usage": usage.model_dump()}, {}])
    assert result["total_tokens"] == 120
    assert result["coverage"]["total_tokens"] == 1
    assert result["reported_trials"] == 1
    assert result["trial_count"] == 2


def test_missing_usage_is_unknown_but_reported_zero_is_preserved():
    assert usage_from_events([]).total_tokens is None
    result = aggregate_usage([{}, {"token_usage": {"total_tokens": 0}}])
    assert result["total_tokens"] == 0
    assert result["input_tokens"] is None
    assert result["coverage"]["total_tokens"] == 1


def test_multiple_turns_sum_terminal_usage_with_per_field_coverage():
    events = [
        Event(
            terminal_status="completed",
            kind="end",
            evidence_id="first",
            turn_index=1,
            token_usage=TokenUsage(total_tokens=10, input_tokens=8, evidence_ids=["first"]),
        ),
        Event(
            terminal_status="completed",
            kind="end",
            evidence_id="second",
            turn_index=2,
            token_usage=TokenUsage(total_tokens=0, evidence_ids=["second"]),
        ),
    ]
    usage = usage_from_events(events, attempted_turns=2)
    assert usage.total_tokens == 10
    assert usage.input_tokens is None
    assert usage.evidence_ids == ["first", "second"]
    assert usage_from_events(events, attempted_turns=3).total_tokens is None
    events.append(Event(terminal_status="completed", kind="end", evidence_id="third", turn_index=3))
    assert usage_from_events(events, attempted_turns=3).total_tokens is None


def test_adapter_normalizes_terminal_usage_and_deduplicates_without_estimation():
    config = ConnectionConfig(base_url="http://agent.test", token=SecretStr("token"))
    import asyncio

    adapter = XAgentAdapter(config)
    try:
        record = adapter._parse(
            'data: {"type":"end","eventId":"end","usage":'
            '{"input_tokens":10,"output_tokens":2,"cache_read_input_tokens":8,'
            '"reasoning_output_tokens":true}}\n\n'
        )
        events = adapter.normalize(record, "s")
        usage = usage_from_events(events)
        assert usage.total_tokens == 12
        assert usage.reasoning_output_tokens is None
        assert usage.cache_read_input_tokens == 8
        assert adapter.normalize(record, "s") == []
    finally:
        asyncio.run(adapter.aclose())
