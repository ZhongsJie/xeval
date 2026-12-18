"""Assemble the final observed response independently of report rendering."""

import json
from collections.abc import Sequence


def observed_output(events: Sequence[dict], turn_index: int | None = None) -> str:
    """Assemble final response snapshots/deltas, excluding tool and reasoning data.

    Root tool calls clear the prior response. Only root assistant messages are
    used; child activity cannot replace or clear the parent's response. No final
    business-state claim or missing response is inferred. Indexed conversations
    select only the last observed turn unless an attempted turn is specified.
    """
    if turn_index is None:
        turn_index = max((event.get("turn_index") or 0 for event in events), default=0) or None
    text = ""
    new_segment = False
    for event in events:
        if turn_index is not None and event.get("turn_index") != turn_index:
            continue
        if event.get("scope", "root") != "root" or event.get("parent_call_id"):
            continue
        if event.get("kind") == "tool_call":
            new_segment = True
            text = ""
            continue
        if event.get("kind") != "message" or event.get("message_role", "assistant") != "assistant":
            continue
        output = event.get("output")
        if output is None:
            continue
        content = (
            output if isinstance(output, str) else json.dumps(output, ensure_ascii=False, indent=2)
        )
        if event.get("message_format") == "delta":
            text = content if new_segment else text + content
        else:
            text = content
        new_segment = False
    return text
