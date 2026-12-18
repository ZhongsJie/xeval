"""Aggregate normalized terminal token usage with explicit reporting coverage."""

from collections.abc import Sequence

from xeval.domain.events import Event, TokenUsage

_FIELDS = tuple(field for field in TokenUsage.model_fields if field != "evidence_ids")


def usage_from_events(events: Sequence[Event], attempted_turns: int | None = None) -> TokenUsage:
    """Sum final per-turn usage, keeping incomplete field coverage unknown.

    Unindexed event sequences use only the last terminal snapshot. Indexed turns
    each contribute their final terminal usage once. Missing usage or an attempted
    turn without a terminal leaves totals unknown rather than reporting a subtotal.
    """
    terminals = {}
    for event in events:
        if event.kind == "end":
            terminals[event.turn_index] = event.token_usage or TokenUsage()
    if not terminals:
        return TokenUsage()
    usages = list(terminals.values())
    evidence_ids = list(
        dict.fromkeys(identifier for usage in usages for identifier in usage.evidence_ids)
    )
    if attempted_turns is not None and len(terminals) != attempted_turns:
        return TokenUsage(evidence_ids=evidence_ids)
    counts = {}
    for field in _FIELDS:
        values = [getattr(usage, field) for usage in usages]
        counts[field] = sum(values) if all(value is not None for value in values) else None
    return TokenUsage(**counts, evidence_ids=evidence_ids)


def aggregate_usage(trials: Sequence[dict]) -> dict:
    """Sum known counts and retain per-field coverage so partial sums stay explicit."""
    usage = [trial.get("token_usage") or {} for trial in trials]
    counts = {}
    coverage = {}
    for field in _FIELDS:
        values = [
            item[field] for item in usage if type(item.get(field)) is int and item[field] >= 0
        ]
        counts[field] = sum(values) if values else None
        coverage[field] = len(values)
    return {
        **counts,
        "coverage": coverage,
        "trial_count": len(trials),
        "reported_trials": sum(
            any(item.get(field) is not None for field in _FIELDS) for item in usage
        ),
    }
