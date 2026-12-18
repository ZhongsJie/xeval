"""Serialize small TOML test fixtures without a runtime writer dependency."""

import json

from pydantic import JsonValue


def toml_text(document: dict[str, JsonValue]) -> str:
    """Encode fixture tables and JSON-like scalar values as valid TOML."""
    return (
        "\n".join(json.dumps(key) + " = " + _toml_literal(value) for key, value in document.items())
        + "\n"
    )


def _toml_literal(item: JsonValue) -> str:
    """Encode nested fixture data with inline tables and quoted keys."""
    if isinstance(item, dict):
        return (
            "{ "
            + ", ".join(
                json.dumps(key) + " = " + _toml_literal(value) for key, value in item.items()
            )
            + " }"
        )
    if isinstance(item, list):
        return "[" + ", ".join(_toml_literal(v) for v in item) + "]"
    return json.dumps(item, ensure_ascii=False)
