"""Validate and encode the effective persisted signal connections in a manifest."""
from __future__ import annotations

import json
import math
from pathlib import Path


def quote(value: str) -> str:
    if any(character in value for character in "\r\n\0"):
        raise ValueError("connection text cannot contain newline or NUL")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def scalar(value: float) -> str:
    if not math.isfinite(value) or abs(value) > 3.4028234663852886e38:
        raise ValueError("non-finite or out-of-range numeric argument")
    return f"{value:.9g}"


def encode_argument(value) -> str:
    if isinstance(value, bool):
        return f"bool {int(value)}"
    if isinstance(value, int) and -(2**31) <= value < 2**31:
        return f"int {value}"
    if isinstance(value, float):
        return f"float {scalar(value)}"
    if isinstance(value, str):
        return f"string {quote(value)}"
    if isinstance(value, dict):
        kind = value.get("type")
        components = value.get("components", [])
        if kind == "Vector2" and len(components) == 2:
            return "vec2 " + " ".join(map(scalar, components))
        if kind == "Vector3" and len(components) == 3:
            return "vec3 " + " ".join(map(scalar, components))
    raise ValueError("bound argument type is not supported")


def read_connection_records(path: Path) -> list[str]:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("version") != 1 or "connections" not in manifest:
        raise ValueError("use a scene manifest that contains effective connections")
    records = []
    for item in manifest["connections"]:
        where = f"{item['source']}:{item['signal']} -> {item['target']}:{item['method']}"
        try:
            if not item["valid"] or not item["target"]:
                raise ValueError("handler is unavailable in the scene")
            flags = item["flags"]
            # Godot editor exports may mark inherited connections. The flag only affects editing.
            deferred, persist, one_shot, inherited = 1, 2, 4, 32
            if flags & ~(deferred | persist | one_shot | inherited):
                raise ValueError(f"unsupported connection flags {flags}")
            bind = item["binds"]
            if bind["type"] != "Array":
                raise ValueError("bound arguments must be an array")
            args = [encode_argument(value) for value in bind["items"]]
            emitted = item["arguments"]
            unbind = item["unbinds"]
            if not 0 <= unbind <= emitted <= 64 or len(args) > 64:
                raise ValueError("invalid argument count")
            fields = [quote(item[key]) for key in ("source", "signal", "target", "method")]
            dispatch = int(bool(flags & one_shot)) | (2 if flags & deferred else 0)
            records.append(" ".join(["signal_connection", *fields, str(emitted),
                                     str(unbind), str(dispatch), str(len(args)), *args]))
        except (TypeError, ValueError, KeyError) as error:
            raise ValueError(f"{where}: {error}") from error
    return records
