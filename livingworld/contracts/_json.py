"""JSON guard and small typed readers shared by every contract type.

Stdlib only. Everything a contract writes goes through :func:`ensure_json_safe`, so a numpy
scalar, a set, a tuple, a non-string key or a NaN fails loudly with the path of the bad field
instead of producing JSON that a viewer cannot read.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from typing import Any

#: Any value that survives a JSON round trip unchanged.
type JSONValue = bool | int | float | str | list[JSONValue] | dict[str, JSONValue] | None

#: Largest integer that every JSON reader (including JavaScript) represents exactly.
MAX_SAFE_INT = 2**53 - 1


class ContractError(ValueError):
    """Raised when data does not match a contract. The message starts with the field path."""


def ensure_json_safe(value: Any, path: str = "$") -> None:
    """Raise ContractError unless ``value`` is plain JSON data.

    Exact builtin types only: ``numpy.float64`` subclasses ``float`` but is still rejected, as are
    tuples, sets, bytes, non-string dict keys and non-finite floats.
    """
    t = type(value)
    if value is None or t is bool or t is str:
        return
    if t is int:
        if abs(value) > MAX_SAFE_INT:
            raise ContractError(f"{path}: integer {value} is outside the JSON-safe range")
        return
    if t is float:
        if not math.isfinite(value):
            raise ContractError(f"{path}: NaN and Infinity are not allowed")
        return
    if t is list:
        for i, item in enumerate(value):
            ensure_json_safe(item, f"{path}[{i}]")
        return
    if t is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise ContractError(f"{path}: dict key {key!r} is not a str")
            ensure_json_safe(item, f"{path}.{key}")
        return
    raise ContractError(f"{path}: {t.__module__}.{t.__qualname__} is not a JSON type")


def dumps(data: Mapping[str, Any], *, indent: int | None = None) -> str:
    """Serialise contract data: guarded, sorted keys, UTF-8 friendly, no NaN.

    With ``indent=None`` the output is compact and byte-stable (canonical form).
    """
    ensure_json_safe(data)
    separators = (",", ":") if indent is None else (",", ": ")
    return json.dumps(
        data,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        indent=indent,
        separators=separators,
    )


def _reject_constant(name: str) -> Any:
    raise ContractError(f"$: {name} is not allowed in contract JSON")


def loads(text: str | bytes) -> Any:
    """Parse JSON text, rejecting NaN / Infinity literals."""
    try:
        return json.loads(text, parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise ContractError(f"$: invalid JSON ({exc})") from exc


# --------------------------------------------------------------------------------------------
# Typed readers used by from_dict() and __post_init__ checks.
# --------------------------------------------------------------------------------------------

_MISSING = object()


def as_mapping(data: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(data, Mapping):
        raise ContractError(f"{path}: expected an object, got {type(data).__name__}")
    return data


def field(data: Mapping[str, Any], key: str, path: str, default: Any = _MISSING) -> Any:
    if key in data:
        return data[key]
    if default is _MISSING:
        raise ContractError(f"{path}.{key}: required field is missing")
    return default


def check_str(value: Any, path: str) -> str:
    if type(value) is not str:
        raise ContractError(f"{path}: expected str, got {type(value).__name__}")
    return value


def check_opt_str(value: Any, path: str) -> str | None:
    return None if value is None else check_str(value, path)


def check_bool(value: Any, path: str) -> bool:
    if type(value) is not bool:
        raise ContractError(f"{path}: expected bool, got {type(value).__name__}")
    return value


def check_int(value: Any, path: str) -> int:
    if type(value) is not int:
        raise ContractError(f"{path}: expected int, got {type(value).__name__}")
    if abs(value) > MAX_SAFE_INT:
        raise ContractError(f"{path}: integer {value} is outside the JSON-safe range")
    return value


def check_number(value: Any, path: str) -> float:
    """Accept int or float (not bool); always return a float. Rejects NaN/Inf."""
    if type(value) is int:
        return float(value)
    if type(value) is not float:
        raise ContractError(f"{path}: expected a number, got {type(value).__name__}")
    if not math.isfinite(value):
        raise ContractError(f"{path}: NaN and Infinity are not allowed")
    return value


def check_opt_number(value: Any, path: str) -> float | None:
    return None if value is None else check_number(value, path)


def check_list(value: Any, path: str) -> list[Any]:
    if type(value) is not list:
        raise ContractError(f"{path}: expected a list, got {type(value).__name__}")
    return value


def check_json_dict(value: Any, path: str) -> dict[str, JSONValue]:
    if type(value) is not dict:
        raise ContractError(f"{path}: expected an object, got {type(value).__name__}")
    ensure_json_safe(value, path)
    return value
