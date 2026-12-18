"""Decode SSE frames without rewriting their original text or line endings."""

import re
from collections.abc import AsyncIterable, AsyncIterator

_NEWLINE = re.compile(r"\r\n|\r|\n")


async def frames(chunks: AsyncIterable[str]) -> AsyncIterator[str]:
    """Yield complete raw frames, then any incomplete tail at EOF.

    The terminator is included. CR at a chunk boundary is buffered so CRLF is
    never mistaken for two line endings. A transport failure yields its buffered
    tail before re-raising; cancellation and generator closure do not yield.
    """
    buffer = ""
    try:
        async for chunk in chunks:
            buffer += chunk
            while True:
                line_start = 0
                boundary = None
                for match in _NEWLINE.finditer(buffer):
                    if match.end() == len(buffer) and match.group() == "\r":
                        break
                    if match.start() == line_start:
                        boundary = match.end()
                        break
                    line_start = match.end()
                if boundary is None:
                    break
                yield buffer[:boundary]
                buffer = buffer[boundary:]
    except Exception:
        # Preserve received text on transport failures, but never yield on close.
        if buffer:
            yield buffer
        raise
    if buffer:
        yield buffer


def data_text(raw: str) -> str | None:
    """Return joined SSE data lines, or None for comments/control-only frames."""
    values = []
    for line in raw.splitlines():
        if line == "data":
            values.append("")
        elif line.startswith("data:"):
            value = line[5:]
            values.append(value[1:] if value.startswith(" ") else value)
    return "\n".join(values) if values else None
