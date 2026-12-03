#!/usr/bin/env python3
"""Extract AnimationPlayer tracks from .tscn into runtime text format."""

from __future__ import annotations

import argparse
import math
import json
import re
import subprocess
import tempfile
from pathlib import Path

from scene_signal_records import encode_argument

EXT_RESOURCE_RE = re.compile(r'^\[ext_resource type="([^"]+)" (?:.* )?path="([^"]+)" id="([^"]+)"\]$')
NODE_RE = re.compile(r'^\[node name="([^"]+)" type="([^"]+)"(?: parent="([^"]+)")?')
SUB_RESOURCE_RE = re.compile(r'^\[sub_resource type="([^"]+)" id="([^"]+)"\]$')
TRACK_TYPE_RE = re.compile(r'^tracks/(\d+)/type = "([^"]+)"$')
TRACK_PATH_RE = re.compile(r'^tracks/(\d+)/path = NodePath\("(.*)"\)$')
TRACK_KEYS_PACKED_RE = re.compile(r'^tracks/(\d+)/keys = PackedFloat32Array\((.*)\)$')
TRACK_KEYS_DICT_START_RE = re.compile(r'^tracks/(\d+)/keys = \{$')
TRACK_ENABLED_RE = re.compile(r'^tracks/(\d+)/enabled = (true|false)$')
TRACK_INTERP_RE = re.compile(r'^tracks/(\d+)/interp = (\d+)$')
ANIM_LENGTH_RE = re.compile(r'^length = ([^\s]+)$')
ANIM_LOOP_RE = re.compile(r'^loop_mode = (\d+)$')
ANIM_NAME_RE = re.compile(r'^resource_name = "(.*)"$')
LIB_ENTRY_RE = re.compile(r'^&"(.*)": SubResource\("([^"]+)"\),?$')
LIB_SUBRES_RE = re.compile(r'^&"": SubResource\("([^"]+)"\),?$')
AUTOPLAY_RE = re.compile(r'^autoplay = "(.*)"$')
SPEED_RE = re.compile(r'^speed_scale = ([^\s]+)$')
METHOD_RE = re.compile(r'"method"\s*:\s*&"([^"]+)"')
ARGS_RE = re.compile(r'"args"\s*:\s*(\[[^\]]*\])')
STREAM_RE = re.compile(r'"stream"\s*:\s*ExtResource\("([^"]+)"\)')
START_OFFSET_RE = re.compile(r'"start_offset"\s*:\s*([-\d\.eE]+)')
END_OFFSET_RE = re.compile(r'"end_offset"\s*:\s*([-\d\.eE]+)')


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Extract autoplay animations from Godot scene")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", help="Input scene (.tscn)")
    source.add_argument("--manifest", help="Manifest JSON from export_scene_manifest.gd (strict)")
    parser.add_argument("--output", required=True, help="Output runtime autoplay file")
    parser.add_argument("--project", help="Godot project root. With --input res://..., load the scene through Godot.")
    parser.add_argument("--godot", default="godot", help="Godot executable for --project")
    parser.add_argument("--allow-unsupported", action="store_true",
                        help="Skip unsupported shader/text animation tracks with a warning instead of aborting")
    parser.add_argument("--strict", action="store_true",
                        help="Reject animation features the runtime cannot reproduce")
    args = parser.parse_args()
    if args.project and (not args.input or not args.input.startswith("res://")):
        parser.error("--project requires --input res://path/to/scene.tscn")
    return args


def parse_sections(path: Path) -> tuple[dict[str, str], list[dict]]:
    ext_resources_by_id: dict[str, str] = {}
    sections: list[dict] = []
    current: dict | None = None

    with path.open("r", encoding="utf-8", errors="ignore") as fh:
        for raw in fh:
            line = raw.rstrip("\n")
            stripped = line.strip()

            ext_match = EXT_RESOURCE_RE.match(stripped)
            if ext_match:
                ext_resources_by_id[ext_match.group(3)] = ext_match.group(2)

            if stripped.startswith("["):
                if current is not None:
                    sections.append(current)
                    current = None

                sub_match = SUB_RESOURCE_RE.match(stripped)
                if sub_match:
                    current = {
                        "kind": "sub_resource",
                        "id": sub_match.group(2),
                        "type": sub_match.group(1),
                        "lines": [],
                    }
                    continue

                node_match = NODE_RE.match(stripped)
                if node_match:
                    current = {
                        "kind": "node",
                        "name": node_match.group(1),
                        "type": node_match.group(2),
                        "parent": node_match.group(3) if node_match.group(3) is not None else "",
                        "lines": [],
                    }
                    continue

            if current is not None and stripped:
                current["lines"].append(stripped)

    if current is not None:
        sections.append(current)

    return ext_resources_by_id, sections


def parse_float_list(text: str) -> list[float]:
    raw = text.strip()
    if not raw:
        return []
    out: list[float] = []
    for part in raw.split(","):
        p = part.strip()
        if not p:
            continue
        try:
            out.append(float(p))
        except ValueError:
            pass
    return out


def split_top_level_csv(text: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    paren_depth = 0
    bracket_depth = 0
    brace_depth = 0
    in_string = False
    escaped = False

    for ch in text:
        if in_string:
            cur.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue

        if ch == '"':
            in_string = True
            cur.append(ch)
            continue

        if ch == "(":
            paren_depth += 1
            cur.append(ch)
            continue
        if ch == ")":
            paren_depth = max(paren_depth - 1, 0)
            cur.append(ch)
            continue
        if ch == "[":
            bracket_depth += 1
            cur.append(ch)
            continue
        if ch == "]":
            bracket_depth = max(bracket_depth - 1, 0)
            cur.append(ch)
            continue
        if ch == "{":
            brace_depth += 1
            cur.append(ch)
            continue
        if ch == "}":
            brace_depth = max(brace_depth - 1, 0)
            cur.append(ch)
            continue

        if ch == "," and paren_depth == 0 and bracket_depth == 0 and brace_depth == 0:
            token = "".join(cur).strip()
            if token:
                parts.append(token)
            cur = []
            continue

        cur.append(ch)

    token = "".join(cur).strip()
    if token:
        parts.append(token)
    return parts


def parse_vector_payload(text: str, expected: int) -> list[float] | None:
    inside = text[text.find("(") + 1:text.rfind(")")]
    vals = parse_float_list(inside)
    if len(vals) != expected:
        return None
    return vals


def parse_value_entry(entry: str):
    e = entry.strip()
    if not e:
        return None
    if e.startswith("Vector2(") and e.endswith(")"):
        return parse_vector_payload(e, 2)
    if e.startswith("Vector3(") and e.endswith(")"):
        return parse_vector_payload(e, 3)
    if e.startswith("Quaternion(") and e.endswith(")"):
        return parse_vector_payload(e, 4)
    if e.startswith("Color(") and e.endswith(")"):
        return parse_vector_payload(e, 4)
    if e == "true":
        return [1.0]
    if e == "false":
        return [0.0]
    try:
        return [float(e)]
    except ValueError:
        return None


def parse_values_list(raw: str) -> list[list[float]]:
    entries = split_top_level_csv(raw)
    out: list[list[float]] = []
    for entry in entries:
        parsed = parse_value_entry(entry)
        if parsed is not None:
            out.append(parsed)
    return out


def parse_method_value_entry(entry: str) -> dict | None:
    text = entry.strip()
    if not text:
        return None
    m = METHOD_RE.search(text)
    if not m:
        return None
    method_name = m.group(1)
    args_match = ARGS_RE.search(text)
    args_raw = args_match.group(1) if args_match else "[]"
    return {
        "method": method_name,
        "args_raw": args_raw,
    }


def parse_clip_entry(entry: str) -> dict | None:
    text = entry.strip()
    if not text:
        return None

    m_stream = STREAM_RE.search(text)
    if not m_stream:
        return None
    stream_id = m_stream.group(1)

    start_offset = 0.0
    end_offset = 0.0

    m_start = START_OFFSET_RE.search(text)
    if m_start:
        try:
            start_offset = float(m_start.group(1))
        except ValueError:
            start_offset = 0.0

    m_end = END_OFFSET_RE.search(text)
    if m_end:
        try:
            end_offset = float(m_end.group(1))
        except ValueError:
            end_offset = 0.0

    return {
        "stream_id": stream_id,
        "start_offset": start_offset,
        "end_offset": end_offset,
    }


def parse_bracket_value(lines: list[str], start_index: int, key: str) -> tuple[str, int]:
    line = lines[start_index]
    rhs = line.split(":", 1)[1].strip()
    merged = rhs

    bracket_depth = rhs.count("[") - rhs.count("]")
    i = start_index
    while bracket_depth > 0 and i + 1 < len(lines):
        i += 1
        nxt = lines[i].strip()
        merged += " " + nxt
        bracket_depth += nxt.count("[") - nxt.count("]")

    l = merged.find("[")
    r = merged.rfind("]")
    if l == -1 or r == -1 or r <= l:
        return "", i + 1
    return merged[l + 1:r], i + 1


def parse_keys_dict(block_lines: list[str]) -> dict:
    result = {
        "times": [],
        "values": [],
        "method_values": [],
        "clips": [],
        "transitions": [],
        "update": 0,
    }

    i = 0
    while i < len(block_lines):
        line = block_lines[i].rstrip(",")

        if line.startswith('"times": PackedFloat32Array('):
            payload = line.split("PackedFloat32Array(", 1)[1]
            payload = payload.rstrip(")")
            result["times"] = parse_float_list(payload)
            i += 1
            continue

        if line.startswith('"transitions": PackedFloat32Array('):
            payload = line.split("PackedFloat32Array(", 1)[1].rstrip(")")
            result["transitions"] = parse_float_list(payload)
            i += 1
            continue

        if line.startswith('"update":'):
            result["update"] = int(line.split(":", 1)[1])
            i += 1
            continue

        if line.startswith('"values":'):
            raw_values, next_index = parse_bracket_value(block_lines, i, '"values"')
            if raw_values:
                result["values"] = parse_values_list(raw_values)
                entries = split_top_level_csv(raw_values)
                method_values: list[dict] = []
                for entry in entries:
                    parsed_method = parse_method_value_entry(entry)
                    if parsed_method is not None:
                        method_values.append(parsed_method)
                result["method_values"] = method_values
            i = next_index
            continue

        if line.startswith('"clips":'):
            raw_clips, next_index = parse_bracket_value(block_lines, i, '"clips"')
            if raw_clips:
                entries = split_top_level_csv(raw_clips)
                clips: list[dict] = []
                for entry in entries:
                    parsed_clip = parse_clip_entry(entry)
                    if parsed_clip is not None:
                        clips.append(parsed_clip)
                result["clips"] = clips
            i = next_index
            continue

        i += 1

    return result


def parse_animation_section(section: dict) -> dict:
    animation = {
        "name": "",
        "length": 0.0,
        "loop_mode": 0,
        "tracks": {},
    }

    lines = section.get("lines", [])
    i = 0
    while i < len(lines):
        line = lines[i]

        m = ANIM_NAME_RE.match(line)
        if m:
            animation["name"] = m.group(1)
            i += 1
            continue

        m = ANIM_LENGTH_RE.match(line)
        if m:
            try:
                animation["length"] = float(m.group(1))
            except ValueError:
                pass
            i += 1
            continue

        m = ANIM_LOOP_RE.match(line)
        if m:
            animation["loop_mode"] = int(m.group(1))
            i += 1
            continue

        m = TRACK_TYPE_RE.match(line)
        if m:
            idx = int(m.group(1))
            animation["tracks"].setdefault(idx, {})["type"] = m.group(2)
            i += 1
            continue

        m = TRACK_PATH_RE.match(line)
        if m:
            idx = int(m.group(1))
            animation["tracks"].setdefault(idx, {})["path"] = m.group(2)
            i += 1
            continue

        m = TRACK_ENABLED_RE.match(line)
        if m:
            idx = int(m.group(1))
            animation["tracks"].setdefault(idx, {})["enabled"] = m.group(2) == "true"
            i += 1
            continue

        m = TRACK_INTERP_RE.match(line)
        if m:
            idx = int(m.group(1))
            animation["tracks"].setdefault(idx, {})["interp"] = int(m.group(2))
            i += 1
            continue

        m = TRACK_KEYS_PACKED_RE.match(line)
        if m:
            idx = int(m.group(1))
            animation["tracks"].setdefault(idx, {})["keys_packed"] = parse_float_list(m.group(2))
            i += 1
            continue

        m = TRACK_KEYS_DICT_START_RE.match(line)
        if m:
            idx = int(m.group(1))
            block: list[str] = []
            i += 1
            while i < len(lines) and lines[i] != "}":
                block.append(lines[i])
                i += 1
            animation["tracks"].setdefault(idx, {})["keys_dict"] = parse_keys_dict(block)
            i += 1
            continue

        i += 1

    return animation


def normalize_parent(parent: str) -> str:
    if parent in {"", "."}:
        return ""
    return parent


def resolve_relative(base_path: str, relative_path: str) -> str:
    base_parts = [p for p in base_path.split("/") if p]

    rel = relative_path.strip()
    if rel in {"", "."}:
        return "/".join(base_parts) or "."

    parts = base_parts
    for seg in rel.split("/"):
        seg = seg.strip()
        if not seg or seg == ".":
            continue
        if seg == "..":
            if parts:
                parts.pop()
            continue
        parts.append(seg)

    return "/".join(parts) or "."


def split_node_and_property(path_expr: str) -> tuple[str, str]:
    if ":" not in path_expr:
        return path_expr, ""
    node_part, prop = path_expr.split(":", 1)
    return node_part, prop


def flatten_values(values: list[list[float]], width: int) -> list[float]:
    flat: list[float] = []
    for row in values:
        if len(row) < width:
            return []
        flat.extend(row[:width])
    return flat


def parse_packed_track(typ: str, packed: list[float]) -> tuple[list[float], list[float], int, list[float]] | None:
    if typ == "position_3d":
        stride = 5
        width = 3
    elif typ == "scale_3d":
        stride = 5
        width = 3
    elif typ == "rotation_3d":
        stride = 6
        width = 4
    else:
        return None

    if not packed or len(packed) % stride != 0:
        return None

    keys = len(packed) // stride
    times: list[float] = []
    values: list[float] = []
    transitions: list[float] = []
    for i in range(keys):
        base = i * stride
        times.append(packed[base])
        transitions.append(packed[base + 1])
        values.extend(packed[base + 2:base + 2 + width])

    return times, values, width, transitions


def quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def build_autoplay_records(ext_resources_by_id: dict[str, str], sections: list[dict],
                           diagnostics: list[str] | None = None) -> list[dict]:
    animations: dict[str, dict] = {}
    libraries: dict[str, dict[str, str]] = {}
    players: list[dict] = []

    for section in sections:
        if section.get("kind") != "sub_resource":
            continue
        sid = section.get("id", "")
        stype = section.get("type", "")
        if stype == "Animation":
            animations[sid] = parse_animation_section(section)
            continue
        if stype == "AnimationLibrary":
            mapping: dict[str, str] = {}
            for line in section.get("lines", []):
                m = LIB_ENTRY_RE.match(line)
                if m:
                    mapping[m.group(1)] = m.group(2)
            libraries[sid] = mapping
            continue

    for section in sections:
        if section.get("kind") != "node" or section.get("type") != "AnimationPlayer":
            continue

        parent = normalize_parent(section.get("parent", ""))
        name = section.get("name", "AnimationPlayer")
        player_path = f"{parent}/{name}" if parent else name

        lib_id = ""
        declared_libraries = False
        autoplay = ""
        speed_scale = 1.0

        for line in section.get("lines", []):
            if line.startswith("libraries = ") and line != "libraries = {}":
                declared_libraries = True
            if diagnostics is not None and line.startswith("root_node = ") and line != 'root_node = NodePath("..")':
                diagnostics.append(f"{player_path}: custom animation root requires inspection with export_scene_manifest.gd")
            m = LIB_SUBRES_RE.match(line)
            if m:
                lib_id = m.group(1)
                continue
            m = AUTOPLAY_RE.match(line)
            if m:
                autoplay = m.group(1)
                continue
            m = SPEED_RE.match(line)
            if m:
                try:
                    speed_scale = float(m.group(1))
                except ValueError:
                    speed_scale = 1.0
                continue

        if diagnostics is not None:
            if declared_libraries and not lib_id:
                diagnostics.append(f"{player_path}: no supported default animation library")
            if not math.isfinite(speed_scale) or speed_scale < 0:
                diagnostics.append(f"{player_path}: unsupported speed scale {speed_scale}")

        players.append(
            {
                "player_path": player_path,
                "parent_path": parent,
                "library_id": lib_id,
                "autoplay": autoplay,
                "speed_scale": speed_scale,
            }
        )

    records: list[dict] = []
    for player in players:
        lib_map = libraries.get(player["library_id"], {})
        if not lib_map:
            if diagnostics is not None and player["library_id"]:
                diagnostics.append(f"{player['player_path']}: library missing or empty")
            continue

        autoplay_name = str(player.get("autoplay", ""))
        for anim_name in sorted(lib_map.keys()):
            anim_id = lib_map.get(anim_name)
            if not anim_id:
                continue

            anim = animations.get(anim_id)
            if not anim:
                if diagnostics is not None:
                    diagnostics.append(f"{player['player_path']} / {anim_name}: missing animation resource")
                continue
            if diagnostics is not None and anim["loop_mode"] not in (0, 1):
                diagnostics.append(f"{player['player_path']} / {anim_name}: unsupported loop mode {anim['loop_mode']}")

            is_autoplay = (autoplay_name != "" and anim_name == autoplay_name)

            tracks_out: list[dict] = []
            method_calls_out: list[dict] = []
            audio_calls_out: list[dict] = []
            tracks = anim.get("tracks", {})
            for idx in sorted(tracks.keys()):
                track = tracks[idx]
                typ = track.get("type", "")
                raw_path = track.get("path", "")
                if not track.get("enabled", True):
                    continue
                diagnostic = f"{player['player_path']} / {anim_name} / track {idx} ({raw_path})"
                if not typ or not raw_path:
                    if diagnostics is not None:
                        diagnostics.append(f"{diagnostic}: missing type or target")
                    continue
                # Add an error provisionally. Remove it only when a record is emitted.
                if diagnostics is not None:
                    diagnostics.append(f"{diagnostic}: unsupported or incomplete {typ} track")

                target_path = ""
                property_name = ""
                width = 0
                times: list[float] = []
                values: list[float] = []
                transitions: list[float] = []
                update = 0
                interp = int(track.get("interp", 1))

                if typ == "value":
                    node_part, prop = split_node_and_property(raw_path)
                    prop_info = SUPPORTED_VALUE_PROPS.get(prop)
                    if prop_info is None:
                        continue
                    property_name, width = prop_info

                    keys_dict = track.get("keys_dict")
                    if not isinstance(keys_dict, dict):
                        continue

                    times = list(keys_dict.get("times", []))
                    transitions = list(keys_dict.get("transitions", []))
                    update = keys_dict.get("update", 0)
                    parsed_values = list(keys_dict.get("values", []))
                    if not times or not parsed_values:
                        continue
                    if len(parsed_values) != len(times):
                        continue

                    if property_name == "position":
                        if all(len(v) == 2 for v in parsed_values):
                            property_name = "ui_position"
                            width = 2

                    if property_name == "rotation_euler":
                        if all(len(v) >= 1 and len(v) < 3 for v in parsed_values):
                            property_name = "rotation_z"
                            width = 1

                    values = flatten_values(parsed_values, width)
                    if not values:
                        continue

                    target_path = resolve_relative(player["parent_path"], node_part)
                elif typ in {"position_3d", "scale_3d", "rotation_3d"}:
                    packed = track.get("keys_packed")
                    if not isinstance(packed, list):
                        continue

                    parsed = parse_packed_track(typ, packed)
                    if parsed is None:
                        continue

                    times, values, width, transitions = parsed
                    if typ == "position_3d":
                        property_name = "position"
                    elif typ == "scale_3d":
                        property_name = "scale"
                    else:
                        property_name = "rotation_quat"

                    target_path = resolve_relative(player["parent_path"], raw_path)
                elif typ == "method":
                    keys_dict = track.get("keys_dict")
                    if not isinstance(keys_dict, dict):
                        continue
                    times = list(keys_dict.get("times", []))
                    method_values = list(keys_dict.get("method_values", []))
                    if not times or not method_values:
                        continue
                    if len(method_values) != len(times):
                        continue
                    target_path = resolve_relative(player["parent_path"], raw_path)
                    if not target_path:
                        continue
                    if diagnostics is not None and all(
                        mv.get("method") and mv.get("args_raw", "[]") == "[]" for mv in method_values
                    ):
                        diagnostics.pop()
                    for i, tm in enumerate(times):
                        mv = method_values[i]
                        method_name = str(mv.get("method", "")).strip()
                        args_raw = str(mv.get("args_raw", "[]"))
                        if not method_name:
                            continue
                        method_calls_out.append(
                            {
                                "target": target_path,
                                "time": float(tm),
                                "method": method_name,
                                "args_raw": args_raw,
                            }
                        )
                    continue
                elif typ == "audio":
                    keys_dict = track.get("keys_dict")
                    if not isinstance(keys_dict, dict):
                        continue
                    times = list(keys_dict.get("times", []))
                    clips = list(keys_dict.get("clips", []))
                    if not times or not clips:
                        continue

                    clip_streams: list[dict] = []
                    for clip in clips:
                        stream_id = str(clip.get("stream_id", ""))
                        stream_path = ext_resources_by_id.get(stream_id, "")
                        if not stream_path:
                            stream_path = stream_id
                        clip_streams.append(
                            {
                                "stream": stream_path,
                                "start_offset": float(clip.get("start_offset", 0.0)),
                                "end_offset": float(clip.get("end_offset", 0.0)),
                            }
                        )

                    if not clip_streams:
                        continue

                    # Godot audio keys usually have matching clips-per-key.
                    # If one clip is provided, apply it to all key times.
                    if len(clip_streams) == 1 and len(times) > 1:
                        clip_streams = [clip_streams[0] for _ in times]
                    if len(clip_streams) != len(times):
                        continue

                    target_path = resolve_relative(player["parent_path"], raw_path)
                    if not target_path:
                        continue
                    if diagnostics is not None and all(
                        c["stream"].startswith("res://") and c["start_offset"] == 0 and c["end_offset"] == 0
                        for c in clip_streams
                    ):
                        diagnostics.pop()
                    for i, tm in enumerate(times):
                        c = clip_streams[i]
                        stream_path = str(c.get("stream", "")).strip()
                        if not stream_path:
                            continue
                        audio_calls_out.append(
                            {
                                "target": target_path,
                                "time": float(tm),
                                "stream": stream_path,
                                "start_offset": float(c.get("start_offset", 0.0)),
                                "end_offset": float(c.get("end_offset", 0.0)),
                            }
                        )
                    continue
                else:
                    continue

                if not target_path:
                    continue

                if len(values) != len(times) * width or (transitions and len(transitions) != len(times)):
                    continue
                if diagnostics is not None and interp in (0, 1) and update in (0, 1) and "Skeleton3D:" not in target_path:
                    diagnostics.pop()

                tracks_out.append(
                    {
                        "type": typ,
                        "target": target_path,
                        "property": property_name,
                        "width": width,
                        "interp": interp,
                        "update": update,
                        "transitions": transitions,
                        "times": times,
                        "values": values,
                    }
                )

            if tracks_out:
                tracks_out.sort(key=lambda t: (t["target"], t["property"]))
            if method_calls_out:
                method_calls_out.sort(key=lambda c: c["time"])
            if audio_calls_out:
                audio_calls_out.sort(key=lambda c: c["time"])

            records.append(
                {
                    "player_path": player["player_path"],
                    "animation": anim_name,
                    "speed_scale": float(player["speed_scale"]),
                    "loop_mode": int(anim.get("loop_mode", 0)),
                    "length": float(anim.get("length", 0.0)),
                    "autoplay": 1 if is_autoplay else 0,
                    "tracks": tracks_out,
                    "method_calls": method_calls_out,
                    "audio_calls": audio_calls_out,
                }
            )

    return records


# Animation.TrackType, shared by the desktop manifest and the Wii U data format.
TRANSFORM_TRACKS = {
    1: ("position_3d", "position", 3),
    2: ("rotation_3d", "rotation_quat", 4),
    3: ("scale_3d", "scale", 3),
}

SUPPORTED_VALUE_PROPS = {
    "visible_characters": ("visible_characters", 1),
    "visible_ratio": ("visible_ratio", 1),
    "max_lines_visible": ("max_lines_visible", 1),
    "material:shader_parameter/vhs_resolution": ("vhs_resolution", 2),
    "material:shader_parameter/intensity": ("vhs_intensity", 1),
    "material:shader_parameter/transparency": ("vhs_transparency", 1),
    "cast_shadow": ("cast_shadow", 1),
    "focused": ("focused", 1),
    "position": ("position", 3),
    "scale": ("scale", 3),
    "visible": ("visible", 1),
    "rotation": ("rotation_euler", 3),
    "color": ("ui_color", 4),
    "theme_override_colors/font_color": ("ui_font_color", 4),
    "modulate": ("modulate_color", 4),
    "self_modulate": ("self_modulate", 4),
    "fov": ("fov", 1),
    "light_energy": ("light_energy", 1),
    "omni_range": ("omni_range", 1),
    "transparency": ("transparency", 1),
    "layers": ("layers", 1),
    "emitting": ("emitting", 1),
    "material_override:albedo_color": ("material_albedo", 4),
    "mesh:surface_0/material:albedo_color": ("surface_0_albedo", 4),
    "material_override:emission_energy_multiplier": ("material_emission_energy", 1),
    "material_override:uv1_offset": ("material_uv_offset", 3),
    "material_override:uv1_scale": ("material_uv_scale", 3),
    "environment:adjustment_brightness": ("env_brightness", 1),
    "environment:adjustment_contrast": ("env_contrast", 1),
    "material:shader_parameter/brightness": ("vignette_brightness", 1),
}


def numeric_key(value: object) -> list[float]:
    if isinstance(value, (bool, int, float)):
        return [float(value)]
    if isinstance(value, dict) and "components" in value:
        return value["components"]
    raise ValueError("key value has no numeric representation")


def convert_manifest_track(track: dict, record: dict) -> None:
    if not track["enabled"]:
        return
    if (target := track["target"]) is None:
        raise ValueError("target was not found in the Godot scene")
    keys = track["keys"]
    times = [key["time"] for key in keys]
    if not times:
        return
    if not all(math.isfinite(time) for time in times) or times != sorted(times):
        raise ValueError("key times are invalid or unordered")
    kind = track["type"]
    if kind == 5:  # Method track
        mode = record["method_call_mode"]
        if mode not in (0, 1):
            raise ValueError("method tracks need a manifest with the player's callback mode")
        for key in keys:
            method = dict(key["value"]["pairs"])
            arguments = method["args"]
            if arguments["type"] != "Array" or len(arguments["items"]) > 64:
                raise ValueError("invalid method argument list")
            values = [encode_argument(value) for value in arguments["items"]]
            record["method_calls"].append({
                "target": target, "time": key["time"], "method": method["method"],
                "arguments": values, "deferred": mode == 0,
            })
        return
    if kind == 7:  # Audio track
        for key in keys:
            value = dict(key["value"]["pairs"])
            stream = value["stream"]["resource"]
            if not stream.startswith("res://") or "::" in stream:
                raise ValueError("audio track needs an external stream")
            record["audio_calls"].append({"target": target, "time": key["time"], "stream": stream,
                "start_offset": value.get("start_offset", 0), "end_offset": value.get("end_offset", 0)})
        return

    property_path = track["property"]
    if kind == 6:
        if property_path not in ("rotation:x", "rotation:y", "rotation:z"):
            raise ValueError(f"unsupported Bezier property {property_path!r}")
        values = [key["value"]["items"] for key in keys]
        if not all(len(value) == 5 and all(isinstance(v, (float, int)) for v in value) for value in values):
            raise ValueError("invalid Bezier handles")
        record["tracks"].append({
            "type": "bezier", "target": target, "property": property_path.replace(":", "_"),
            "width": 5, "interp": 1, "times": times, "values": flatten_values(values, 5),
        })
        return
    values = [numeric_key(key["value"]) for key in keys]
    if kind == 0:
        track_type = "value"
        resolved = SUPPORTED_VALUE_PROPS.get(property_path)
        if resolved is None:
            raise ValueError(f"unsupported property {property_path!r}")
        prop, width = resolved
        if prop == "position" and all(len(value) == 2 for value in values):
            prop, width = "ui_position", 2
        if prop == "scale" and all(len(value) == 2 for value in values):
            values = [[value[0], value[1], 1.0] for value in values]
        if prop == "rotation_euler" and all(len(value) == 1 for value in values):
            prop, width = "rotation_z", 1
    elif kind in TRANSFORM_TRACKS:
        if property_path:
            # Bone proxies are exported by extract_main_layout and resolved by
            # AutoplayRuntime through the skeleton hierarchy.
            target += ":" + property_path
        track_type, prop, width = TRANSFORM_TRACKS[kind]
    else:
        raise ValueError(f"unsupported Godot track type {kind}")

    interpolation = track["interpolation"]
    update = track["update_mode"] or 0
    if interpolation not in (0, 1, 2) or update not in (0, 1):
        raise ValueError(f"unsupported interpolation {interpolation} or update mode {update}")
    if not all(len(value) == width and all(math.isfinite(v) for v in value) for value in values):
        raise ValueError(f"key values do not match property width {width}")
    transitions = [key["transition"] for key in keys]
    if not all(math.isfinite(v) for v in transitions):
        raise ValueError("key transitions are invalid")
    record["tracks"].append({
        "type": track_type, "target": target, "property": prop, "width": width,
        "interp": interpolation, "update": update, "transitions": transitions,
        "times": times, "values": flatten_values(values, width),
        "loop_wrap": bool(record["loop_mode"] and track["loop_wrap"]),
    })


def build_manifest_records(manifest: dict, diagnostics: list[str]) -> list[dict]:
    if manifest.get("version") != 1:
        raise ValueError("unsupported scene manifest version")
    records = []
    for entry in manifest["animations"]:
        clip = entry["data"]
        location = f"{entry['player']} / {entry['name']}"
        speed = entry["speed_scale"]
        if not math.isfinite(speed) or speed < 0.0 or clip["loop_mode"] not in (0, 1):
            diagnostics.append(f"{location}: unsupported speed or loop mode")
            continue
        record = {
            "player_path": entry["player"], "animation": entry["name"], "autoplay": entry["autoplay"],
            "speed_scale": speed, "length": clip["length"], "loop_mode": clip["loop_mode"],
            "method_call_mode": entry.get("method_call_mode"), "tracks": [], "method_calls": [], "audio_calls": [],
        }
        for index, track in enumerate(clip["tracks"]):
            try:
                convert_manifest_track(track, record)
            except (ValueError, TypeError, KeyError) as error:
                diagnostics.append(f"{location} / track {index} ({track['path']}): {error}")
        record["method_calls"].sort(key=lambda call: call["time"])
        record["audio_calls"].sort(key=lambda call: call["time"])
        records.append(record)
    return records


def write_records(path: Path, scene: str, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        fh.write("# OpenBR Wii U autoplay runtime v1\n")
        fh.write(f"# Generated from {scene}\n")
        for rec in records:
            fh.write(
                "animation "
                + quote(rec["player_path"])
                + " "
                + quote(rec["animation"])
                + f" {rec['speed_scale']:.9g} {rec['loop_mode']} {rec['length']:.9g} {int(rec.get('autoplay', 0))}\n"
            )
            for track in rec["tracks"]:
                times_csv = ",".join(f"{v:.9g}" for v in track["times"])
                values_csv = ",".join(f"{v:.9g}" for v in track["values"])
                fh.write(
                    "track "
                    + quote(track["type"])
                    + " "
                    + quote(track["target"])
                    + " "
                    + quote(track["property"])
                    + f" {track['width']} {int(track.get('interp', 1))} "
                    + quote(times_csv)
                    + " "
                    + quote(values_csv)
                    + f" {track.get('update', 0)} "
                    + quote(",".join(f"{v:.9g}" for v in track.get("transitions", [])))
                    + f" {int(track.get('loop_wrap', False))}"
                    + "\n"
                )
            for call in rec.get("method_calls", []):
                target = quote(call["target"])
                time = f"{call['time']:.9g}"
                method = quote(call["method"])
                if "arguments" in call:
                    values = call["arguments"]
                    fields = [target, time, method, str(int(call["deferred"])), str(len(values)), *values]
                    fh.write("method_call_values " + " ".join(fields) + "\n")
                else:
                    fh.write(f"method_call {target} {time} {method} {quote(call.get('args_raw', '[]'))}\n")
            for call in rec.get("audio_calls", []):
                fh.write(
                    "audio_call "
                    + quote(call["target"])
                    + f" {call['time']:.9g} "
                    + quote(call["stream"])
                    + f" {call.get('start_offset', 0.0):.9g} {call.get('end_offset', 0.0):.9g}\n"
                )
            fh.write("end_animation\n")


def load_desktop_manifest(project: Path, scene: str, godot: str) -> dict:
    script = Path(__file__).resolve().with_name("export_scene_manifest.gd")
    with tempfile.TemporaryDirectory(prefix="wiiu-scene-manifest-") as tmp:
        manifest = Path(tmp) / "scene.json"
        completed = subprocess.run(
            [godot, "--headless", "--path", str(project.resolve()), "--script", str(script),
             "--", scene, str(manifest)],
            capture_output=True, text=True, timeout=120,
        )
        if completed.returncode or not manifest.is_file():
            raise ValueError(f"Godot could not export the scene:\n{completed.stderr.strip()}")
        return json.loads(manifest.read_text(encoding="utf-8"))


def main() -> None:
    args = parse_args()
    project_root = Path(__file__).resolve().parents[2]
    source_name = args.manifest or args.input
    input_path = (project_root / source_name).resolve() if not args.project else None
    output_path = (project_root / args.output).resolve()

    diagnostics = [] if args.strict or args.manifest or args.project else None
    if args.manifest or args.project:
        try:
            if args.project:
                manifest = load_desktop_manifest(Path(args.project), args.input, args.godot)
            else:
                manifest = json.loads(input_path.read_text(encoding="utf-8"))
            records = build_manifest_records(manifest, diagnostics)
        except (ValueError, TypeError, KeyError, OSError, subprocess.TimeoutExpired) as error:
            raise SystemExit(f"{source_name}: {error}") from error
    else:
        ext_resources_by_id, sections = parse_sections(input_path)
        if diagnostics is not None:
            for number, line in enumerate(input_path.read_text(encoding="utf-8").splitlines(), 1):
                if line.startswith("[node ") and re.search(r"\binstance\s*=", line):
                    diagnostics.append(f"line {number}: nested scene requires export_scene_manifest.gd")
        records = build_autoplay_records(ext_resources_by_id, sections, diagnostics)
    if diagnostics:
        details = "\n".join(diagnostics)
        if getattr(args, "allow_unsupported", False):
            print(f"[extract_autoplay] warning: skipped {len(diagnostics)} unsupported track(s) in {source_name}")
        else:
            raise SystemExit(f"{source_name}: {len(diagnostics)} unsupported animation records\n{details}")
    write_records(output_path, source_name, records)

    track_count = sum(len(r["tracks"]) for r in records)
    method_count = sum(len(r.get("method_calls", [])) for r in records)
    audio_count = sum(len(r.get("audio_calls", [])) for r in records)
    print(f"[extract_autoplay] output={output_path}")
    print(f"[extract_autoplay] animations={len(records)}")
    print(f"[extract_autoplay] tracks={track_count}")
    print(f"[extract_autoplay] method_calls={method_count}")
    print(f"[extract_autoplay] audio_calls={audio_count}")


if __name__ == "__main__":
    main()
