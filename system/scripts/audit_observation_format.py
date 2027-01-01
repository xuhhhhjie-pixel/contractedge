"""Read-only, optional JSON framing checks for offline evaluator audits.

The trusted caller supplies a format from the pinned producer/reader contract.
No inference from a candidate, coercion of input, or behavioral classification.
Use only with bounded output in an isolated review context.
"""
from __future__ import annotations

import json
from typing import Any


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate JSON field")
        out[key] = value
    return out


def _invalid(_token: str) -> None:
    raise ValueError("non-JSON numeric constant")


def _record(text: str, root: str) -> None:
    value = json.loads(text, object_pairs_hook=_unique, parse_constant=_invalid)
    expected = {"array": list, "object": dict}[root]
    if not isinstance(value, expected):
        raise ValueError("unexpected JSON root")


def _selected(lines: list[str], key: str, tag: str | None) -> str:
    # Selection follows the declared last-matching-object contract. Check the
    # selected raw line strictly, so duplicates cannot make it through a re-dump.
    for line in reversed(lines):
        if not line.lstrip().startswith("{"):
            continue
        try:
            val = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(val, dict):
            if (set(val) == {key} if tag is None else val.get(key) == tag):
                return line
    raise ValueError("missing selected observation")


def verify_json_format(payload: bytes, *, mode: str, root: str,
                       count: int = 1, selector: str = "", tag: str | None = None) -> None:
    """Require one declared format and reject malformed selected records.

    last-object selects by exclusive key (tag absent) or value of a named field.
    prefixed accepts exactly one record starting with the exact prefix.
    json-lines requires a fixed number of nonblank lines. document consumes all
    input. A failed check requires review. It never proves a behavioral failure.
    """
    if not isinstance(payload, bytes) or root not in ("object", "array"):
        raise ValueError("invalid payload or root contract")
    if type(count) is not int or count < 1 or (count != 1 and mode != "json-lines"):
        raise ValueError("invalid record count")
    if not isinstance(selector, str) or any(c in selector for c in "\r\n"):
        raise ValueError("invalid selector")
    if (mode in ("prefixed", "last-object")) != bool(selector):
        raise ValueError("selector missing or inapplicable")
    if tag is not None and (mode != "last-object" or not isinstance(tag, str) or not tag):
        raise ValueError("invalid selector value")
    try:
        text = payload.decode("utf-8")
        if mode == "document":
            _record(text, root)
            return
        lines = [line for line in text.splitlines() if line.strip()]
        if mode == "prefixed":
            lines = [line[len(selector):] for line in lines if line.startswith(selector)]
        elif mode == "last-object" and root == "object":
            lines = [_selected(lines, selector, tag)]
        elif mode != "json-lines":
            raise ValueError("unknown or inconsistent JSON contract")
        if len(lines) != count:
            raise ValueError("unexpected number of observation records")
        for line in lines:
            _record(line, root)
    except RecursionError as err:
        raise ValueError("observation exceeds decoder depth") from err
