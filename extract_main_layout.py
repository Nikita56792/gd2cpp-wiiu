#!/usr/bin/env python3
"""Extract runtime layout from scenes/main.tscn for Wii U runtime."""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

EXT_RESOURCE_RE = re.compile(r'^\[ext_resource type="([^"]+)" (?:.* )?path="([^"]+)" id="([^"]+)"\]$')
NODE_HEADER_RE = re.compile(r"^\[node\s+(.*)\]$")
NODE_ATTR_RE = re.compile(r'(\w+)=(?:"([^"]*)"|([^\s\]]+))')
SUB_RESOURCE_RE = re.compile(r'^\[sub_resource type="([^"]+)" id="([^"]+)"\]$')
EXTRESOURCE_VAL_RE = re.compile(r'^ExtResource\("([^"]+)"\)$')
TRANSFORM_RE = re.compile(r"^transform = Transform3D\((.*)\)$")
BONE_NAME_RE = re.compile(r'^bones/(\d+)/name = "(.*)"$')
BONE_PARENT_RE = re.compile(r"^bones/(\d+)/parent = (-?\d+)$")
BONE_REST_RE = re.compile(r"^bones/(\d+)/rest = Transform3D\((.*)\)$")
FOV_RE = re.compile(r"^fov = ([\d\.\-eE]+)$")
FAR_RE = re.compile(r"^far = ([\d\.\-eE]+)$")
NEAR_RE = re.compile(r"^near = ([\d\.\-eE]+)$")
LAYERS_RE = re.compile(r"^layers = (\d+)$")
CULL_MASK_RE = re.compile(r"^cull_mask = (\d+)$")
SCRIPT_RE = re.compile(r'^script = ExtResource\("([^"]+)"\)$')
NODEPATH_VAL_RE = re.compile(r'^NodePath\("([^"]*)"\)$')
SUBRESOURCE_VAL_RE = re.compile(r'^SubResource\("([^"]+)"\)$')
TYPED_ARRAY_VAL_RE = re.compile(r'^Array\[([^\]]+)\]\(\[(.*)\]\)$', re.S)
SOCKET_NAME_RE = re.compile(r'^socketName = "(.*)"$')
MESH_SUB_RE = re.compile(r'^mesh = SubResource\("([^"]+)"\)$')
MATERIAL_OVERRIDE_EXT_RE = re.compile(r'^material_override = ExtResource\("([^"]+)"\)$')
MATERIAL_OVERRIDE_SUB_RE = re.compile(r'^material_override = SubResource\("([^"]+)"\)$')
ALBEDO_TEXTURE_RE = re.compile(r'^albedo_texture = ExtResource\("([^"]+)"\)$')
BLEND_MODE_RE = re.compile(r"^blend_mode = (\d+)$")
TEXT_RE = re.compile(r'^text = "(.*)"$', re.S)
TEXTURE_RE = re.compile(r'^texture = ExtResource\("([^"]+)"\)$')
VEC3_RE = re.compile(r'^Vector3\((.*)\)$')
VEC2_RE = re.compile(r'^Vector2\((.*)\)$')
COLOR_RE = re.compile(r'^Color\((.*)\)$')
DUR_RE = re.compile(r"^dur = ([\d\.\-eE]+)$")
BOOL_RE = re.compile(r"^(true|false)$")

VIEWPORT_WIDTH = 1280.0
VIEWPORT_HEIGHT = 720.0

IDENTITY_TRANSFORM = [
    1.0, 0.0, 0.0,
    0.0, 1.0, 0.0,
    0.0, 0.0, 1.0,
    0.0, 0.0, 0.0,
]

DEFAULT_SHAKERS = {
    "camera_intensity": 1.0,
    "camera_duration": 0.3,
    "text_delay": 0.03,
    "text_offset1": 0.0,
    "text_offset2": 1.0,
    "shotgun_delay": 0.05,
    "shotgun_offset1": 0.015,
    "shotgun_offset2": 0.0,
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Extract runtime main.layout from scenes/main.tscn")
    parser.add_argument("--input", default="scenes/main.tscn", help="Input Godot scene")
    parser.add_argument("--output", default="ports/wiiu/content/scenes/main.layout", help="Output runtime layout")
    parser.add_argument("--scene-manifest", help="Godot manifest with persisted signal connections")
    parser.add_argument(
        "--mesh-dir",
        default="ports/wiiu/content/assets/meshes",
        help="Converted mesh directory for validation",
    )
    parser.add_argument(
        "--embedded-manifest",
        default="tools/wiiu_port/build/embedded_meshes_manifest.json",
        help="Manifest from convert_embedded_meshes.py",
    )
    parser.add_argument(
        "--embedded-prefix",
        default="embedded__main",
        help="Prefix used by convert_embedded_meshes.py for fallback filename lookup",
    )
    parser.add_argument(
        "--scale-from-960",
        action="store_true",
        help="Resolve UI anchors in Godot's base 960x540 viewport and uniformly scale by 4/3 to 1280x720",
    )
    return parser.parse_args()


def parse_transform(line: str) -> list[float] | None:
    m = TRANSFORM_RE.match(line)
    if not m:
        return None
    vals = [v.strip() for v in m.group(1).split(",")]
    if len(vals) != 12:
        return None
    out: list[float] = []
    try:
        for val in vals:
            out.append(float(val))
    except ValueError:
        return None
    return out


def parse_transform_payload(payload: str) -> list[float] | None:
    vals = [v.strip() for v in payload.split(",")]
    if len(vals) != 12:
        return None
    out: list[float] = []
    try:
        for val in vals:
            out.append(float(val))
    except ValueError:
        return None
    return out


def parse_vec3(text: str) -> list[float] | None:
    m = VEC3_RE.match(text)
    if not m:
        return None
    vals = [v.strip() for v in m.group(1).split(",")]
    if len(vals) != 3:
        return None
    out: list[float] = []
    try:
        for val in vals:
            out.append(float(val))
    except ValueError:
        return None
    return out


def parse_vec2(text: str) -> list[float] | None:
    m = VEC2_RE.match(text)
    if not m:
        return None
    vals = [v.strip() for v in m.group(1).split(",")]
    if len(vals) != 2:
        return None
    out: list[float] = []
    try:
        for val in vals:
            out.append(float(val))
    except ValueError:
        return None
    return out


def parse_color(text: str) -> list[float] | None:
    m = COLOR_RE.match(text)
    if not m:
        return None
    vals = [v.strip() for v in m.group(1).split(",")]
    if len(vals) != 4:
        return None
    out: list[float] = []
    try:
        for val in vals:
            out.append(float(val))
    except ValueError:
        return None
    return out


def normalize_res_path(path: str) -> str:
    if path.startswith("res://"):
        return path[len("res://"):]
    return path


def resolve_font_resource_path(res_rel: str, project_root: Path, cache: dict[str, str] | None = None) -> str:
    if not res_rel:
        return ""

    normalized = normalize_res_path(res_rel)
    if cache is not None and normalized in cache:
        return cache[normalized]

    suffix = Path(normalized).suffix.lower()
    if suffix in {".ttf", ".otf"}:
        if cache is not None:
            cache[normalized] = normalized
        return normalized

    resource_path = (project_root / normalized).resolve()
    if not resource_path.exists():
        if cache is not None:
            cache[normalized] = ""
        return ""

    resolved = ""
    try:
        ext_resources_by_id, _, sections = parse_sections(resource_path)
        for section in sections:
            if section.get("kind") != "sub_resource":
                continue
            if section.get("type") != "FontVariation":
                continue
            for line in section.get("lines", []):
                if not line.startswith("base_font = "):
                    continue
                m = EXTRESOURCE_VAL_RE.match(line[len("base_font = "):].strip())
                if not m:
                    continue
                rec = ext_resources_by_id.get(m.group(1))
                if not rec:
                    continue
                base_path = normalize_res_path(str(rec.get("path", "")))
                resolved = resolve_font_resource_path(base_path, project_root, cache)
                break
            if resolved:
                break

        if not resolved:
            lines = resource_path.read_text(encoding="utf-8", errors="ignore").splitlines()
            top_ext_resources: dict[str, str] = {}
            for line in lines:
                stripped = line.strip()
                m = EXT_RESOURCE_RE.match(stripped)
                if m:
                    top_ext_resources[m.group(3)] = normalize_res_path(m.group(2))
                    continue
                if not stripped.startswith("base_font = "):
                    continue
                m_base = EXTRESOURCE_VAL_RE.match(stripped[len("base_font = "):].strip())
                if not m_base:
                    continue
                base_path = top_ext_resources.get(m_base.group(1), "")
                if not base_path:
                    continue
                resolved = resolve_font_resource_path(base_path, project_root, cache)
                if resolved:
                    break
    except Exception:
        resolved = ""

    if cache is not None:
        cache[normalized] = resolved
    return resolved


def resolve_theme_defaults(theme_rel: str, node_type: str, project_root: Path, cache: dict[tuple[str, str], dict[str, object]] | None = None) -> dict[str, object]:
    normalized = normalize_res_path(theme_rel)
    cache_key = (normalized, node_type)
    if cache is not None and cache_key in cache:
        return dict(cache[cache_key])

    defaults: dict[str, object] = {}
    theme_path = (project_root / normalized).resolve()
    if not theme_path.exists():
        if cache is not None:
            cache[cache_key] = dict(defaults)
        return defaults

    try:
        ext_resources_by_id, _, _ = parse_sections(theme_path)
        for raw in theme_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            font_prefix = f"{node_type}/fonts/font = "
            size_prefix = f"{node_type}/font_sizes/font_size = "
            if line.startswith(font_prefix):
                m = EXTRESOURCE_VAL_RE.match(line[len(font_prefix):].strip())
                if m:
                    rec = ext_resources_by_id.get(m.group(1))
                    if rec:
                        font_path = normalize_res_path(str(rec.get("path", "")))
                        defaults["font_path"] = resolve_font_resource_path(font_path, project_root, {})
                continue
            if line.startswith(size_prefix):
                try:
                    defaults["font_size"] = int(float(line[len(size_prefix):].strip()))
                except ValueError:
                    pass
    except Exception:
        defaults = {}

    if cache is not None:
        cache[cache_key] = dict(defaults)
    return defaults


def parse_node_header(line: str) -> dict[str, str] | None:
    m = NODE_HEADER_RE.match(line)
    if not m:
        return None
    body = m.group(1)
    out: dict[str, str] = {}
    for key, quoted, bare in NODE_ATTR_RE.findall(body):
        out[key] = quoted if quoted != "" else bare
    if "name" not in out:
        return None
    return out


def count_unescaped_quotes(s: str) -> int:
    n = 0
    i = 0
    while i < len(s):
        if s[i] == "\\":
            i += 2
            continue
        if s[i] == '"':
            n += 1
        i += 1
    return n


def parse_sections(path: Path) -> tuple[dict[str, dict], dict[str, str], list[dict]]:
    ext_resources_by_id: dict[str, dict] = {}
    ext_resources_by_path: dict[str, str] = {}
    sections: list[dict] = []

    current: dict | None = None

    with path.open("r", encoding="utf-8", errors="ignore") as fh:
        for raw in fh:
            line = raw.rstrip("\n")
            stripped = line.strip()

            # A property whose quoted string value spans physical lines (in-game
            # dialogue text with embedded line breaks): while the last collected
            # line of the current section has an unclosed quote, this line is a
            # continuation of that value, not a new property/section header.
            if (
                current is not None
                and current["lines"]
                and count_unescaped_quotes(current["lines"][-1]) % 2 == 1
            ):
                current["lines"][-1] = current["lines"][-1] + "\n" + line
                continue

            ext_match = EXT_RESOURCE_RE.match(stripped)
            if ext_match:
                ext_type = ext_match.group(1)
                ext_path = ext_match.group(2)
                ext_id = ext_match.group(3)
                ext_resources_by_path[ext_path] = ext_id
                ext_resources_by_id[ext_id] = {
                    "type": ext_type,
                    "path": ext_path,
                }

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

                node_attrs = parse_node_header(stripped)
                if node_attrs is not None:
                    instance_ext_id = ""
                    inst_raw = node_attrs.get("instance", "")
                    inst_match = EXTRESOURCE_VAL_RE.match(inst_raw)
                    if inst_match:
                        instance_ext_id = inst_match.group(1)
                    current = {
                        "kind": "node",
                        "name": node_attrs.get("name", ""),
                        "type": node_attrs.get("type", ""),
                        "parent": node_attrs.get("parent", ""),
                        "instance_ext_id": instance_ext_id,
                        "lines": [],
                    }
                    continue

            if current is not None and stripped:
                current["lines"].append(stripped)

    if current is not None:
        sections.append(current)

    return ext_resources_by_id, ext_resources_by_path, sections


def expand_scene_nodes(
    scene_rel: str,
    scene_path: Path,
    project_root: Path,
    cache: dict[str, dict],
    stack: set[str],
) -> tuple[list[dict], dict[str, str]]:
    if scene_rel in stack:
        return [], {}
    if scene_rel in cache:
        cached = cache[scene_rel]
        return list(cached["nodes"]), dict(cached["ext_resources_by_path"])

    stack.add(scene_rel)
    try:
        ext_resources_by_id, ext_resources_by_path, sections = parse_sections(scene_path)
        subresource_albedo_textures: dict[str, str] = {}
        subresource_blend_modes: dict[str, int] = {}
        for section in sections:
            if section.get("kind") != "sub_resource":
                continue
            if str(section.get("type", "")) not in {"StandardMaterial3D", "ORMMaterial3D"}:
                continue
            for line in section.get("lines", []):
                m_albedo = ALBEDO_TEXTURE_RE.match(line)
                if m_albedo:
                    rec = ext_resources_by_id.get(m_albedo.group(1))
                    if rec:
                        tex_path = normalize_res_path(str(rec.get("path", "")))
                        if tex_path:
                            subresource_albedo_textures[str(section.get("id", ""))] = runtime_texture_name(tex_path, project_root)
                    continue
                m_blend = BLEND_MODE_RE.match(line)
                if m_blend:
                    subresource_blend_modes[str(section.get("id", ""))] = int(m_blend.group(1))
        base_nodes = [s for s in sections if s.get("kind") == "node"]
        expanded_nodes: list[dict] = []

        for section in base_nodes:
            instance_ext_id = str(section.get("instance_ext_id", ""))
            if not instance_ext_id:
                if section.get("type"):
                    expanded_nodes.append(
                        {
                            "name": section.get("name", ""),
                            "type": section.get("type", ""),
                            "parent": section.get("parent", ""),
                            "lines": list(section.get("lines", [])),
                            "overlay_lines": [],
                            "ext_resources_by_id": dict(ext_resources_by_id),
                            "overlay_ext_resources_by_id": {},
                            "subresource_albedo_textures": dict(subresource_albedo_textures),
                            "subresource_blend_modes": dict(subresource_blend_modes),
                            "overlay_subresource_albedo_textures": {},
                            "overlay_subresource_blend_modes": {},
                            "source_scene": scene_rel,
                            "property_layers": [{"lines": list(section.get("lines", [])),
                                "ext": dict(ext_resources_by_id), "textures": dict(subresource_albedo_textures),
                                "blends": dict(subresource_blend_modes)}],
                        }
                    )
                else:
                    parent = str(section.get("parent", ""))
                    name = str(section.get("name", ""))
                    for existing in expanded_nodes:
                        if existing["name"] == name and existing["parent"] == parent:
                            existing.setdefault("property_layers", []).append({"lines": list(section.get("lines", [])),
                                "ext": dict(ext_resources_by_id), "textures": dict(subresource_albedo_textures),
                                "blends": dict(subresource_blend_modes)})
                            break
                continue

            ext_rec = ext_resources_by_id.get(instance_ext_id)
            if not ext_rec or ext_rec.get("type") != "PackedScene":
                continue

            child_rel = normalize_res_path(str(ext_rec.get("path", "")))
            if child_rel.lower().endswith(".glb"):
                # Expand external GLB PackedScene instances (e.g. heaven pokers reimport1.glb)
                # using the pre-converted mesh in tools/wiiu_port/build/meshes_manifest.json.
                # convert_meshes.py already bakes the GLB internal node hierarchy into the .mesh,
                # so the child MeshInstance3D node carries identity local transform under the
                # host Node3D (which retains the scene's authored Transform3D).
                glb_path = (project_root / child_rel).resolve()
                if not glb_path.exists():
                    glb_path = (project_root / ".assets" / child_rel).resolve()
                manifest_path = project_root / "tools/wiiu_port/build/meshes_manifest.json"
                mesh_entry = None
                if manifest_path.exists():
                    try:
                        mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
                        for item in mdata.get("records", mdata.get("entries", mdata.get("meshes", []))):
                            src = str(item.get("source", "")).replace("\\", "/")
                            if src == child_rel or src == f".assets/{child_rel}":
                                if item.get("status") == "converted" and item.get("output"):
                                    mesh_entry = item
                                    break
                    except Exception:
                        mesh_entry = None
                mesh_child_name = "Mesh"
                mesh_child_lines: list[str] = []
                if glb_path.exists():
                    try:
                        import struct as _struct
                        raw = glb_path.read_bytes()
                        if raw[:4] == b"glTF" and len(raw) >= 20:
                            clen, _ = _struct.unpack_from("<I4s", raw, 12)
                            gj = json.loads(raw[20:20 + clen].decode("utf-8", errors="replace"))
                            for gn in gj.get("nodes", []):
                                if "mesh" in gn and gn.get("name"):
                                    mesh_child_name = str(gn["name"])
                                    tx, ty, tz = gn.get("translation", [0.0, 0.0, 0.0])
                                    qx, qy, qz, qw = gn.get("rotation", [0.0, 0.0, 0.0, 1.0])
                                    sx, sy, sz = gn.get("scale", [1.0, 1.0, 1.0])
                                    xx, yy, zz = qx*qx, qy*qy, qz*qz
                                    xy, xz, yz = qx*qy, qx*qz, qy*qz
                                    wx, wy, wz = qw*qx, qw*qy, qw*qz
                                    b00 = (1.0 - 2.0*(yy + zz)) * sx
                                    b10 = (2.0*(xy + wz)) * sx
                                    b20 = (2.0*(xz - wy)) * sx
                                    b01 = (2.0*(xy - wz)) * sy
                                    b11 = (1.0 - 2.0*(xx + zz)) * sy
                                    b21 = (2.0*(yz + wx)) * sy
                                    b02 = (2.0*(xz + wy)) * sz
                                    b12 = (2.0*(yz - wx)) * sz
                                    b22 = (1.0 - 2.0*(xx + yy)) * sz
                                    mesh_child_lines.append(
                                        f"transform = Transform3D({b00:.9g}, {b01:.9g}, {b02:.9g}, "
                                        f"{b10:.9g}, {b11:.9g}, {b12:.9g}, "
                                        f"{b20:.9g}, {b21:.9g}, {b22:.9g}, "
                                        f"{tx:.9g}, {ty:.9g}, {tz:.9g})"
                                    )
                                    break
                    except Exception:
                        pass
                host_parent = str(section.get("parent", ""))
                host_root_name = str(section.get("name", ""))
                host_root_path = host_root_name if host_parent in {"", "."} else f"{host_parent}/{host_root_name}"
                expanded_nodes.append(
                    {
                        "property_layers": [{"lines": list(section.get("lines", [])), "ext": dict(ext_resources_by_id),
                            "textures": dict(subresource_albedo_textures), "blends": dict(subresource_blend_modes)}],
                        "name": host_root_name,
                        "type": "Node3D",
                        "parent": host_parent,
                        "lines": list(section.get("lines", [])),
                        "overlay_lines": [],
                        "ext_resources_by_id": dict(ext_resources_by_id),
                        "overlay_ext_resources_by_id": {},
                        "subresource_albedo_textures": dict(subresource_albedo_textures),
                        "subresource_blend_modes": dict(subresource_blend_modes),
                        "overlay_subresource_albedo_textures": {},
                        "overlay_subresource_blend_modes": {},
                        "source_scene": scene_rel,
                    }
                )
                if mesh_entry:
                    src_mesh_path = (project_root / str(mesh_entry["output"])).resolve()
                    local_mesh_name = f"glb_local__{src_mesh_path.name}"
                    local_mesh_path = src_mesh_path.parent / local_mesh_name
                    if src_mesh_path.exists() and not local_mesh_path.exists():
                        local_mesh_path.write_bytes(src_mesh_path.read_bytes())
                    mesh_tex_name = str(mesh_entry.get("texture", ""))
                    expanded_nodes.append(
                        {
                            "property_layers": [{"lines": list(mesh_child_lines), "ext": {}, "textures": {}, "blends": {}}],
                            "name": mesh_child_name,
                            "type": "MeshInstance3D",
                            "parent": host_root_path,
                            "lines": list(mesh_child_lines),
                            "overlay_lines": [],
                            "ext_resources_by_id": {},
                            "overlay_ext_resources_by_id": {},
                            "subresource_albedo_textures": {},
                            "subresource_blend_modes": {},
                            "overlay_subresource_albedo_textures": {},
                            "overlay_subresource_blend_modes": {},
                            "source_scene": child_rel,
                            "direct_mesh_file": local_mesh_name,
                            "direct_texture": mesh_tex_name,
                        }
                    )
                continue

            child_path = (project_root / child_rel).resolve()
            if not child_path.exists():
                continue

            child_nodes, _ = expand_scene_nodes(
                scene_rel=child_rel,
                scene_path=child_path,
                project_root=project_root,
                cache=cache,
                stack=stack,
            )
            if not child_nodes:
                continue

            root_idx = -1
            for i, child in enumerate(child_nodes):
                if child.get("parent", "") == "":
                    root_idx = i
                    break
            if root_idx < 0:
                continue

            host_parent = str(section.get("parent", ""))
            host_root_name = str(section.get("name", ""))
            if host_parent in {"", "."}:
                host_root_path = host_root_name
            else:
                host_root_path = f"{host_parent}/{host_root_name}"

            for i, child in enumerate(child_nodes):
                is_root = i == root_idx
                child_parent = str(child.get("parent", ""))
                child_name = str(child.get("name", ""))

                if is_root:
                    parent_new = host_parent
                    node_name = host_root_name
                else:
                    if host_parent == "":
                        parent_new = child_parent or "."
                    elif child_parent in {"", "."}:
                        parent_new = host_root_path
                    else:
                        parent_new = f"{host_root_path}/{child_parent}"
                    node_name = child_name

                lines = list(child.get("lines", []))
                overlay_lines: list[str] = []
                if is_root:
                    overlay_lines = list(section.get("lines", []))

                layers = list(child.get("property_layers", []))
                if is_root:
                    layers.append({"lines": list(section.get("lines", [])), "ext": dict(ext_resources_by_id),
                        "textures": dict(subresource_albedo_textures), "blends": dict(subresource_blend_modes)})
                expanded_nodes.append(
                    {
                        "property_layers": layers,
                        "name": node_name,
                        "type": child.get("type", ""),
                        "parent": parent_new,
                        "lines": lines,
                        "overlay_lines": overlay_lines,
                        "ext_resources_by_id": dict(child.get("ext_resources_by_id", {})),
                        "overlay_ext_resources_by_id": dict(ext_resources_by_id) if is_root else {},
                        "subresource_albedo_textures": dict(child.get("subresource_albedo_textures", {})),
                        "subresource_blend_modes": dict(child.get("subresource_blend_modes", {})),
                        "overlay_subresource_albedo_textures": dict(subresource_albedo_textures) if is_root else {},
                        "overlay_subresource_blend_modes": dict(subresource_blend_modes) if is_root else {},
                        "source_scene": child.get("source_scene", child_rel),
                    }
                )
    finally:
        stack.remove(scene_rel)

    cache[scene_rel] = {
        "nodes": list(expanded_nodes),
        "ext_resources_by_path": dict(ext_resources_by_path),
    }
    return expanded_nodes, ext_resources_by_path


def collect_scene_nodes(sections: list[dict], project_root: Path) -> list[dict]:
    nodes: list[dict] = []
    font_resource_cache: dict[str, str] = {}
    theme_defaults_cache: dict[tuple[str, str], dict[str, object]] = {}
    for section in sections:
        if section.get("kind", "node") != "node":
            continue

        ext_resources_by_id = dict(section.get("ext_resources_by_id", {}))
        overlay_ext_resources_by_id = dict(section.get("overlay_ext_resources_by_id", {}))
        subresource_albedo_textures = dict(section.get("subresource_albedo_textures", {}))
        subresource_blend_modes = dict(section.get("subresource_blend_modes", {}))
        overlay_subresource_albedo_textures = dict(section.get("overlay_subresource_albedo_textures", {}))
        overlay_subresource_blend_modes = dict(section.get("overlay_subresource_blend_modes", {}))

        def resolve_ext_resource(ext_id: str) -> str:
            rec = ext_resources_by_id.get(ext_id)
            if not rec:
                rec = overlay_ext_resources_by_id.get(ext_id)
            if not rec:
                return ""
            return normalize_res_path(str(rec.get("path", "")))

        ui = {
            "anchor_left": 0.0,
            "anchor_top": 0.0,
            "anchor_right": 0.0,
            "anchor_bottom": 0.0,
            "offset_left": 0.0,
            "offset_top": 0.0,
            "offset_right": 0.0,
            "offset_bottom": 0.0,
            "scale": [1.0, 1.0],
            "pivot_offset": [0.0, 0.0],
            "rotation": 0.0,
            "modulate": [1.0, 1.0, 1.0, 1.0],
            "self_modulate": [1.0, 1.0, 1.0, 1.0],
            "color": [1.0, 1.0, 1.0, 1.0],
            "font_color": [1.0, 1.0, 1.0, 1.0],
            "patch_margin_left": 0, "patch_margin_top": 0, "patch_margin_right": 0, "patch_margin_bottom": 0, "draw_center": True,
            "mouse_filter": 0, "focus_mode": 2, "disabled": False,
            "max_lines_visible": -1, "visible_characters": -1, "visible_ratio": 1.0,
            "font_size": 16,
            "horizontal_alignment": 0,
            "vertical_alignment": 0,
            "font_path": "",
            "text": "",
            "texture_path": "",
        }

        node = {
            "name": section["name"],
            "type": section["type"],
            "parent": section["parent"],
            "transform": None,
            "fov": None,
            "near": None,
            "far": None,
            "cull_mask": None,
            "mesh_subresource": "",
            "direct_mesh_file": section.get("direct_mesh_file", ""),
            "material_override_path": "",
            "material_override_texture": section.get("direct_texture", ""),
            "material_override_blend_mode": 0,
            "visible": True,
            "layers": 1,
            "bones": [],
            "ui": ui,
            "source_scene": section.get("source_scene", ""),
            # OmniLight3D properties (Godot defaults: white, energy 1, range 5, atten 1).
            "light_color": [1.0, 1.0, 1.0],
            "light_energy": 1.0,
            "omni_range": 5.0,
            "omni_attenuation": 1.0,
            # AudioStreamPlayer(2D/3D) properties (Godot defaults).
            "stream_path": "",
            "volume_db": 0.0,
            "pitch_scale": 1.0,
            "bus": "",
            "autoplay": False,
            # CollisionShape3D: sub_resource id of its shape (resolved by
            # collect_colliders against the node's source scene).
            "collision_shape_id": "",
        }

        bone_records: dict[int, dict] = {}
        theme_resource_path = ""

        line_groups = [
            list(section.get("lines", [])),
            list(section.get("overlay_lines", [])),
        ]

        layers = section.get("property_layers")
        if layers:
            line_groups = [layer["lines"] for layer in layers]
        for layer_index, lines in enumerate(line_groups):
            if layers:
                ext_resources_by_id = layers[layer_index]["ext"]
                overlay_ext_resources_by_id = {}
                subresource_albedo_textures = layers[layer_index]["textures"]
                subresource_blend_modes = layers[layer_index]["blends"]
                overlay_subresource_albedo_textures = {}
                overlay_subresource_blend_modes = {}
            for line in lines:
                tr = parse_transform(line)
                if tr is not None:
                    node["transform"] = tr
                    continue

                m_bone_name = BONE_NAME_RE.match(line)
                if m_bone_name:
                    bone_idx = int(m_bone_name.group(1))
                    bone_records.setdefault(bone_idx, {})["name"] = m_bone_name.group(2)
                    continue

                m_bone_parent = BONE_PARENT_RE.match(line)
                if m_bone_parent:
                    bone_idx = int(m_bone_parent.group(1))
                    bone_records.setdefault(bone_idx, {})["parent"] = int(m_bone_parent.group(2))
                    continue

                m_bone_rest = BONE_REST_RE.match(line)
                if m_bone_rest:
                    bone_idx = int(m_bone_rest.group(1))
                    rest = parse_transform_payload(m_bone_rest.group(2))
                    if rest is not None:
                        bone_records.setdefault(bone_idx, {})["rest"] = rest
                    continue

                m_fov = FOV_RE.match(line)
                if m_fov:
                    node["fov"] = float(m_fov.group(1))
                    continue

                m_near = NEAR_RE.match(line)
                if m_near:
                    node["near"] = float(m_near.group(1))
                    continue

                m_far = FAR_RE.match(line)
                if m_far:
                    node["far"] = float(m_far.group(1))
                    continue

                m_layers = LAYERS_RE.match(line)
                if m_layers:
                    node["layers"] = int(m_layers.group(1))
                    continue

                m_cull = CULL_MASK_RE.match(line)
                if m_cull:
                    node["cull_mask"] = int(m_cull.group(1))
                    continue

                m_mesh = MESH_SUB_RE.match(line)
                if m_mesh:
                    node["mesh_subresource"] = m_mesh.group(1)
                    continue

                m_mat_override = MATERIAL_OVERRIDE_EXT_RE.match(line)
                if m_mat_override:
                    mat_path = resolve_ext_resource(m_mat_override.group(1))
                    node["material_override_path"] = mat_path
                    node["material_override_ref"] = line.split(" = ", 1)[1]
                    continue

                m_mat_override_sub = MATERIAL_OVERRIDE_SUB_RE.match(line)
                if m_mat_override_sub:
                    sub_id = m_mat_override_sub.group(1)
                    node["material_override_ref"] = line.split(" = ", 1)[1]
                    tex_path = subresource_albedo_textures.get(sub_id, "")
                    if not tex_path:
                        tex_path = overlay_subresource_albedo_textures.get(sub_id, "")
                    node["material_override_texture"] = tex_path
                    blend_mode = subresource_blend_modes.get(sub_id)
                    if blend_mode is None:
                        blend_mode = overlay_subresource_blend_modes.get(sub_id, 0)
                    node["material_override_blend_mode"] = int(blend_mode)
                    continue

                if line == "visible = false":
                    node["visible"] = False
                    continue

                if line.startswith("visibility_range_end = "):
                    # Godot GeometryInstance3D HLOD distance cull — the mesh is hidden once
                    # the camera is beyond this distance. Carried through to the runtime so
                    # the backroom/club (and the tilted Cube_120_CLUB blockout) are not
                    # rendered during the far bathroom intro.
                    try:
                        node["visibility_range_end"] = float(line.split(" = ", 1)[1])
                    except ValueError:
                        pass
                    continue

                # ── OmniLight3D properties (Phase D dynamic lighting) ─────────────
                if line.startswith("light_color = "):
                    col = parse_color(line.split(" = ", 1)[1].strip())
                    if col is not None:
                        node["light_color"] = col[:3]
                    continue
                if line.startswith("light_energy = "):
                    try:
                        node["light_energy"] = float(line.split(" = ", 1)[1])
                    except ValueError:
                        pass
                    continue
                if line.startswith("omni_range = "):
                    try:
                        node["omni_range"] = float(line.split(" = ", 1)[1])
                    except ValueError:
                        pass
                    continue
                if line.startswith("omni_attenuation = "):
                    try:
                        node["omni_attenuation"] = float(line.split(" = ", 1)[1])
                    except ValueError:
                        pass
                    continue

                # ── AudioStreamPlayer(2D/3D) properties (speaker binding) ─────────
                if line.startswith("stream = "):
                    m_stream = EXTRESOURCE_VAL_RE.match(line[len("stream = "):].strip())
                    if m_stream:
                        node["stream_path"] = resolve_ext_resource(m_stream.group(1))
                    continue
                if line.startswith("volume_db = "):
                    try:
                        node["volume_db"] = float(line.split(" = ", 1)[1])
                    except ValueError:
                        pass
                    continue
                if line.startswith("pitch_scale = "):
                    try:
                        node["pitch_scale"] = float(line.split(" = ", 1)[1])
                    except ValueError:
                        pass
                    continue
                if line.startswith('bus = '):
                    node["bus"] = line.split(" = ", 1)[1].strip().removeprefix("&").strip('"')
                    continue
                if line.startswith("parameters/looping = "):
                    node["looping"] = line.split(" = ", 1)[1].strip() == "true"
                    continue
                if line.startswith("max_polyphony = "):
                    node["max_polyphony"] = int(line.split(" = ",1)[1])
                    continue
                if line.startswith("autoplay = "):
                    node["autoplay"] = line.split(" = ", 1)[1].strip() == "true"
                    continue

                # ── CollisionShape3D shape ref (physics picking) ─────────────────
                if line.startswith("shape = SubResource("):
                    m_shape = SUBRESOURCE_VAL_RE.match(line[len("shape = "):].strip())
                    if m_shape:
                        node["collision_shape_id"] = m_shape.group(1)
                    continue

                if line.startswith("anchor_left = "):
                    ui["anchor_left"] = float(line.split(" = ", 1)[1])
                    continue
                if line.startswith("anchor_top = "):
                    ui["anchor_top"] = float(line.split(" = ", 1)[1])
                    continue
                if line.startswith("anchor_right = "):
                    ui["anchor_right"] = float(line.split(" = ", 1)[1])
                    continue
                if line.startswith("anchor_bottom = "):
                    ui["anchor_bottom"] = float(line.split(" = ", 1)[1])
                    continue
                if line.startswith("offset_left = "):
                    ui["offset_left"] = float(line.split(" = ", 1)[1])
                    continue
                if line.startswith("offset_top = "):
                    ui["offset_top"] = float(line.split(" = ", 1)[1])
                    continue
                if line.startswith("offset_right = "):
                    ui["offset_right"] = float(line.split(" = ", 1)[1])
                    continue
                if line.startswith("offset_bottom = "):
                    ui["offset_bottom"] = float(line.split(" = ", 1)[1])
                    continue
                if line.startswith("rotation = "):
                    ui["rotation"] = float(line.split(" = ", 1)[1])
                    continue
                if line.startswith("theme_override_font_sizes/font_size = "):
                    ui["font_size"] = int(float(line.split(" = ", 1)[1]))
                    continue
                if line.startswith("theme_override_fonts/font = "):
                    m = EXTRESOURCE_VAL_RE.match(line.split(" = ", 1)[1].strip())
                    if m:
                        font_path = resolve_ext_resource(m.group(1))
                        ui["font_path"] = resolve_font_resource_path(font_path, project_root, font_resource_cache)
                    continue
                if line.startswith("theme = "):
                    m = EXTRESOURCE_VAL_RE.match(line.split(" = ", 1)[1].strip())
                    if m:
                        theme_resource_path = resolve_ext_resource(m.group(1))
                    continue
                key, sep, value = line.partition(" = ")
                if sep and key in ("mouse_filter", "focus_mode", "max_lines_visible", "visible_characters", "patch_margin_left", "patch_margin_top", "patch_margin_right", "patch_margin_bottom"):
                    ui[key] = int(value); continue
                if sep and key == "visible_ratio":
                    ui[key] = float(value); continue
                if sep and key in ("disabled", "draw_center"):
                    ui[key] = value.strip() == "true"; continue
                if line.startswith("horizontal_alignment = "):
                    ui["horizontal_alignment"] = int(line.split(" = ", 1)[1])
                    continue
                if line.startswith("vertical_alignment = "):
                    ui["vertical_alignment"] = int(line.split(" = ", 1)[1])
                    continue

                if line.startswith("scale = "):
                    parsed = parse_vec2(line.split(" = ", 1)[1])
                    if parsed is not None:
                        ui["scale"] = parsed
                    continue
                if line.startswith("pivot_offset = "):
                    parsed = parse_vec2(line.split(" = ", 1)[1])
                    if parsed is not None:
                        ui["pivot_offset"] = parsed
                    continue
                if line.startswith("modulate = "):
                    parsed = parse_color(line.split(" = ", 1)[1])
                    if parsed is not None:
                        ui["modulate"] = parsed
                    continue
                if line.startswith("self_modulate = "):
                    parsed = parse_color(line.split(" = ", 1)[1])
                    if parsed is not None:
                        ui["self_modulate"] = parsed
                    continue
                if line.startswith("color = "):
                    parsed = parse_color(line.split(" = ", 1)[1])
                    if parsed is not None:
                        ui["color"] = parsed
                    continue
                if line.startswith("theme_override_colors/font_color = "):
                    parsed = parse_color(line.split(" = ", 1)[1])
                    if parsed is not None:
                        ui["font_color"] = parsed
                    continue
                if line.startswith("z_index = "):
                    try:
                        ui["z_index"] = int(float(line.split(" = ", 1)[1].strip()))
                    except ValueError:
                        pass
                    continue

                m_text = TEXT_RE.match(line)
                if m_text:
                    literal = m_text.group(1)
                    try:
                        ui["text"] = json.loads('"' + literal.replace("\n", "\\n") + '"')
                    except json.JSONDecodeError:
                        ui["text"] = literal
                    continue

                m_texture = TEXTURE_RE.match(line)
                if m_texture:
                    ui["texture_path"] = resolve_ext_resource(m_texture.group(1))
                    continue

        if theme_resource_path:
            theme_defaults = resolve_theme_defaults(theme_resource_path, str(node.get("type", "")), project_root, theme_defaults_cache)
            if not ui["font_path"]:
                ui["font_path"] = str(theme_defaults.get("font_path", ""))
            if ui["font_size"] == 16 and "font_size" in theme_defaults:
                ui["font_size"] = int(theme_defaults["font_size"])

        if bone_records:
            ordered_bones: list[dict] = []
            for bone_idx in sorted(bone_records.keys()):
                bone = bone_records[bone_idx]
                bone_name = str(bone.get("name", "")).strip()
                rest = bone.get("rest")
                if not bone_name or rest is None:
                    continue
                ordered_bones.append(
                    {
                        "index": bone_idx,
                        "name": bone_name,
                        "parent": int(bone.get("parent", -1)),
                        "rest": rest,
                    }
                )
            node["bones"] = ordered_bones

        nodes.append(node)

    return nodes


def identity_transform() -> list[float]:
    return list(IDENTITY_TRANSFORM)


def basis_from_transform(tr: list[float]) -> list[list[float]]:
    return [
        # Godot's textual Transform3D constructor serializes basis rows.
        [tr[0], tr[1], tr[2]],
        [tr[3], tr[4], tr[5]],
        [tr[6], tr[7], tr[8]],
    ]


def transform_from_basis_origin(basis: list[list[float]], origin: list[float]) -> list[float]:
    return [
        basis[0][0], basis[0][1], basis[0][2],
        basis[1][0], basis[1][1], basis[1][2],
        basis[2][0], basis[2][1], basis[2][2],
        origin[0], origin[1], origin[2],
    ]


def mat3_mul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    out = [[0.0, 0.0, 0.0] for _ in range(3)]
    for r in range(3):
        for c in range(3):
            out[r][c] = (
                a[r][0] * b[0][c]
                + a[r][1] * b[1][c]
                + a[r][2] * b[2][c]
            )
    return out


def mat3_vec_mul(m: list[list[float]], v: list[float]) -> list[float]:
    return [
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    ]


def compose_transform(parent: list[float], local: list[float]) -> list[float]:
    pb = basis_from_transform(parent)
    po = [parent[9], parent[10], parent[11]]
    lb = basis_from_transform(local)
    lo = [local[9], local[10], local[11]]

    wb = mat3_mul(pb, lb)
    wot = mat3_vec_mul(pb, lo)
    wo = [wot[0] + po[0], wot[1] + po[1], wot[2] + po[2]]
    return transform_from_basis_origin(wb, wo)


def build_world_node_map(nodes: list[dict]) -> dict[str, dict]:
    by_path: dict[str, dict] = {}
    parent_of: dict[str, str] = {}
    local_of: dict[str, list[float]] = {}
    bones_by_skeleton_path: dict[str, list[dict]] = {}

    for node in nodes:
        parent = node["parent"]
        if parent in {"", "."}:
            path = node["name"]
        else:
            path = f"{parent}/{node['name']}"

        local = node["transform"] if node["transform"] is not None else identity_transform()

        by_path[path] = {
            "name": node["name"],
            "type": node["type"],
            "parent": parent,
            "local_transform": local,
            "fov": node["fov"],
            "near": node["near"],
            "far": node["far"],
            "cull_mask": node["cull_mask"],
            "mesh_subresource": node["mesh_subresource"],
            "direct_mesh_file": node.get("direct_mesh_file", ""),
            "material_override_ref": node.get("material_override_ref", ""),
            "material_override_path": node.get("material_override_path", ""),
            "material_override_texture": node.get("material_override_texture", ""),
            "visible": node["visible"],
            "visibility_range_end": float(node.get("visibility_range_end", 0.0) or 0.0),
            "layers": node["layers"],
            "ui": dict(node.get("ui", {})),
            "source_scene": node.get("source_scene", ""),
            "light_color": list(node.get("light_color", [1.0, 1.0, 1.0])),
            "light_energy": float(node.get("light_energy", 1.0)),
            "omni_range": float(node.get("omni_range", 5.0)),
            "omni_attenuation": float(node.get("omni_attenuation", 1.0)),
            "stream_path": str(node.get("stream_path", "")),
            "volume_db": float(node.get("volume_db", 0.0)),
            "pitch_scale": float(node.get("pitch_scale", 1.0)),
            "bus": str(node.get("bus", "")),
            "autoplay": bool(node.get("autoplay", False)),
            "looping": bool(node.get("looping", False)),
            "max_polyphony": int(node.get("max_polyphony",1)),
            "collision_shape_id": str(node.get("collision_shape_id", "")),
        }
        parent_of[path] = parent
        local_of[path] = local
        if node.get("bones"):
            bones_by_skeleton_path[path] = list(node["bones"])

    for skeleton_path, bones in bones_by_skeleton_path.items():
        # Bones are not Godot child nodes. Keep proxies in their own namespace,
        # so a BoneAttachment3D named after its bone cannot replace that bone.
        root_path = f"{skeleton_path}/__bones"
        by_path[root_path] = {"name": "__bones", "type": "Node3D", "parent": skeleton_path,
                             "local_transform": identity_transform(), "visible": True, "layers": 1, "ui": {}}
        parent_of[root_path] = skeleton_path
        local_of[root_path] = identity_transform()
        by_index = {int(bone["index"]): bone for bone in bones}
        bone_paths = {}
        def bone_path(index):
            if index not in bone_paths:
                bone = by_index[index]
                parent_index = int(bone.get("parent", -1))
                parent_path = bone_path(parent_index) if parent_index in by_index else root_path
                bone_paths[index] = parent_path + "/" + str(bone["name"])
            return bone_paths[index]
        for index, bone in by_index.items():
            path = bone_path(index)
            parent_index = int(bone.get("parent", -1))
            parent_path = bone_path(parent_index) if parent_index in by_index else root_path
            local = list(bone["rest"])
            by_path[path] = {"name": str(bone["name"]), "type": "BoneProxy3D", "parent": parent_path,
                "local_transform": local, "visible": True, "layers": 1, "ui": {},
                "source_scene": by_path.get(skeleton_path, {}).get("source_scene", "")}
            parent_of[path] = parent_path
            local_of[path] = local

    world_cache: dict[str, list[float]] = {}

    def world_for(path: str) -> list[float]:
        cached = world_cache.get(path)
        if cached is not None:
            return cached

        parent = parent_of.get(path, "")
        local = local_of.get(path, identity_transform())

        if parent in {"", "."} or parent not in by_path:
            world = local
        else:
            parent_world = world_for(parent)
            world = compose_transform(parent_world, local)

        world_cache[path] = world
        return world

    for path, node in by_path.items():
        node["path"] = path
        node["world_transform"] = world_for(path)

    return by_path


def extract_camera(world_nodes: dict[str, dict]) -> dict:
    camera_root: dict | None = None
    home_node: dict | None = None

    for _, node in world_nodes.items():
        if node["parent"] != ".":
            continue
        if node["type"] == "Camera3D" and node["name"] == "Camera":
            camera_root = node
        if node["type"] == "Node3D" and node["name"] == "Node3D":
            home_node = node

    camera = {
        "fov": 65.5,
        "near": 0.1,
        "far": 256.0,
        "cull_mask": 0xFFFFFFFF,
        "transform": IDENTITY_TRANSFORM,
    }
    if camera_root is not None and camera_root["fov"] is not None:
        camera["fov"] = camera_root["fov"]
    if camera_root is not None and camera_root["near"] is not None:
        camera["near"] = camera_root["near"]
    if camera_root is not None and camera_root["far"] is not None:
        camera["far"] = camera_root["far"]
    if camera_root is not None and camera_root["cull_mask"] is not None:
        camera["cull_mask"] = camera_root["cull_mask"]

    if home_node is not None:
        camera["transform"] = home_node["world_transform"]
    elif camera_root is not None:
        camera["transform"] = camera_root["world_transform"]

    return camera


def parse_socket_resources(sections: list[dict], camera_socket_script_id: str | None) -> dict[str, dict]:
    sockets: dict[str, dict] = {}
    if not camera_socket_script_id:
        return sockets

    for section in sections:
        if section.get("kind") != "sub_resource":
            continue

        script_id: str | None = None
        socket_name: str | None = None
        pos: list[float] | None = None
        rot: list[float] | None = None
        fov: float | None = None

        for line in section["lines"]:
            script_match = SCRIPT_RE.match(line)
            if script_match:
                script_id = script_match.group(1)
                continue

            socket_match = SOCKET_NAME_RE.match(line)
            if socket_match:
                socket_name = socket_match.group(1)
                continue

            if line.startswith("pos = "):
                pos = parse_vec3(line[len("pos = "):])
                continue

            if line.startswith("rot = "):
                rot = parse_vec3(line[len("rot = "):])
                continue

            if line.startswith("fov = "):
                try:
                    fov = float(line[len("fov = "):])
                except ValueError:
                    fov = None
                continue

        if script_id != camera_socket_script_id:
            continue
        if socket_name is None or pos is None or rot is None or fov is None:
            continue

        sockets[section["id"]] = {
            "name": socket_name,
            "pos": pos,
            "rot": rot,
            "fov": fov,
        }

    return sockets


def parse_camera_manager_config(
    sections: list[dict],
    camera_manager_script_id: str | None,
    socket_resources: dict[str, dict],
) -> dict:
    config = {
        "dur": 0.7,
        "is_playing_sound": False,
        "sockets": [],
    }

    if not camera_manager_script_id:
        config["sockets"] = list(socket_resources.values())
        return config

    chosen: dict | None = None
    for section in sections:
        if section.get("kind") != "node":
            continue
        script_id: str | None = None
        for line in section["lines"]:
            script_match = SCRIPT_RE.match(line)
            if script_match:
                script_id = script_match.group(1)
                break
        if script_id != camera_manager_script_id:
            continue

        if section.get("name") == "camera manager":
            chosen = section
            break
        if chosen is None:
            chosen = section

    if chosen is None:
        config["sockets"] = list(socket_resources.values())
        return config

    socket_order: list[str] = []

    for line in chosen["lines"]:
        dur_match = DUR_RE.match(line)
        if dur_match:
            config["dur"] = float(dur_match.group(1))
            continue

        if line.startswith("isPlayingSound = "):
            rhs = line[len("isPlayingSound = "):].strip()
            if BOOL_RE.match(rhs):
                config["is_playing_sound"] = (rhs == "true")
            continue

        if line.startswith("socketArray = "):
            socket_order = re.findall(r'SubResource\("([^"]+)"\)', line)

    ordered_sockets: list[dict] = []
    seen: set[str] = set()

    for socket_id in socket_order:
        socket = socket_resources.get(socket_id)
        if not socket:
            continue
        ordered_sockets.append(socket)
        seen.add(socket_id)

    for socket_id, socket in socket_resources.items():
        if socket_id in seen:
            continue
        ordered_sockets.append(socket)

    config["sockets"] = ordered_sockets
    return config


def parse_float_property(lines: list[str], key: str) -> float | None:
    prefix = f"{key} = "
    for line in lines:
        if not line.startswith(prefix):
            continue
        try:
            return float(line[len(prefix):])
        except ValueError:
            return None
    return None


def parse_shaker_config(sections: list[dict]) -> dict:
    config = dict(DEFAULT_SHAKERS)

    for section in sections:
        if section.get("kind") != "node":
            continue
        name = section.get("name", "")
        lines = section.get("lines", [])

        if name == "camera shaker":
            v = parse_float_property(lines, "intensity")
            if v is not None:
                config["camera_intensity"] = v
            v = parse_float_property(lines, "duration")
            if v is not None:
                config["camera_duration"] = v
            continue

        if name == "text shaker":
            v = parse_float_property(lines, "delay")
            if v is not None:
                config["text_delay"] = v
            v = parse_float_property(lines, "offset1")
            if v is not None:
                config["text_offset1"] = v
            v = parse_float_property(lines, "offset2")
            if v is not None:
                config["text_offset2"] = v
            continue

        if name == "obj shaker branch":
            v = parse_float_property(lines, "delay")
            if v is not None:
                config["shotgun_delay"] = v
            v = parse_float_property(lines, "offset_1")
            if v is not None:
                config["shotgun_offset1"] = v
            v = parse_float_property(lines, "offset_2")
            if v is not None:
                config["shotgun_offset2"] = v
            continue

    return config


def parse_scene(path: Path, scene_rel: str, project_root: Path) -> tuple[dict, dict, dict, dict[str, dict], list[dict], dict[str, dict], dict[str, str]]:
    root_ext_resources_by_id, root_ext_resources_by_path, root_sections = parse_sections(path)
    cache: dict[str, dict] = {}
    sections, _ = expand_scene_nodes(
        scene_rel=scene_rel,
        scene_path=path,
        project_root=project_root,
        cache=cache,
        stack=set(),
    )

    nodes = collect_scene_nodes(sections, project_root)
    world_nodes = build_world_node_map(nodes)

    camera = extract_camera(world_nodes)

    camera_socket_script_id = root_ext_resources_by_path.get("res://scripts/CameraSocket.gd")
    camera_manager_script_id = root_ext_resources_by_path.get("res://scripts/CameraManager.gd")

    socket_resources = parse_socket_resources(root_sections, camera_socket_script_id)
    camera_manager = parse_camera_manager_config(root_sections, camera_manager_script_id, socket_resources)
    shakers = parse_shaker_config(root_sections)

    return camera, camera_manager, shakers, world_nodes, root_sections, root_ext_resources_by_id, root_ext_resources_by_path


def split_top_level_commas(inner: str) -> list[str]:
    """Split a Godot array body on commas at depth 0, honoring quoted strings."""
    items: list[str] = []
    buf: list[str] = []
    depth = 0
    in_str = False
    i = 0
    while i < len(inner):
        ch = inner[i]
        if in_str:
            if ch == "\\" and i + 1 < len(inner):
                buf.append(ch)
                buf.append(inner[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            buf.append(ch)
        elif ch == '"':
            in_str = True
            buf.append(ch)
        elif ch in "([{":
            depth += 1
            buf.append(ch)
        elif ch in ")]}":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            item = "".join(buf).strip()
            if item:
                items.append(item)
            buf = []
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        items.append(tail)
    return items


def subresource_script_path(ctx: dict, sub_id: str) -> str:
    """scripts/*.gd path of a sub_resource's attached script ('' when none)."""
    section = ctx["subres"].get(sub_id)
    if not section:
        return ""
    for line in section.get("lines", []):
        m = SCRIPT_RE.match(line)
        if m:
            rec = ctx["ext"].get(m.group(1))
            if rec:
                return normalize_res_path(str(rec.get("path", "")))
    return ""


def register_resource(ctx: dict, sub_id: str, script_path: str) -> None:
    ctx["registry"].setdefault(sub_id, script_path)


def parse_manager_binding_value(rhs: str, ctx: dict | None = None) -> tuple[str, object]:
    rhs = rhs.strip()

    m = NODEPATH_VAL_RE.match(rhs)
    if m:
        return "node", m.group(1)

    if rhs.startswith("[") and "NodePath(" in rhs:
        return "node_array", re.findall(r'NodePath\("([^"]*)"\)', rhs)

    vec3 = parse_vec3(rhs)
    if vec3 is not None:
        return "vec3", vec3

    vec2 = parse_vec2(rhs)
    if vec2 is not None:
        return "vec2", vec2

    if BOOL_RE.match(rhs):
        return "bool", rhs == "true"

    if rhs.startswith('"') and rhs.endswith('"'):
        return "string", rhs[1:-1]

    try:
        if any(ch in rhs for ch in (".", "e", "E")):
            return "float", float(rhs)
        return "int", int(rhs)
    except ValueError:
        pass

    if ctx is not None:
        structured = parse_structured_binding_value(rhs, ctx)
        if structured is not None:
            return structured

    return "raw", rhs


def collect_primitive_overrides(instances: list, world_nodes: dict, input_rel: str, ctx: dict) -> dict:
    """Unmaterialed primitives have white vertices; retain their node override.

    Packed ArrayMeshes and intrinsically materialed primitives already bake their
    material into vertex colors and keep their established rendering path.
    """
    links = {}
    for inst in instances:
        node = world_nodes.get(inst["source_path"], {})
        if node.get("source_scene") != input_rel:
            continue
        mesh = ctx["subres"].get(node.get("mesh_subresource", ""), {})
        if mesh.get("type") not in ("PlaneMesh", "QuadMesh", "CylinderMesh", "BoxMesh"):
            continue
        if any(line.startswith("material = ") for line in mesh.get("lines", [])):
            continue
        ref = node.get("material_override_ref", "")
        sub, ext = SUBRESOURCE_VAL_RE.match(ref), EXTRESOURCE_VAL_RE.match(ref)
        if sub:
            if ctx["subres"].get(sub.group(1), {}).get("type") != "StandardMaterial3D":
                continue
        elif ext:
            path = normalize_res_path(ctx["ext"].get(ext.group(1), {}).get("path", ""))
            source = ctx["root"] / path
            if not path or not source.is_file() or not source.read_text().startswith('[gd_resource type="StandardMaterial3D"'):
                continue
        else:
            continue
        binding = parse_structured_binding_value(ref, ctx)
        if binding and binding[0] == "material":
            links[inst["path"]] = binding[1]
    return links


def register_material(ctx: dict, key: str, lines: list[str], ext: dict) -> str:
    props = dict(line.split(" = ", 1) for line in lines if " = " in line)
    def color(name, default):
        text = props.get(name, "")
        if text.startswith("Color("):
            values = [float(x) for x in text[6:-1].split(",")]
            if len(values) == 4:
                return values
        return default
    texture = ""
    value = EXTRESOURCE_VAL_RE.match(props.get("albedo_texture", ""))
    if value:
        texture = normalize_res_path(ext.get(value.group(1), {}).get("path", ""))
        if texture:
            texture = runtime_texture_name(texture, ctx["root"])
    ctx.setdefault("materials", {})[key] = {
        "albedo": color("albedo_color", [1, 1, 1, 1]),
        "emission": color("emission", [0, 0, 0, 1]),
        "emission_enabled": props.get("emission_enabled") == "true",
        "energy": float(props.get("emission_energy_multiplier", "1")),
        "metallic": float(props.get("metallic", "0")),
        "roughness": float(props.get("roughness", "1")),
        "transparency": int(props.get("transparency", "0")),
        "depth_draw_mode": int(props.get("depth_draw_mode", "0")),
        "texture": texture,
    }
    return key


def parse_structured_binding_value(rhs: str, ctx: dict) -> tuple[str, object] | None:
    """Decompose raw Resource-shaped binds (SubResource/ExtResource/typed arrays)
    into structured kinds so the runtime can construct the REAL resource data:
      audio        -> converted audio asset path (ExtResource AudioStream)
      res          -> sub_resource id of a custom-script Resource (props emitted
                      separately as `resource`/`resource_prop` records)
      res_array    -> list of such ids (Array[ExtResource(script)]([SubResource…]))
      audio_array  -> list of audio paths (Array[AudioStream]([ExtResource…]))
      str_array / bool_array / float_array / vec3_array -> literal value arrays
    Anything else (materials, textures, transforms, meshes) stays "raw"."""
    m = EXTRESOURCE_VAL_RE.match(rhs)
    if m:
        rec = ctx["ext"].get(m.group(1))
        if rec and str(rec.get("type", "")) == "AudioStream":
            return "audio", normalize_res_path(str(rec.get("path", "")))
        if rec and str(rec.get("type", "")) == "Texture2D":
            return "texture", normalize_res_path(str(rec.get("path", "")))
        if rec and str(rec.get("type", "")) == "Material":
            path = normalize_res_path(str(rec.get("path", "")))
            material_file = ctx["root"] / path
            if material_file.is_file():
                ext, _, _ = parse_sections(material_file)
                lines = material_file.read_text().split("[resource]", 1)[-1].splitlines()
                return "material", register_material(ctx, path, lines, ext)
        if rec and str(rec.get("type", "")) == "PackedScene":
            return "packed_scene", normalize_res_path(str(rec.get("path", "")))
        return None

    m = SUBRESOURCE_VAL_RE.match(rhs)
    if m:
        sub_id = m.group(1)
        section = ctx["subres"].get(sub_id, {})
        if section.get("type") in ("StandardMaterial3D", "ShaderMaterial"):
            return "material", register_material(ctx, sub_id, section.get("lines", []), ctx["ext"])
        script_path = subresource_script_path(ctx, sub_id)
        if script_path.startswith("scripts/") or script_path.startswith("multiplayer/scripts/"):
            register_resource(ctx, sub_id, script_path)
            return "res", sub_id
        return None

    m = TYPED_ARRAY_VAL_RE.match(rhs)
    if not m:
        return None
    elem_type = m.group(1).strip()
    items = split_top_level_commas(m.group(2))

    ext_elem = EXTRESOURCE_VAL_RE.match(elem_type)
    if ext_elem:
        rec = ctx["ext"].get(ext_elem.group(1))
        script_path = normalize_res_path(str(rec.get("path", ""))) if rec else ""
        if script_path.startswith("scripts/") or script_path.startswith("multiplayer/scripts/"):
            ids: list[str] = []
            for item in items:
                sm = SUBRESOURCE_VAL_RE.match(item)
                if not sm:
                    return None
                register_resource(ctx, sm.group(1), script_path)
                ids.append(sm.group(1))
            return "res_array", ids
        return None

    if elem_type == "String":
        out: list[str] = []
        for item in items:
            if item.startswith('"') and item.endswith('"') and len(item) >= 2:
                out.append(item[1:-1].replace('\\"', '"'))
            else:
                out.append(item)
        return "str_array", out

    if elem_type == "bool":
        return "bool_array", [item == "true" for item in items]

    if elem_type in ("int", "float"):
        try:
            return "float_array", [float(item) for item in items]
        except ValueError:
            return None

    if elem_type == "Vector3":
        vecs: list[list[float]] = []
        for item in items:
            v = parse_vec3(item)
            if v is None:
                return None
            vecs.append(v)
        return "vec3_array", vecs

    if elem_type in ("Texture2D", "CompressedTexture2D"):
        paths = []
        for item in items:
            match = EXTRESOURCE_VAL_RE.match(item)
            if not match:
                return None
            rec = ctx["ext"].get(match.group(1))
            if not rec or rec.get("type") != "Texture2D":
                return None
            paths.append(normalize_res_path(rec["path"]))
        return "texture_array", paths
    if elem_type == "AudioStream":
        paths: list[str] = []
        for item in items:
            em = EXTRESOURCE_VAL_RE.match(item)
            if not em:
                return None
            rec = ctx["ext"].get(em.group(1))
            if not rec:
                return None
            paths.append(normalize_res_path(str(rec.get("path", ""))))
        return "audio_array", paths

    return None


def collect_resource_records(ctx: dict) -> list[dict]:
    """Emit one record per registered custom-script sub_resource, parsing its
    props with the same binding-value parser (which may register nested ones)."""
    resources: list[dict] = []
    done: set[str] = set()
    while True:
        pending = [rid for rid in ctx["registry"] if rid not in done]
        if not pending:
            return resources
        for rid in pending:
            done.add(rid)
            props: list[dict] = []
            section = ctx["subres"].get(rid)
            if section:
                for line in section.get("lines", []):
                    if SCRIPT_RE.match(line) or " = " not in line:
                        continue
                    key, prop_rhs = line.split(" = ", 1)
                    kind, value = parse_manager_binding_value(prop_rhs, ctx)
                    props.append({"field": key, "kind": kind, "value": value})
            resources.append(
                {"id": rid, "script_path": ctx["registry"][rid], "props": props}
            )


def collect_manager_nodes(root_sections: list[dict], ext_resources_by_id: dict[str, dict],
                          ctx: dict | None = None, root_as_self: bool = False) -> list[dict]:
    managers: list[dict] = []

    for section in root_sections:
        if section.get("kind") != "node":
            continue

        script_id: str | None = None
        bindings: list[dict] = []
        for line in section.get("lines", []):
            script_match = SCRIPT_RE.match(line)
            if script_match:
                script_id = script_match.group(1)
                continue

            if " = " not in line:
                continue
            key, rhs = line.split(" = ", 1)
            if key == "script":
                continue
            kind, value = parse_manager_binding_value(rhs, ctx)
            bindings.append({"field": key, "kind": kind, "value": value})

        if not script_id:
            continue

        script_rec = ext_resources_by_id.get(script_id)
        if not script_rec:
            continue
        script_path = normalize_res_path(str(script_rec.get("path", "")))
        if not (script_path.startswith("scripts/") or script_path.startswith("multiplayer/scripts/")):
            continue

        parent = str(section.get("parent", ""))
        name = str(section.get("name", ""))
        node_path = "." if root_as_self and not parent else name if parent in {"", "."} else f"{parent}/{name}"
        managers.append(
            {
                "path": node_path,
                "type": str(section.get("type", "")),
                "script_path": script_path,
                "bindings": bindings,
            }
        )

    return managers


def collect_music_tracks(root_sections: list[dict], ext_resources_by_id: dict[str, dict], ext_resources_by_path: dict[str, str]) -> list[dict]:
    track_script_id = ext_resources_by_path.get("res://scripts/TrackInstance.gd")
    if not track_script_id:
        return []

    tracks: list[dict] = []
    for section in root_sections:
        if section.get("kind") != "sub_resource":
            continue

        script_id: str | None = None
        track_name = ""
        audio_path = ""
        audio_second_path = ""
        batch_index = 0
        default_low_pass_hz = 0.0
        bpm_increment = 0.0

        for line in section.get("lines", []):
            script_match = SCRIPT_RE.match(line)
            if script_match:
                script_id = script_match.group(1)
                continue

            if line.startswith("trackName = "):
                rhs = line[len("trackName = "):].strip()
                if rhs.startswith('"') and rhs.endswith('"'):
                    track_name = rhs[1:-1]
                continue

            if line.startswith("audiofile = "):
                m = EXTRESOURCE_VAL_RE.match(line[len("audiofile = "):].strip())
                if m:
                    rec = ext_resources_by_id.get(m.group(1))
                    if rec:
                        audio_path = normalize_res_path(str(rec.get("path", "")))
                continue

            if line.startswith("audiofile_secondloop = "):
                m = EXTRESOURCE_VAL_RE.match(line[len("audiofile_secondloop = "):].strip())
                if m:
                    rec = ext_resources_by_id.get(m.group(1))
                    if rec:
                        audio_second_path = normalize_res_path(str(rec.get("path", "")))
                continue

            if line.startswith("defaultLowPassHz = "):
                try:
                    default_low_pass_hz = float(line[len("defaultLowPassHz = "):].strip())
                except ValueError:
                    default_low_pass_hz = 0.0
                continue

            if line.startswith("correspondingBatchIndex = "):
                try:
                    batch_index = int(line[len("correspondingBatchIndex = "):].strip())
                except ValueError:
                    batch_index = 0
                continue

            if line.startswith("bpmIncrement = "):
                try:
                    bpm_increment = float(line[len("bpmIncrement = "):].strip())
                except ValueError:
                    bpm_increment = 0.0
                continue

        if script_id != track_script_id:
            continue

        tracks.append(
            {
                "track_name": track_name,
                "audio_path": audio_path,
                "audio_second_path": audio_second_path,
                "batch_index": batch_index,
                "default_low_pass_hz": default_low_pass_hz,
                "bpm_increment": bpm_increment,
            }
        )

    tracks.sort(key=lambda track: (track["batch_index"], track["track_name"]))
    return tracks


def load_embedded_manifest(path: Path) -> dict[str, list[str]]:
    if not path.exists():
        return {}

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}

    out: dict[str, list[str]] = {}
    for rec in data.get("records", []):
        if rec.get("status") != "converted":
            continue
        mesh_id = rec.get("mesh_id", "")
        scene = str(rec.get("scene", "")).strip()
        files = rec.get("files", [])
        if not mesh_id or not files:
            continue
        file_list = [str(f) for f in files]
        out[mesh_id] = file_list
        if scene:
            out[f"{scene}::{mesh_id}"] = file_list
    return out


def unique_instance_name(base: str, used: dict[str, int]) -> str:
    n = used.get(base, 0) + 1
    used[base] = n
    if n == 1:
        return base
    return f"{base} [{n}]"


def path_parent(path: str) -> str:
    if "/" not in path:
        return ""
    return path.rsplit("/", 1)[0]


def normalize_parent(parent: str) -> str:
    if parent in {"", "."}:
        return ""
    return parent


def runtime_texture_name(source: str, project_root: Path) -> str:
    """Use the same content-addressed texture names as mesh conversion."""
    if source == "@source_mp_sky": return source
    source = normalize_res_path(source)
    manifest = project_root / "tools/wiiu_port/build/textures_manifest.json"
    if manifest.exists():
        records = json.loads(manifest.read_text()).get("records", [])
        mapped = next((entry.get("output", "") for entry in records if entry.get("source") == source), "")
        if mapped:
            converted = project_root / mapped
            bmp = converted.with_suffix(".bmp")
            if bmp.exists(): return bmp.name
            if converted.exists():
                from PIL import Image
                with Image.open(converted) as image: image.convert("RGBA").save(bmp)
                return bmp.name
    return Path(source).stem + ".bmp" if source else ""


def resolve_tres_material_info(tres_rel: str, project_root: Path) -> tuple[str, int]:
    """Read a .tres material file and return (albedo texture basename, blend_mode)."""
    if not tres_rel:
        return "", 0
    tres_path = project_root / tres_rel
    if not tres_path.exists():
        return "", 0
    blend_mode = 0
    try:
        ext_resources: dict[str, str] = {}
        with tres_path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                m = EXT_RESOURCE_RE.match(line)
                if m:
                    ext_resources[m.group(3)] = normalize_res_path(m.group(2))
                    continue
                m_alb = ALBEDO_TEXTURE_RE.match(line)
                if m_alb:
                    tex_id = m_alb.group(1)
                    tex_path = ext_resources.get(tex_id, "")
                    if tex_path:
                        return runtime_texture_name(tex_path, project_root), blend_mode
                m_blend = BLEND_MODE_RE.match(line)
                if m_blend:
                    blend_mode = int(m_blend.group(1))
    except Exception:
        pass
    return "", blend_mode


def collect_mesh_instances(
    world_nodes: dict[str, dict],
    mesh_mapping: dict[str, list[str]],
    mesh_dir: Path,
    camera_cull_mask: int,
    embedded_prefix: str,
    project_root: Path | None = None,
) -> tuple[list[dict], list[str], list[str], int]:
    instances: list[dict] = []
    missing_mesh_ids: list[str] = []
    missing_mesh_files: list[str] = []
    used_names_by_parent: dict[str, dict[str, int]] = {}
    mesh_node_count = 0

    for source_path in sorted(world_nodes.keys()):
        node = world_nodes[source_path]
        if node.get("type") != "MeshInstance3D":
            continue

        mesh_node_count += 1
        layers = int(node.get("layers", 1))
        # NOTE: do NOT skip layer-0 / cull-masked meshes. Some meshes are hidden by
        # default (render layer 0) and only revealed at runtime by toggling their layer
        # — e.g. DealerIntelligence.SwapDealerMesh() flips the crushed/broken-jaw dealer
        # head onto layer 1 after the dealer is shot. We emit them with their real layer
        # value; the runtime renderer culls renderLayerMask==0 meshes for free until the
        # game toggles them on, matching Godot 1:1.

        direct_mesh_file = str(node.get("direct_mesh_file", "")).strip()
        mesh_id = node.get("mesh_subresource", "")
        if not direct_mesh_file and not mesh_id:
            continue

        source_scene = str(node.get("source_scene", "")).strip()
        mesh_files = [direct_mesh_file] if direct_mesh_file else None
        if not mesh_files and source_scene:
            mesh_files = mesh_mapping.get(f"{source_scene}::{mesh_id}")
        if not mesh_files:
            mesh_files = mesh_mapping.get(mesh_id)
        if not mesh_files:
            fallback = sorted(mesh_dir.glob(f"{embedded_prefix}__{mesh_id.lower()}_s*.mesh"))
            if fallback:
                mesh_files = [p.name for p in fallback]

        if not mesh_files:
            if source_scene:
                missing_mesh_ids.append(f"{source_scene}::{mesh_id}")
            else:
                missing_mesh_ids.append(mesh_id)
            continue

        parent_path = normalize_parent(node.get("parent", ""))
        base_name = node.get("name", "mesh")
        tr = node.get("local_transform", IDENTITY_TRANSFORM)
        visible = bool(node.get("visible", True))
        visibility_range_end = float(node.get("visibility_range_end", 0.0) or 0.0)
        override_texture = str(node.get("material_override_texture", ""))
        blend_mode = int(node.get("material_override_blend_mode", 0))
        if not override_texture:
            mat_path = node.get("material_override_path", "")
            if mat_path and project_root:
                override_texture, blend_mode = resolve_tres_material_info(mat_path, project_root)
        per_parent_used = used_names_by_parent.setdefault(parent_path, {})

        for i, mesh_file in enumerate(mesh_files):
            if not (mesh_dir / mesh_file).exists():
                missing_mesh_files.append(mesh_file)
                continue

            leaf = unique_instance_name(base_name, per_parent_used) if i == 0 else f"__surface_{i}"
            if i == 0:
                owner_path = leaf if not parent_path else f"{parent_path}/{leaf}"
            inst_path = owner_path if i == 0 else f"{owner_path}/{leaf}"
            instances.append(
                {
                    "path": inst_path,
                    "source_path": source_path,
                    "parent_path": parent_path,
                    "mesh_file": mesh_file,
                    "transform": tr if i == 0 else IDENTITY_TRANSFORM,
                    "surface_owner": owner_path,
                    "surface_index": i,
                    "layers": layers,
                    "visible": visible if i == 0 else True,
                    "visibility_range_end": visibility_range_end,
                    "override_texture": override_texture,
                    "blend_mode": blend_mode,
                }
            )

    return instances, missing_mesh_ids, missing_mesh_files, mesh_node_count


def collect_generic_nodes(
    world_nodes: dict[str, dict],
    instances: list[dict],
    helper_paths: set[str],
) -> list[dict]:
    instance_paths = {inst["path"] for inst in instances if inst.get("path")}
    generic_nodes: list[dict] = []

    for path in sorted(world_nodes.keys(), key=lambda p: (p.count("/"), p)):
        if not path:
            continue
        if path in helper_paths or path in instance_paths:
            continue

        node = world_nodes.get(path)
        if not node:
            continue

        generic_nodes.append(
            {
                "path": path,
                "type": str(node.get("type", "") or "Node"),
                "visible": bool(node.get("visible", True)),
            }
        )

    return generic_nodes


def collect_ui_nodes(world_nodes: dict[str, dict], scale_from_960: bool = False) -> list[dict]:
    ui_types = {
        "Control",
        "Label",
        "TextureRect",
        "ColorRect",
        "Button", "NinePatchRect", "ScrollContainer", "MarginContainer", "HBoxContainer", "VBoxContainer",
        "Panel", "ItemList", "TabContainer", "TextEdit",
    }
    node_map: dict[str, dict] = {}
    for path, node in world_nodes.items():
        if not path:
            continue
        node_type = str(node.get("type", "") or "Node")
        if node_type not in ui_types:
            continue
        node_map[path] = node

    base_w = 960.0 if scale_from_960 else VIEWPORT_WIDTH
    base_h = 540.0 if scale_from_960 else VIEWPORT_HEIGHT
    ui_scale = (VIEWPORT_WIDTH / 960.0) if scale_from_960 else 1.0

    rect_cache: dict[str, list[float]] = {}

    def rect_for(path: str) -> list[float]:
        cached = rect_cache.get(path)
        if cached is not None:
            return cached

        node = node_map[path]
        parent_path = normalize_parent(str(node.get("parent", "")))
        if parent_path and parent_path in node_map:
            parent_rect = rect_for(parent_path)
        else:
            parent_rect = [0.0, 0.0, base_w, base_h]

        ui = dict(node.get("ui", {}))
        parent_left, parent_top, parent_right, parent_bottom = parent_rect
        parent_width = parent_right - parent_left
        parent_height = parent_bottom - parent_top

        left = parent_left + parent_width * float(ui.get("anchor_left", 0.0)) + float(ui.get("offset_left", 0.0))
        top = parent_top + parent_height * float(ui.get("anchor_top", 0.0)) + float(ui.get("offset_top", 0.0))
        right = parent_left + parent_width * float(ui.get("anchor_right", 0.0)) + float(ui.get("offset_right", 0.0))
        bottom = parent_top + parent_height * float(ui.get("anchor_bottom", 0.0)) + float(ui.get("offset_bottom", 0.0))
        out = [left, top, right, bottom]
        rect_cache[path] = out
        return out

    ui_nodes: list[dict] = []
    for path in sorted(node_map.keys(), key=lambda p: (p.count("/"), p)):
        node = node_map[path]
        ui = dict(node.get("ui", {}))
        raw_rect = rect_for(path)
        rect = [c * ui_scale for c in raw_rect]
        raw_pivot = list(ui.get("pivot_offset", [0.0, 0.0]))
        pivot = [p * ui_scale for p in raw_pivot]
        font_sz = int(round(int(ui.get("font_size", 16)) * ui_scale)) if scale_from_960 else int(ui.get("font_size", 16))
        ui_nodes.append(
            {
                "path": path,
                "type": str(node.get("type", "") or "Node"),
                "visible": bool(node.get("visible", True)),
                "rect": rect,
                "scale": list(ui.get("scale", [1.0, 1.0])),
                "pivot_offset": pivot,
                "rotation": float(ui.get("rotation", 0.0)),
                "modulate": list(ui.get("modulate", [1.0, 1.0, 1.0, 1.0])),
                "self_modulate": list(ui.get("self_modulate", [1.0, 1.0, 1.0, 1.0])),
                "color": list(ui.get("color", [1.0, 1.0, 1.0, 1.0])),
                "font_color": list(ui.get("font_color", [1.0, 1.0, 1.0, 1.0])),
                **{k: ui.get(k, d) for k, d in {"mouse_filter":0, "focus_mode":2, "disabled":False, "max_lines_visible":-1, "visible_characters":-1, "visible_ratio":1.0}.items()},
                "patch_margins": [ui.get("patch_margin_"+side,0) for side in ("left","top","right","bottom")],
                "patch_draw_center": ui.get("draw_center",True), "patch_scale": ui_scale,
                "font_size": font_sz,
                "horizontal_alignment": int(ui.get("horizontal_alignment", 0)),
                "vertical_alignment": int(ui.get("vertical_alignment", 0)),
                "z_index": int(ui.get("z_index", 0)),
                "font_path": str(ui.get("font_path", "")),
                "text": str(ui.get("text", "")),
                "texture_path": str(ui.get("texture_path", "")),
            }
        )

    return ui_nodes


def collect_helper_nodes(world_nodes: dict[str, dict], instances: list[dict]) -> tuple[list[dict], set[str]]:
    helper_paths: set[str] = set()
    for inst in instances:
        current = normalize_parent(inst.get("parent_path", ""))
        while current:
            helper_paths.add(current)
            current = normalize_parent(path_parent(current))

    helper_like_types = {
        "Node3D",
        "Camera3D",
        "Label3D",
        "Skeleton3D",
        "BoneAttachment3D",
        "BoneProxy3D",
        "OmniLight3D",
        "SpotLight3D",
        "DirectionalLight3D",
        "GPUParticles3D",
        "CPUParticles3D",
    }
    for path, node in world_nodes.items():
        if node.get("type") not in helper_like_types:
            continue
        if not path:
            continue
        helper_paths.add(path)

    helper_nodes: list[dict] = []
    for path in sorted(helper_paths, key=lambda p: (p.count("/"), p)):
        node = world_nodes.get(path)
        if not node:
            helper_nodes.append(
                {
                    "path": path,
                    "transform": identity_transform(),
                    "visible": True,
                }
            )
            continue
        helper_nodes.append(
            {
                "path": path,
                "type": str(node.get("type", "") or "Node3D"),
                "transform": node.get("local_transform", IDENTITY_TRANSFORM),
                "visible": bool(node.get("visible", True)),
                "ui": dict(node.get("ui", {})),
            }
        )

    return helper_nodes, helper_paths


def collect_lights(world_nodes: dict[str, dict]) -> list[dict]:
    """OmniLight3D nodes -> world-space light records for the runtime lighting pass."""
    lights: list[dict] = []
    for path, node in world_nodes.items():
        if node.get("type") not in ("OmniLight3D", "DirectionalLight3D"):
            continue
        wt = node.get("world_transform") or identity_transform()
        col = node.get("light_color", [1.0, 1.0, 1.0])
        lights.append({
            "path": path,
            "directional": node.get("type") == "DirectionalLight3D",
            "direction": [wt[6],wt[7],wt[8]],
            "pos": [wt[9], wt[10], wt[11]],
            "color": [col[0], col[1], col[2]],
            "energy": float(node.get("light_energy", 1.0)),
            "range": float(node.get("omni_range", 5.0)),
            "attenuation": float(node.get("omni_attenuation", 1.0)),
            "visible": bool(node.get("visible", True)),
        })
    return lights


def collect_colliders(world_nodes: dict[str, dict], project_root: Path) -> list[dict]:
    """CollisionShape3D nodes -> collider records for runtime mouse-ray picking
    (the translated MouseRaycast/InteractionManager flow). Each record carries the
    OWNING BODY path (Godot intersect_ray returns the PhysicsBody as `collider`),
    the shape's world transform, and the exact shape geometry: BoxShape3D size or
    the ConcavePolygonShape3D triangle soup."""
    shape_defs_by_scene: dict[str, dict[str, dict]] = {}

    def shape_defs(scene_rel: str) -> dict[str, dict]:
        cached = shape_defs_by_scene.get(scene_rel)
        if cached is not None:
            return cached
        defs: dict[str, dict] = {}
        scene_path = project_root / scene_rel
        if scene_path.exists():
            _, _, sections = parse_sections(scene_path)
            for section in sections:
                if section.get("kind") != "sub_resource":
                    continue
                stype = str(section.get("type", ""))
                if stype not in {"BoxShape3D", "ConcavePolygonShape3D", "SphereShape3D", "CapsuleShape3D", "CylinderShape3D"}:
                    continue
                d: dict = {"type": stype}
                for line in section.get("lines", []):
                    if line.startswith("size = "):
                        v = parse_vec3(line.split(" = ", 1)[1].strip())
                        if v is not None:
                            d["size"] = v
                    elif line.startswith("radius = "):
                        try:
                            d["radius"] = float(line.split(" = ", 1)[1])
                        except ValueError:
                            pass
                    elif line.startswith("height = "):
                        try:
                            d["height"] = float(line.split(" = ", 1)[1])
                        except ValueError:
                            pass
                    elif line.startswith("data = PackedVector3Array("):
                        payload = line[len("data = PackedVector3Array("):].rstrip(")")
                        floats: list[float] = []
                        ok = True
                        for tok in payload.split(","):
                            tok = tok.strip()
                            if not tok:
                                continue
                            try:
                                floats.append(float(tok))
                            except ValueError:
                                ok = False
                                break
                        if ok and len(floats) % 9 == 0:
                            d["data"] = floats
                defs[str(section.get("id", ""))] = d
        shape_defs_by_scene[scene_rel] = defs
        return defs

    colliders: list[dict] = []
    for path, node in world_nodes.items():
        if node.get("type") != "CollisionShape3D":
            continue
        shape_id = str(node.get("collision_shape_id", ""))
        if not shape_id:
            continue
        d = shape_defs(str(node.get("source_scene", ""))).get(shape_id)
        if not d:
            continue
        body_path = path.rsplit("/", 1)[0] if "/" in path else path
        rec = {
            "body_path": body_path,
            "shape_path": path,
            "transform": list(node.get("world_transform") or identity_transform()),
            "shape_type": d["type"],
            "size": d.get("size", [1.0, 1.0, 1.0]),
            "radius": d.get("radius", 0.5),
            "height": d.get("height", 2.0 if d["type"] in {"CapsuleShape3D", "CylinderShape3D"} else 1.0),
            "data": d.get("data", []),
        }
        colliders.append(rec)
    return colliders


def collect_speakers(world_nodes: dict[str, dict]) -> list[dict]:
    """AudioStreamPlayer(2D/3D) nodes -> speaker records so translated managers'
    AudioChannelHandle @exports bind to real runtime speakers with the exact
    stream/volume_db/pitch_scale from the scene."""
    speakers: list[dict] = []
    for path, node in world_nodes.items():
        if not str(node.get("type", "")).startswith("AudioStreamPlayer"):
            continue
        speakers.append({
            "path": path,
            "stream_path": str(node.get("stream_path", "")),
            "volume_db": float(node.get("volume_db", 0.0)),
            "pitch_scale": float(node.get("pitch_scale", 1.0)),
            "bus": str(node.get("bus", "")),
            "autoplay": bool(node.get("autoplay", False)),
        })
    return speakers


def fmt(values: list[float]) -> str:
    return " ".join(f"{v:.9g}" for v in values)


def layout_text(value: object) -> str:
    return (str(value).replace("\\", "\\\\").replace('"', '\\"')
            .replace("\r", "").replace("\n", "\\\\n"))


def binding_payload(kind: str, value: object) -> str:
    """Serialize one manager_bind / resource_prop payload for the layout file."""
    def q(s: object) -> str:
        # The layout is line-based: encode embedded newlines (dialogue line
        # breaks) so the loader's std::quoted read yields the 2-char sequence
        # \n, which parseBindingPayload decodes back to '\n'. Quotes and stray
        # backslashes are dropped (as the other writers already do), so \n is
        # the only escape and the decode is unambiguous.
        return (
            str(s)
            .replace('"', "")
            .replace("\\", "")
            .replace("\n", "\\\\n")
        )

    if kind in ("node", "string", "raw", "audio", "res", "packed_scene", "material", "texture"):
        return f'"{q(value)}"'
    if kind in ("node_array", "str_array", "audio_array", "res_array", "texture_array"):
        values = value if isinstance(value, list) else []
        quoted = " ".join(f'"{q(entry)}"' for entry in values)
        return f"{len(values)} {quoted}".rstrip()
    if kind == "vec3":
        vec = value if isinstance(value, list) else [0.0, 0.0, 0.0]
        return fmt(vec)
    if kind == "vec2":
        vec = value if isinstance(value, list) else [0.0, 0.0]
        return fmt(vec)
    if kind == "bool":
        return "1" if value else "0"
    if kind == "int":
        return str(int(value))
    if kind == "float":
        return f"{float(value):.9g}"
    if kind == "bool_array":
        values = value if isinstance(value, list) else []
        flags = " ".join("1" if entry else "0" for entry in values)
        return f"{len(values)} {flags}".rstrip()
    if kind == "float_array":
        values = value if isinstance(value, list) else []
        return f"{len(values)} {fmt(values)}".rstrip()
    if kind == "vec3_array":
        vecs = value if isinstance(value, list) else []
        flat = [component for vec in vecs for component in vec]
        return f"{len(vecs)} {fmt(flat)}".rstrip()
    return f'"{q(value)}"'


def main() -> None:
    args = parse_args()
    project_root = Path(__file__).resolve().parents[2]
    input_path = (project_root / args.input).resolve()
    try:
        input_rel = input_path.relative_to(project_root).as_posix()
    except Exception:
        input_rel = Path(args.input).as_posix()
    output_path = (project_root / args.output).resolve()
    mesh_dir = (project_root / args.mesh_dir).resolve()
    embedded_manifest = (project_root / args.embedded_manifest).resolve()

    camera, camera_manager, shakers, world_nodes, root_sections, root_ext_resources_by_id, root_ext_resources_by_path = parse_scene(
        path=input_path,
        scene_rel=input_rel,
        project_root=project_root,
    )

    mesh_mapping = load_embedded_manifest(embedded_manifest)
    instances, missing_mesh_ids, missing_mesh_files, mesh_node_count = collect_mesh_instances(
        world_nodes=world_nodes,
        mesh_mapping=mesh_mapping,
        mesh_dir=mesh_dir,
        camera_cull_mask=int(camera["cull_mask"]),
        embedded_prefix=args.embedded_prefix,
        project_root=project_root,
    )
    helper_nodes, helper_paths = collect_helper_nodes(world_nodes, instances)
    generic_nodes = collect_generic_nodes(world_nodes, instances, helper_paths)
    ui_nodes = collect_ui_nodes(world_nodes, scale_from_960=args.scale_from_960)
    lights = collect_lights(world_nodes)
    subres_by_id = {
        str(section.get("id", "")): section
        for section in root_sections
        if section.get("kind") == "sub_resource"
    }
    binding_ctx = {"ext": root_ext_resources_by_id, "subres": subres_by_id, "registry": {}, "root": project_root}
    managers = collect_manager_nodes(root_sections, root_ext_resources_by_id, binding_ctx, root_as_self=bool(args.scene_manifest))
    resources = collect_resource_records(binding_ctx)
    speakers = collect_speakers(world_nodes)
    colliders = collect_colliders(world_nodes, project_root)
    music_tracks = collect_music_tracks(root_sections, root_ext_resources_by_id, root_ext_resources_by_path)

    connection_records = []
    project_records = []
    if args.scene_manifest:
        from scene_signal_records import encode_argument, quote, read_connection_records, scalar
        try:
            manifest_path = Path(args.scene_manifest)
            connection_records = read_connection_records(manifest_path)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            ui_by_path={ui["path"]:ui for ui in ui_nodes}
            ui_factor=VIEWPORT_WIDTH/960.0 if args.scale_from_960 else 1.0
            for source_node in manifest["nodes"]:
                authored=source_node.get("control_layout")
                ui=ui_by_path.get(source_node["path"])
                if not authored or not ui: continue
                values=[*authored["anchors"],*[v*ui_factor for v in authored["offsets"]],*authored["grow"]]
                for language, minimum in authored["minimums"].items():
                    project_records.append("ui_layout "+quote(ui["path"])+" "+quote(language)+" "+" ".join(str(v) for v in [*values,*[v*ui_factor for v in minimum]]))
            speakers_by_path={speaker["path"]:speaker for speaker in speakers}
            for node in manifest["nodes"]:
                if node.get("speaker") is not None:
                    record={"path":node["path"],**node["speaker"]}
                    record["stream_path"]=normalize_res_path(record["stream_path"])
                    speakers_by_path[node["path"]]=record
            speakers=list(speakers_by_path.values())
            helpers_by_path = {entry["path"]: entry for entry in helper_nodes}
            for entry in manifest["nodes"]:
                if label := entry.get("label3d"):
                    helper = helpers_by_path.get(entry["path"])
                    if helper is None:
                        raise ValueError(f"Label3D missing from expanded helper tree: {entry['path']}")
                    label = dict(label)
                    label["font_path"] = normalize_res_path(label["font_path"])
                    helper["ui"].update(label)

            lights_by_path = {entry["path"]: entry for entry in lights}
            for entry in manifest["nodes"]:
                for render in entry.get("render_surfaces") or []:
                    surface=next((item for item in instances if item["source_path"]==entry["path"] and item["surface_index"]==render["surface"]),None)
                    if surface: project_records.append("mesh_render "+quote(surface["path"])+" "+str(render["cull_mode"])+" "+str(render["shading_mode"])+" "+str(render["transparency"])+" "+str(render.get("texture_filter",3))+" "+str(render.get("material_transparency",-1)))
                if light := entry.get("light"):
                    lights_by_path[entry["path"]].update(light)
            # Canonical node references come from the expanded Godot tree.
            # This also includes scripts inherited from PackedScene instances.
            manifest_res_counter = [0]
            environment_resources = {}
            def emit_environment(path, environment):
                project_records.append(f'node {quote(path)} "Resource" 1')
                fields = [quote(path), str(int(environment["enabled"]))]
                fields += [scalar(environment[key]) for key in ("brightness", "contrast", "saturation")]
                fields += [str(environment["background_mode"])]
                fields += [scalar(v) for v in environment["background"]["components"]]
                fields += [scalar(v) for v in environment.get("ambient_color", [0, 0, 0])]
                fields += [scalar(environment.get("ambient_energy", 0)), scalar(environment.get("exposure", 1)), str(environment.get("tonemap_mode", 3))]
                project_records.append("environment " + " ".join(fields))
                fog = [quote(path), str(int(environment.get("fog_enabled", False))), scalar(environment.get("fog_density", .01))]
                fog += [scalar(v) for v in environment.get("fog_color", [.5, .6, .7])]
                fog += [scalar(environment.get(k, d)) for k, d in (("fog_energy", 1), ("fog_height", 0), ("fog_height_density", 0))]
                project_records.append("environment_fog " + " ".join(fog))
                if panorama := environment.get("sky_panorama"):
                    sky = [quote(path), quote(runtime_texture_name(panorama, project_root)), scalar(environment.get("sky_energy", 1))]
                    sky += [scalar(v) for v in environment.get("sky_rotation", [0, 0, 0])]
                    project_records.append("environment_sky " + " ".join(sky))
            def convert_manifest_value(value, allow_raw: bool):
                if value is None:
                    return None
                if isinstance(value, bool): return ("bool", value)
                if isinstance(value, int): return ("int", value)
                if isinstance(value, float): return ("float", value)
                if isinstance(value, str): return ("string", value)
                if isinstance(value, dict) and value.get("type") == "Environment" and value.get("environment"):
                    key = value.get("resource") or json.dumps(value["environment"], sort_keys=True)
                    if key not in environment_resources:
                        path = f"__environment_resources/{len(environment_resources)}"
                        environment_resources[key] = path
                        emit_environment(path, value["environment"])
                    return ("node", environment_resources[key])
                if isinstance(value, dict) and value.get("type") == "Vector2":
                    return ("vec2", list(value.get("components", [0.0, 0.0]))[:2])
                if isinstance(value, dict) and value.get("type") == "Vector3":
                    return ("vec3", list(value.get("components", [0.0, 0.0, 0.0]))[:3])
                if isinstance(value, dict) and value.get("type") == "Color":
                    return ("raw", "Color(" + ",".join(str(c) for c in value.get("components", [1, 1, 1, 1])) + ")")
                if isinstance(value, dict) and value.get("type") == "Node":
                    return ("node", value["path"])
                if isinstance(value, dict) and value.get("type") == "PackedScene":
                    return ("packed_scene", normalize_res_path(value.get("resource", "")))
                if isinstance(value, dict) and value.get("type", "").startswith("AudioStream"):
                    return ("audio", normalize_res_path(value.get("resource", "")))
                if isinstance(value, dict) and "Texture" in value.get("type", ""):
                    res = normalize_res_path(value.get("resource", ""))
                    return ("texture", runtime_texture_name(res, project_root) if res else "")
                if isinstance(value, dict) and value.get("script"):
                    rscript = normalize_res_path(str(value.get("script", "")))
                    if rscript.startswith("scripts/") or rscript.startswith("multiplayer/scripts/"):
                        manifest_res_counter[0] += 1
                        rid = f"ManifestRes_{manifest_res_counter[0]}"
                        props = []
                        for rfield, rval in (value.get("exports") or {}).items():
                            conv = convert_manifest_value(rval, allow_raw=True)
                            if conv is not None:
                                props.append({"field": rfield, "kind": conv[0], "value": conv[1]})
                        resources.append({"id": rid, "script_path": rscript, "props": props})
                        return ("res", rid)
                if isinstance(value, dict) and value.get("type") == "Array":
                    items = value.get("items", [])
                    if not items:
                        return None
                    if all(item is None or (isinstance(item, dict) and item.get("type") == "Node") for item in items):
                        return ("node_array", [item["path"] if item is not None else "" for item in items])
                    if all(isinstance(item, bool) for item in items):
                        return ("bool_array", items)
                    if all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in items):
                        return ("float_array", [float(item) for item in items])
                    if all(isinstance(item, str) for item in items):
                        return ("str_array", items)
                    if all(isinstance(item, dict) and item.get("type") == "Vector3" for item in items):
                        return ("vec3_array", [list(item.get("components", [0, 0, 0]))[:3] for item in items])
                    if all(item is None or (isinstance(item, dict) and item.get("type", "").startswith("AudioStream")) for item in items):
                        return ("audio_array", [normalize_res_path(item.get("resource", "")) if item else "" for item in items])
                    if all(item is None or (isinstance(item, dict) and "Texture" in item.get("type", "")) for item in items):
                        return ("texture_array", [runtime_texture_name(normalize_res_path(item.get("resource", "")), project_root) if (item and item.get("resource")) else "" for item in items])
                    if any(isinstance(item, dict) and item.get("script") for item in items):
                        rids = []
                        for item in items:
                            if isinstance(item, dict) and item.get("script"):
                                conv = convert_manifest_value(item, allow_raw=True)
                                if conv and conv[0] == "res":
                                    rids.append(conv[1])
                        if rids:
                            return ("res_array", rids)
                    if allow_raw:
                        return ("raw", str(value.get("type", "Array")))
                    return None
                if isinstance(value, dict) and allow_raw:
                    return ("raw", str(value.get("resource") or value.get("type") or ""))
                return None

            known = {manager["path"]: manager for manager in managers}
            for node in manifest["nodes"]:
                script = normalize_res_path(node["script"])
                if not script:
                    continue
                manager = known.get(node["path"])
                inherited = manager is None
                if manager is not None:
                    manager["type"] = node["type"]
                if inherited:
                    manager = {"path": node["path"], "type": node["type"], "script_path": script, "bindings": []}
                existing_by_field = {b["field"]: b for b in manager["bindings"]}
                for field, value in node.get("exports", {}).items():
                    if value is None:
                        manager["bindings"] = [binding for binding in manager["bindings"] if binding["field"] != field]
                        continue
                    prev = existing_by_field.get(field)
                    # Preserve structured .tscn resource/material bindings when manifest would downgrade to raw.
                    if not inherited and prev and prev["kind"] in ("res", "res_array", "material"):
                        continue
                    conv = convert_manifest_value(value, allow_raw=inherited)
                    if conv is None:
                        if inherited and not (isinstance(value, dict) and value.get("type") == "Array" and not value.get("items")):
                            raise ValueError(f"{node['path']}:{field}: unsupported inherited export {value!r}")
                        continue
                    kind, cval = conv
                    manager["bindings"] = [binding for binding in manager["bindings"] if binding["field"] != field]
                    manager["bindings"].append({"field": field, "kind": kind, "value": cval})
                if inherited:
                    managers.append(manager)
                    known[node["path"]] = manager
            # ArrayMesh uses Godot's clockwise winding. The private packed-format
            # decoder used to reconstruct the opposite normals; preserve Godot's
            # authored smooth normals instead of guessing their orientation.
            import struct
            normal_meshes = set()
            for record in manifest.get("source_normals", []):
                surface = next((entry for entry in instances if entry["source_path"]==record["owner"] and entry["surface_index"]==record["surface"]), None)
                if surface is None: raise ValueError(f"Missing normal surface: {record['owner']}")
                mesh_path = mesh_dir / surface["mesh_file"]
                if mesh_path in normal_meshes: continue
                normal_meshes.add(mesh_path)
                normal_data = Path(record["file"]).read_bytes()
                vertex_count, = struct.unpack_from(">I", normal_data)
                mesh_data = bytearray(mesh_path.read_bytes())
                actual_count, = struct.unpack_from(">I", mesh_data)
                if vertex_count != actual_count or len(normal_data) != 4 + vertex_count*12:
                    raise ValueError(f"Authored normal count mismatch: {surface['path']}: {vertex_count} != {actual_count}")
                for index in range(vertex_count):
                    mesh_data[32+index*36+20:32+index*36+32] = normal_data[4+index*12:4+(index+1)*12]
                if surface["mesh_file"].startswith("glb_local__") and (pos_file := record.get("positions_file")):
                    pos_data = Path(pos_file).read_bytes()
                    if len(pos_data) != vertex_count * 12:
                        raise ValueError("Authored position count mismatch")
                    mn = [1e30, 1e30, 1e30]
                    mx = [-1e30, -1e30, -1e30]
                    for index in range(vertex_count):
                        chunk = pos_data[index*12:(index+1)*12]
                        mesh_data[32+index*36:32+index*36+12] = chunk
                        px, py, pz = struct.unpack(">fff", chunk)
                        if px < mn[0]: mn[0] = px
                        if py < mn[1]: mn[1] = py
                        if pz < mn[2]: mn[2] = pz
                        if px > mx[0]: mx[0] = px
                        if py > mx[1]: mx[1] = py
                        if pz > mx[2]: mx[2] = pz
                    struct.pack_into(">ffffff", mesh_data, 8, mn[0], mn[1], mn[2], mx[0], mx[1], mx[2])
                    if idx_file := record.get("indices_file"):
                        idx_data = Path(idx_file).read_bytes()
                        idx_count = len(idx_data) // 2
                        struct.pack_into(">I", mesh_data, 4, idx_count)
                        idx_offset = 32 + vertex_count * 36
                        mesh_data = bytearray(mesh_data[:idx_offset]) + bytearray(idx_data)
                if uv_file := record.get("uv_file"):
                    uv_data=Path(uv_file).read_bytes()
                    if len(uv_data)!=vertex_count*8: raise ValueError("Authored UV count mismatch")
                    for index in range(vertex_count):
                        mesh_data[32+index*36+12:32+index*36+20]=uv_data[index*8:(index+1)*8]
                mesh_path.write_bytes(mesh_data)
            if normal_meshes: print(f"[Godot normals] {len(normal_meshes)} surfaces restored")
            for skin in manifest.get("skins", []):
                surface = next((entry for entry in instances if entry["source_path"]==skin["owner"] and entry["surface_index"]==skin["surface"]), None)
                if surface is None:
                    raise ValueError(f"Skin surface has no exported geometry: {skin['owner']} / {skin['surface']}")
                fields=[quote(surface["path"]),quote(skin["file"]),quote(skin["skeleton"]),str(len(skin["binds"]))]
                for bind in skin["binds"]:
                    fields += [quote(bind["bone"])] + [scalar(value) for value in bind["transform"]]
                project_records.append("skinned_mesh " + " ".join(fields))
            for attachment in manifest.get("bone_attachments", []):
                project_records.append("bone_attachment " + " ".join(quote(attachment[key]) for key in ("path","skeleton","bone")))
            for pose in manifest.get("bone_poses", []):
                fields=[quote(pose["skeleton"]),quote(pose["bone"])] + [scalar(value) for value in pose["transform"]]
                project_records.append("bone_pose " + " ".join(fields))
            for node in manifest["nodes"]:
                if physics := node.get("physics"):
                    project_records.append("physics_state " + quote(node["path"]) + f" {physics['layer']} {physics['mask']} {int(physics['disabled'])}")
                if particles := node.get("particles"):
                    particles=dict(particles)
                    particles["texture"]=runtime_texture_name(particles["texture"],project_root)
                    project_records.append("particle " + quote(node["path"]) + " " + quote(json.dumps(particles,separators=(",",":"))))
                if environment := node.get("environment"):
                    fields = [quote(node["path"]), str(int(environment["enabled"]))]
                    fields += [scalar(environment[key]) for key in ("brightness", "contrast", "saturation")]
                    fields += [str(environment["background_mode"])]
                    fields += [scalar(value) for value in environment["background"]["components"]]
                    fields += [scalar(value) for value in environment.get("ambient_color", [0, 0, 0])]
                    fields += [scalar(environment.get("ambient_energy", 0)), scalar(environment.get("exposure", 1)), str(environment.get("tonemap_mode", 3))]
                    project_records.append("environment " + " ".join(fields))
                    fog = [quote(node["path"]),str(int(environment.get("fog_enabled",False))),scalar(environment.get("fog_density",.01))]
                    fog += [scalar(value) for value in environment.get("fog_color",[.5,.6,.7])]
                    fog += [scalar(environment.get(key,default)) for key,default in (("fog_energy",1),("fog_height",0),("fog_height_density",0))]
                    project_records.append("environment_fog " + " ".join(fog))
                    if panorama := environment.get("sky_panorama"):
                        sky = [quote(node["path"]), quote(runtime_texture_name(panorama, project_root)), scalar(environment.get("sky_energy", 1))]
                        sky += [scalar(v) for v in environment.get("sky_rotation", [0,0,0])]
                        project_records.append("environment_sky " + " ".join(sky))
            for bus in manifest.get("audio_buses", []):
                fields = [quote(bus["name"]), quote(bus["send"]), scalar(bus["volume_db"]), str(int(bus["mute"]))]
                project_records.append("audio_bus " + " ".join(fields))
            for effect in manifest.get("audio_low_pass", []):
                fields = (str(effect["bus"]), str(effect["slot"]), scalar(effect["cutoff"]),
                          scalar(effect["resonance"]), str(int(effect["enabled"])))
                project_records.append("audio_low_pass " + " ".join(fields))
            for property in manifest.get("audio_server_properties", []):
                fields = [quote(property[key]) for key in ("name", "class_name", "hint_string")]
                fields.extend(str(property[key]) for key in ("type", "hint", "usage"))
                project_records.append("audio_server_property " + " ".join(fields))
            for name, value in manifest.get("project_settings", {}).items():
                if isinstance(value, float):
                    if not math.isfinite(value):
                        continue
                    encoded = f"double {value:.17g}"
                elif type(value) is int and not -(2**31) <= value < 2**31:
                    encoded = f"int64 {value}"
                elif isinstance(value, str) and any(character in value for character in "\r\n\0"):
                    continue
                else:
                    encoded = encode_argument(value)
                project_records.append(f"project_setting {quote(name)} {encoded}")
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise SystemExit(f"{args.scene_manifest}: {error}") from error

    # Inherited scene exports are already absolute resource URIs. Resolve their
    # source resource types as well as direct ExtResource/SubResource syntax.
    material_source_cache={}
    for manager in managers:
        for binding in manager["bindings"]:
            if binding["kind"] != "raw" or not isinstance(binding["value"], str): continue
            uri=binding["value"]
            if not uri.startswith("res://"): continue
            file_name, separator, sub_id=normalize_res_path(uri).partition("::")
            if not (file_name.endswith(".tres") or (separator and file_name.endswith(".tscn"))): continue
            material_file=project_root/file_name
            if not material_file.is_file(): continue
            if file_name not in material_source_cache:
                material_source_cache[file_name]=(*parse_sections(material_file),material_file.read_text())
            ext, _, sections, source=material_source_cache[file_name]
            if separator:
                section=next((r for r in sections if r.get("id")==sub_id), {})
                if section.get("type") != "StandardMaterial3D": continue
                lines=section.get("lines", [])
            else:
                if not source.startswith('[gd_resource type="StandardMaterial3D"'): continue
                lines=source.split("[resource]",1)[-1].splitlines()
            binding["kind"]="material"
            binding["value"]=register_material(binding_ctx,normalize_res_path(uri),lines,ext)

    primitive_overrides = collect_primitive_overrides(instances, world_nodes, input_rel, binding_ctx)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as fh:
        fh.write("# OpenBR Wii U runtime layout v4\n")
        fh.write(f"# Generated from {args.input}\n")
        for record in connection_records + project_records:
            if not record.startswith("ui_layout "): fh.write(record + "\n")
        fh.write(f"camera_fov {camera['fov']:.9g}\n")
        fh.write(f"camera_near {camera['near']:.9g}\n")
        fh.write(f"camera_far {camera['far']:.9g}\n")
        fh.write(f"camera_cull_mask {int(camera['cull_mask'])}\n")
        fh.write("camera_transform " + fmt(camera["transform"]) + "\n")
        fh.write(f"camera_lerp_dur {camera_manager['dur']:.9g}\n")
        fh.write(f"camera_pan_sound {1 if camera_manager['is_playing_sound'] else 0}\n")
        fh.write(f"camera_shaker_intensity {shakers['camera_intensity']:.9g}\n")
        fh.write(f"camera_shaker_duration {shakers['camera_duration']:.9g}\n")
        fh.write(f"text_shaker_delay {shakers['text_delay']:.9g}\n")
        fh.write(f"text_shaker_offset1 {shakers['text_offset1']:.9g}\n")
        fh.write(f"text_shaker_offset2 {shakers['text_offset2']:.9g}\n")
        fh.write(f"shotgun_shaker_delay {shakers['shotgun_delay']:.9g}\n")
        fh.write(f"shotgun_shaker_offset1 {shakers['shotgun_offset1']:.9g}\n")
        fh.write(f"shotgun_shaker_offset2 {shakers['shotgun_offset2']:.9g}\n")
        for socket in camera_manager["sockets"]:
            socket_name = socket["name"].replace('"', "")
            values = socket["pos"] + socket["rot"] + [socket["fov"]]
            fh.write(f'camera_socket "{socket_name}" {fmt(values)}\n')
        fh.write("\n")
        for node in generic_nodes:
            path = node["path"].replace('"', "")
            node_type = str(node["type"]).replace('"', "")
            fh.write(
                f'node "{path}" "{node_type}" {1 if node["visible"] else 0}\n'
            )
        for ui in ui_nodes:
            path = ui["path"].replace('"', "")
            node_type = str(ui["type"]).replace('"', "")
            rect_values = ui["rect"] + ui["scale"] + ui["pivot_offset"] + [ui["rotation"]]
            modulate_values = ui["modulate"] + ui["self_modulate"] + ui["color"] + ui["font_color"]
            fh.write(
                f'ui_node "{path}" "{node_type}" {1 if ui["visible"] else 0} {fmt(rect_values)} {fmt(modulate_values)} '
                f'{ui["font_size"]} {ui["horizontal_alignment"]} {ui["vertical_alignment"]} '
                f'"{ui["texture_path"].replace(chr(34), "")}" "{layout_text(ui["text"])}" "{ui["font_path"].replace(chr(34), "")}" '
                f'{ui["z_index"]} {ui["mouse_filter"]} {ui["focus_mode"]} {int(ui["disabled"])} '
                f'{ui["max_lines_visible"]} {ui["visible_characters"]} {ui["visible_ratio"]:.9g} '
                f'{fmt(ui["patch_margins"])} {ui["patch_scale"]:.9g} {int(ui["patch_draw_center"])}\n' 
            )
        for record in project_records:
            if record.startswith("ui_layout "): fh.write(record + "\n")
        for manager in managers:
            manager_path = manager["path"].replace('"', "")
            manager_type = manager["type"].replace('"', "")
            script_path = manager["script_path"].replace('"', "")
            fh.write(f'manager "{manager_path}" "{manager_type}" "{script_path}"\n')
            for binding in manager["bindings"]:
                field = str(binding["field"]).replace('"', "")
                kind = str(binding["kind"]).replace('"', "")
                fh.write(
                    f'manager_bind "{manager_path}" "{kind}" "{field}" '
                    f'{binding_payload(kind, binding["value"])}\n'
                )
        for res in resources:
            res_id = str(res["id"]).replace('"', "")
            script_path = str(res["script_path"]).replace('"', "")
            fh.write(f'resource "{res_id}" "{script_path}"\n')
            for prop in res["props"]:
                field = str(prop["field"]).replace('"', "")
                kind = str(prop["kind"]).replace('"', "")
                fh.write(
                    f'resource_prop "{res_id}" "{kind}" "{field}" '
                    f'{binding_payload(kind, prop["value"])}\n'
                )
        for key, mat in binding_ctx.get("materials", {}).items():
            fh.write(f'material "{key}" {fmt(mat["albedo"])} {fmt(mat["emission"])} '
                     f'{int(mat["emission_enabled"])} {mat["energy"]} {mat["metallic"]} '
                     f'{mat["roughness"]} {mat["transparency"]} "{mat["texture"]}" {mat["depth_draw_mode"]}\n')
        for sp in speakers:
            fh.write(
                f'speaker "{str(sp["path"]).replace(chr(34), "")}" '
                f'"{str(sp["stream_path"]).replace(chr(34), "")}" '
                f'{float(sp["volume_db"]):.9g} {float(sp["pitch_scale"]):.9g} '
                f'"{str(sp["bus"]).replace(chr(34), "")}" {1 if sp["autoplay"] else 0} {int(sp.get("looping",False))} {int(sp.get("max_polyphony",1))}\n'
            )
        for col in colliders:
            body = str(col["body_path"]).replace('"', "")
            shape = quote(col["shape_path"])
            tr = fmt(col["transform"])
            st = col["shape_type"]
            if st == "BoxShape3D":
                fh.write(f'collider "{body}" "box" {tr} {fmt(col["size"])} {shape}\n')
            elif st == "SphereShape3D":
                fh.write(f'collider "{body}" "sphere" {tr} {col["radius"]:.9g} {shape}\n')
            elif st == "CapsuleShape3D":
                fh.write(f'collider "{body}" "capsule" {tr} {col["radius"]:.9g} {col["height"]:.9g} {shape}\n')
            elif st == "CylinderShape3D":
                fh.write(f'collider "{body}" "cylinder" {tr} {col["radius"]:.9g} {col["height"]:.9g} {shape}\n')
            elif st == "ConcavePolygonShape3D" and col["data"]:
                fh.write(f'collider "{body}" "concave" {tr} {len(col["data"])} {fmt(col["data"])} {shape}\n')
        for track in music_tracks:
            fh.write(
                f'music_track {int(track["batch_index"])} '
                f'{float(track["bpm_increment"]):.9g} '
                f'{float(track["default_low_pass_hz"]):.9g} '
                f'"{str(track["audio_path"]).replace(chr(34), "")}" '
                f'"{str(track["audio_second_path"]).replace(chr(34), "")}" '
                f'"{str(track["track_name"]).replace(chr(34), "")}"\n'
            )
        for node in helper_nodes:
            path = node["path"].replace('"', "")
            node_type = str(node.get("type", "")).replace('"', "")
            if node_type == "Label3D":
                ui = dict(node.get("ui", {}))
                modulate = list(ui.get("modulate", [1.0, 1.0, 1.0, 1.0]))
                font_color = list(ui.get("font_color", [1.0, 1.0, 1.0, 1.0]))
                text = layout_text(ui.get("text", ""))
                font_path = str(ui.get("font_path", "")).replace('"', "")
                font_size = int(ui.get("font_size", 16))
                fh.write(
                    f'node3d "{path}" {fmt(node["transform"])} {1 if node["visible"] else 0} '
                    f'"{node_type}" "{text}" "{font_path}" {font_size} {fmt(modulate)} {fmt(font_color)} '
                    f'{ui.get("pixel_size", 0.005):.9g} {ui.get("horizontal_alignment", 1)} {ui.get("vertical_alignment", 1)} '
                    f'{ui.get("line_spacing", 0):.9g} {int(ui.get("shaded", False))} {int(ui.get("no_depth_test", False))} '
                    f'{float(ui.get("transparency", 0.0)):.9g}\n'
                )
            else:
                fh.write(
                    f'node3d "{path}" {fmt(node["transform"])} {1 if node["visible"] else 0}\n'
                )
        for inst in instances:
            path = inst["path"].replace('"', "")
            mesh_file = inst["mesh_file"]
            tr = inst["transform"]
            layers = inst["layers"]
            visible = inst["visible"]
            override_tex = inst.get("override_texture", "")
            blend_mode = int(inst.get("blend_mode", 0))
            if override_tex:
                fh.write(
                    f'mesh_instance "{path}" "{mesh_file}" {fmt(tr)} {layers} {1 if visible else 0} "{override_tex}" {blend_mode}\n'
                )
            else:
                fh.write(
                    f'mesh_instance "{path}" "{mesh_file}" {fmt(tr)} {layers} {1 if visible else 0}\n'
                )

        for inst in instances:
            fh.write(f'mesh_surface "{inst["path"]}" "{inst["surface_owner"]}" {inst["surface_index"]}\n')
        # Materials referenced by scripts must be the SAME resources as those on
        # the visible surfaces (DoN display, colourblind shells, splatters, etc.).
        # Only link resources already exported for scripts; untouched baked meshes
        # keep their established renderer path.
        for inst in instances:
            if inst["path"] in primitive_overrides:
                fh.write(f'mesh_material "{inst["path"]}" "{primitive_overrides[inst["path"]]}" 1\n')
                continue
            node = world_nodes.get(inst["source_path"], {})
            if node.get("source_scene") != input_rel:
                continue
            # Script-linked surface materials already carry the source shader/
            # emission result in their converted vertex colours. Keep that path
            # until mutable emission is represented separately in the renderer.
            # The fading barrel and menu void primitive require the authored
            # override resource itself (the former is animated by its manager).
            use_override = (input_rel == "scenes/menu.tscn" or
                            inst["source_path"].endswith("/shotgun cut segment"))
            override = node.get("material_override_ref", "") if use_override else ""
            material_ref = override
            if not material_ref:
                mesh = subres_by_id.get(node.get("mesh_subresource", ""), {})
                text = "\n".join(mesh.get("lines", []))
                if mesh.get("type") == "ArrayMesh":
                    refs = re.findall(r'"material":\s*((?:SubResource|ExtResource)\("[^"]+"\))', text)
                    index = inst["surface_index"]
                    if index < len(refs):
                        material_ref = refs[index]
                else:
                    match = re.search(r'^material = (.+)$', text, re.M)
                    material_ref = match.group(1) if match else ""
            key = ""
            sub = SUBRESOURCE_VAL_RE.match(material_ref)
            ext = EXTRESOURCE_VAL_RE.match(material_ref)
            if sub:
                key = sub.group(1)
            elif ext:
                key = normalize_res_path(root_ext_resources_by_id.get(ext.group(1), {}).get("path", ""))
            if key in binding_ctx.get("materials", {}):
                fh.write(f'mesh_material "{inst["path"]}" "{key}" {int(bool(override))}\n')

        # Preserve source sibling order. get_child(0/1) is part of item scripts.
        child_orders: dict[str, list[str]] = {}
        for section in root_sections:
            if section.get("kind") != "node" or "parent" not in section:
                continue
            parent = normalize_parent(str(section["parent"]))
            child_orders.setdefault(parent, []).append(str(section["name"]))
        for parent, names in child_orders.items():
            fh.write(f'child_order "{parent}" {len(names)} ' + " ".join(f'"{n}"' for n in names) + "\n")

        # Per-mesh Godot visibility_range_end (HLOD distance cull). Emitted as separate
        # lines (robust: older loaders ignore them) keyed by the instance path; the runtime
        # hides each mesh once the camera is beyond this distance.
        for inst in instances:
            vre = float(inst.get("visibility_range_end", 0.0) or 0.0)
            if vre > 0.0:
                path = inst["path"].replace('"', "")
                fh.write(f'visrange "{path}" {vre:.9g}\n')

        # OmniLight3D records (Phase D dynamic lighting). World-space position, light
        # colour, energy, omni_range, omni_attenuation, and the authored visibility.
        # Runtime applies PipelineManager's GL energy tweaks; here we stay faithful.
        for lt in lights:
            p = lt["pos"]
            c = lt["color"]
            path = lt["path"].replace('"', "")
            fh.write(
                f'light "{path}" {p[0]:.6g} {p[1]:.6g} {p[2]:.6g} '
                f'{c[0]:.6g} {c[1]:.6g} {c[2]:.6g} '
                f'{lt["energy"]:.6g} {lt["range"]:.6g} {lt["attenuation"]:.6g} '
                f'{1 if lt["visible"] else 0} {lt.get("cull_mask", 4294967295)} {int(lt.get("negative", False))} {int(lt.get("shadow", False))} {int(lt.get("directional", False))} '
                + " ".join(f"{v:.9g}" for v in lt.get("direction", [0,0,1])) + "\n"
            )

    print(f"[extract_main_layout] output={output_path}")
    print(f"[extract_main_layout] mesh_nodes={mesh_node_count}")
    print(f"[extract_main_layout] generic_nodes={len(generic_nodes)}")
    print(f"[extract_main_layout] ui_nodes={len(ui_nodes)}")
    print(f"[extract_main_layout] managers={len(managers)}")
    print(f"[extract_main_layout] music_tracks={len(music_tracks)}")
    print(f"[extract_main_layout] resources={len(resources)}")
    print(f"[extract_main_layout] helper_nodes={len(helper_nodes)}")
    print(f"[extract_main_layout] instances={len(instances)}")
    print(f"[extract_main_layout] camera_sockets={len(camera_manager['sockets'])}")
    if missing_mesh_ids:
        uniq_ids = sorted(set(missing_mesh_ids))
        print(f"[extract_main_layout] missing_mesh_ids={len(uniq_ids)}")
        for mesh_id in uniq_ids[:20]:
            print(f"  - {mesh_id}")
        if len(uniq_ids) > 20:
            print(f"  ... and {len(uniq_ids) - 20} more")
    if missing_mesh_files:
        uniq_files = sorted(set(missing_mesh_files))
        print(f"[extract_main_layout] missing_mesh_files={len(uniq_files)}")
        for mesh in uniq_files[:20]:
            print(f"  - {mesh}")
        if len(uniq_files) > 20:
            print(f"  ... and {len(uniq_files) - 20} more")


if __name__ == "__main__":
    main()
