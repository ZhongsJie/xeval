"""Match typed JSON predicates for both execution policy and scoring."""

from collections.abc import Mapping
from typing import Any

from xeval.domain.rules import Condition, parse_path

_MISSING = object()


def json_equal(left: Any, right: Any) -> bool:
    """Compare JSON values without coercing booleans into numeric values."""
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            json_equal(value, right[key]) for key, value in left.items()
        )
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            json_equal(left_item, right_item)
            for left_item, right_item in zip(left, right, strict=True)
        )
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    return type(left) is type(right) and left == right


def _lookup(data: Any, path: str) -> Any:
    """Resolve object keys or numeric array indices, returning a missing sentinel.

    An absent key, out-of-range index, or traversal through a scalar is missing;
    a present JSON null remains None and is distinct from an absent field.
    """
    for part in parse_path(path):
        if isinstance(data, dict):
            data = data.get(part, _MISSING)
        elif isinstance(data, list) and part.isascii() and part.isdecimal():
            index = int(part)
            data = data[index] if index < len(data) else _MISSING
        else:
            return _MISSING
    return data


def _json_type(value: Any) -> str:
    """Classify JSON values, keeping booleans distinct from numbers."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    return {str: "string", list: "array", dict: "object"}.get(type(value), "unknown")


def _contains(value: Any, wanted: Any) -> bool:
    """Match a substring, strict array member, or object key without coercion."""
    if isinstance(value, str):
        return isinstance(wanted, str) and wanted in value
    if isinstance(value, list):
        return any(json_equal(item, wanted) for item in value)
    if isinstance(value, dict):
        return isinstance(wanted, str) and wanted in value
    return False


def _matches_condition(value: Any, condition: Condition) -> bool:
    """Require every explicitly configured predicate on one field to match.

    Only exists=false accepts the missing sentinel. Boolean switches compare
    their predicate result with the configured switch, without JSON coercion.
    """
    present = value is not _MISSING
    for operation in condition.model_fields_set:
        wanted = getattr(condition, operation)
        if operation == "exists":
            matched = present == wanted
        elif not present:
            matched = False
        elif operation == "equals":
            matched = json_equal(value, wanted)
        elif operation == "type":
            matched = _json_type(value) == wanted
        elif operation == "contains":
            matched = _contains(value, wanted)
        elif operation == "non_null":
            matched = (value is not None) == wanted
        else:
            nonempty = value is not None and not (
                isinstance(value, (str, list, dict)) and len(value) == 0
            )
            matched = nonempty == wanted
        if not matched:
            return False
    return True


def matches_fields(data: Any, rules: Mapping[str, Condition]) -> bool:
    """Return whether one original JSON value meets every field predicate.

    Missing fields only satisfy an explicit exists=false condition. Fields from
    different records are never combined. Invalid paths raise ValueError.
    """
    return all(_matches_condition(_lookup(data, path), rule) for path, rule in rules.items())
