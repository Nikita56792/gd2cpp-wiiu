#!/usr/bin/env python3
"""Convert Mesh subresources from scenes/main.tscn into runtime .mesh files."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import re
import struct
import time
from pathlib import Path

import numpy as np
from PIL import Image

EXT_RESOURCE_RE = re.compile(r'^\[ext_resource type="([^"]+)" .* path="([^"]+)" id="([^"]+)"\]$')
SUB_RESOURCE_RE = re.compile(r'^\[sub_resource type="([^"]+)" id="([^"]+)"\]$')
NODE_HEADER_RE = re.compile(r"^\[node\s+(.*)\]$")
NODE_ATTR_RE = re.compile(r'(\w+)=(?:"([^"]*)"|([^\s\]]+))')
EXTRESOURCE_VAL_RE = re.compile(r'^ExtResource\("([^"]+)"\)$')
MESH_SUB_RE = re.compile(r'^mesh = SubResource\("([^"]+)"\)$')
MATERIAL_SUB_RE = re.compile(r'^material = SubResource\("([^"]+)"\)$')
VEC2_RE = re.compile(r'^Vector2\((.*)\)$')
VEC3_RE = re.compile(r'^Vector3\((.*)\)$')
COLOR_RE = re.compile(r'^Color\((.*)\)$')


SUPPORTED_TYPES = {
    "ArrayMesh",
    "PlaneMesh",
    "BoxMesh",
    "CylinderMesh",
    "QuadMesh",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Convert mesh subresources from main.tscn")
    parser.add_argument("--scene", default="scenes/main.tscn", help="Input scene (.tscn)")
    parser.add_argument(
        "--mesh-id",
        action="append",
        default=[],
        help="Subresource mesh id to convert (repeatable). If omitted, all MeshInstance3D subresource meshes are converted.",
    )
    parser.add_argument(
        "--output-dir",
        default="ports/wiiu/content/assets/meshes",
        help="Output directory for runtime .mesh files",
    )
    parser.add_argument(
        "--texture-dir",
        default="ports/wiiu/content/assets/textures",
        help="Texture directory used by runtime",
    )
    parser.add_argument(
        "--textures-manifest",
        default="tools/wiiu_port/build/textures_manifest.json",
        help="Texture conversion manifest",
    )
    parser.add_argument(
        "--manifest",
        default="tools/wiiu_port/build/embedded_meshes_manifest.json",
        help="Output manifest with mapping mesh_subresource_id -> runtime mesh files",
    )
    parser.add_argument(
        "--prefix",
        default="embedded__main",
        help="Output mesh filename prefix",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print every converted mesh record",
    )
    return parser.parse_args()


def normalize_res_path(path: str) -> str:
    if path.startswith("res://"):
        return path[len("res://"):]
    return path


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


def parse_sections(path: Path) -> tuple[dict[str, dict], dict[str, dict], list[dict]]:
    ext_resources: dict[str, dict] = {}
    sub_resources: dict[str, dict] = {}
    node_sections: list[dict] = []

    current: dict | None = None

    with path.open("r", encoding="utf-8", errors="ignore") as fh:
        for raw in fh:
            line = raw.rstrip("\n")
            stripped = line.strip()

            ext_match = EXT_RESOURCE_RE.match(stripped)
            if ext_match:
                ext_resources[ext_match.group(3)] = {
                    "type": ext_match.group(1),
                    "path": ext_match.group(2),
                }

            if stripped.startswith("["):
                if current is not None:
                    if current["kind"] == "sub_resource":
                        sub_resources[current["id"]] = current
                    elif current["kind"] == "node":
                        node_sections.append(current)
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
        if current["kind"] == "sub_resource":
            sub_resources[current["id"]] = current
        elif current["kind"] == "node":
            node_sections.append(current)

    return ext_resources, sub_resources, node_sections


def collect_referenced_mesh_ids(nodes: list[dict]) -> list[str]:
    mesh_ids: list[str] = []
    seen: set[str] = set()

    for node in nodes:
        if node.get("type") != "MeshInstance3D":
            continue
        mesh_id = ""
        for line in node.get("lines", []):
            m = MESH_SUB_RE.match(line)
            if m:
                mesh_id = m.group(1)
                break
        if not mesh_id or mesh_id in seen:
            continue
        seen.add(mesh_id)
        mesh_ids.append(mesh_id)

    return mesh_ids


def scene_hash(scene_rel: str) -> str:
    return hashlib.sha1(scene_rel.encode("utf-8", errors="ignore")).hexdigest()[:8]


def collect_scene_tree(
    scene_rel: str,
    project_root: Path,
    parsed_scenes: dict[str, dict],
    order: list[str],
    stack: set[str],
) -> None:
    if scene_rel in parsed_scenes:
        return
    if scene_rel in stack:
        return

    scene_path = (project_root / scene_rel).resolve()
    if not scene_path.exists():
        return

    stack.add(scene_rel)
    try:
        ext_resources, sub_resources, node_sections = parse_sections(scene_path)
        parsed_scenes[scene_rel] = {
            "scene_path": scene_path,
            "ext_resources": ext_resources,
            "sub_resources": sub_resources,
            "node_sections": node_sections,
        }
        order.append(scene_rel)

        for node in node_sections:
            inst_id = str(node.get("instance_ext_id", ""))
            if not inst_id:
                continue
            ext = ext_resources.get(inst_id)
            if not ext or ext.get("type") != "PackedScene":
                continue
            child_rel = normalize_res_path(str(ext.get("path", "")))
            if not child_rel:
                continue
            collect_scene_tree(
                scene_rel=child_rel,
                project_root=project_root,
                parsed_scenes=parsed_scenes,
                order=order,
                stack=stack,
            )
    finally:
        stack.remove(scene_rel)


def split_surface_dicts(raw_surfaces: str) -> list[str]:
    blocks: list[str] = []
    depth = 0
    start = -1
    in_str = False
    escape = False

    for i, ch in enumerate(raw_surfaces):
        if escape:
            escape = False
            continue
        if ch == "\\":
            escape = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if in_str:
            continue

        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
            continue
        if ch == "}":
            depth -= 1
            if depth == 0 and start >= 0:
                blocks.append(raw_surfaces[start : i + 1])
                start = -1

    return blocks


def parse_arraymesh_surfaces(section_lines: list[str]) -> list[dict]:
    joined = "\n".join(section_lines)
    marker = "_surfaces = ["
    marker_pos = joined.find(marker)
    if marker_pos < 0:
        return []

    open_pos = joined.find("[", marker_pos)
    if open_pos < 0:
        return []

    depth = 0
    in_str = False
    escape = False
    close_pos = -1
    for i in range(open_pos, len(joined)):
        ch = joined[i]
        if escape:
            escape = False
            continue
        if ch == "\\":
            escape = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                close_pos = i
                break

    if close_pos < 0:
        return []

    surfaces_blob = joined[open_pos + 1 : close_pos]
    out: list[dict] = []
    for block in split_surface_dicts(surfaces_blob):
        vc_match = re.search(r'"vertex_count":\s*(\d+)', block)
        ic_match = re.search(r'"index_count":\s*(\d+)', block)
        vd_match = re.search(r'"vertex_data":\s*PackedByteArray\("([^"]*)"\)', block, flags=re.S)
        id_match = re.search(r'"index_data":\s*PackedByteArray\("([^"]*)"\)', block, flags=re.S)
        if not vc_match or not ic_match or not vd_match or not id_match:
            continue

        ad_match = re.search(r'"attribute_data":\s*PackedByteArray\("([^"]*)"\)', block, flags=re.S)
        mat_match = re.search(r'"material":\s*SubResource\("([^"]+)"\)', block)

        out.append(
            {
                "vertex_count": int(vc_match.group(1)),
                "index_count": int(ic_match.group(1)),
                "vertex_data": base64.b64decode(vd_match.group(1)),
                "attribute_data": base64.b64decode(ad_match.group(1)) if ad_match else b"",
                "index_data": base64.b64decode(id_match.group(1)),
                "material_id": mat_match.group(1) if mat_match else "",
            }
        )

    return out


def parse_vec2(text: str) -> list[float] | None:
    m = VEC2_RE.match(text.strip())
    if not m:
        return None
    vals = [v.strip() for v in m.group(1).split(",")]
    if len(vals) != 2:
        return None
    try:
        return [float(vals[0]), float(vals[1])]
    except ValueError:
        return None


def parse_vec3(text: str) -> list[float] | None:
    m = VEC3_RE.match(text.strip())
    if not m:
        return None
    vals = [v.strip() for v in m.group(1).split(",")]
    if len(vals) != 3:
        return None
    try:
        return [float(vals[0]), float(vals[1]), float(vals[2])]
    except ValueError:
        return None


def parse_color(text: str) -> list[float] | None:
    m = COLOR_RE.match(text.strip())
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


def parse_float_property(lines: list[str], key: str, default: float) -> float:
    prefix = f"{key} = "
    for line in lines:
        if not line.startswith(prefix):
            continue
        try:
            return float(line[len(prefix) :])
        except ValueError:
            return default
    return default


def parse_vec2_property(lines: list[str], key: str, default: list[float]) -> list[float]:
    prefix = f"{key} = "
    for line in lines:
        if not line.startswith(prefix):
            continue
        parsed = parse_vec2(line[len(prefix) :])
        if parsed is not None:
            return parsed
    return list(default)


def parse_vec3_property(lines: list[str], key: str, default: list[float]) -> list[float]:
    prefix = f"{key} = "
    for line in lines:
        if not line.startswith(prefix):
            continue
        parsed = parse_vec3(line[len(prefix) :])
        if parsed is not None:
            return parsed
    return list(default)


def parse_color_property(lines: list[str], key: str, default: list[float]) -> list[float]:
    prefix = f"{key} = "
    for line in lines:
        if not line.startswith(prefix):
            continue
        parsed = parse_color(line[len(prefix) :])
        if parsed is not None:
            return parsed
    return list(default)


def material_albedo_source(sub_resources: dict[str, dict], ext_resources: dict[str, dict], material_id: str) -> str:
    section = sub_resources.get(material_id)
    if not section:
        return ""

    ext_id = ""
    for line in section["lines"]:
        if line.startswith("albedo_texture = ExtResource("):
            m = re.search(r'ExtResource\("([^"]+)"\)', line)
            if m:
                ext_id = m.group(1)
                break

    if not ext_id:
        return ""

    ext = ext_resources.get(ext_id)
    if not ext:
        return ""

    path = ext.get("path", "")
    if path.startswith("res://"):
        return path[len("res://") :]
    return path


def material_albedo_rgba(
    sub_resources: dict[str, dict],
    material_id: str,
) -> tuple[int, int, int, int]:
    section = sub_resources.get(material_id)
    if not section:
        return (255, 255, 255, 255)
    color = parse_color_property(section.get("lines", []), "albedo_color", [1.0, 1.0, 1.0, 1.0])
    rgba = []
    for c in color:
        v = max(0.0, min(1.0, float(c)))
        rgba.append(int(round(v * 255.0)))
    return (rgba[0], rgba[1], rgba[2], rgba[3])


def texture_source_for_section(section: dict, sub_resources: dict[str, dict], ext_resources: dict[str, dict]) -> str:
    material_id = ""
    for line in section.get("lines", []):
        m = MATERIAL_SUB_RE.match(line)
        if m:
            material_id = m.group(1)
            break
    if not material_id:
        return ""
    return material_albedo_source(sub_resources, ext_resources, material_id)


def load_texture_manifest(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}

    out: dict[str, str] = {}
    for rec in data.get("records", []):
        src = rec.get("source", "")
        out_path = rec.get("output", "")
        if not src or not out_path:
            continue
        out[src] = Path(out_path).name
    return out


def ensure_bmp(texture_name: str, texture_dir: Path) -> str:
    if not texture_name:
        return ""

    stem = Path(texture_name).stem
    bmp_name = stem + ".bmp"
    bmp_path = texture_dir / bmp_name
    if bmp_path.exists():
        return bmp_name

    png_path = texture_dir / (stem + ".png")
    if not png_path.exists():
        return ""

    with Image.open(png_path) as img:
        img.convert("RGBA").save(bmp_path, format="BMP")
    return bmp_name


def ensure_bmp_from_source(source_path: Path, texture_dir: Path) -> str:
    if not source_path.exists():
        return ""
    bmp_name = source_path.stem + ".bmp"
    bmp_path = texture_dir / bmp_name
    if bmp_path.exists():
        return bmp_name
    with Image.open(source_path) as img:
        img.convert("RGBA").save(bmp_path, format="BMP")
    return bmp_name


def resolve_texture_name(
    albedo_source: str,
    texture_map: dict[str, str],
    texture_dir: Path,
    project_root: Path,
) -> str:
    texture_name = ""
    mapped = texture_map.get(albedo_source, "")
    if mapped:
        texture_name = ensure_bmp(mapped, texture_dir)
    if not texture_name and albedo_source:
        texture_name = ensure_bmp_from_source(project_root / albedo_source, texture_dir)
    return texture_name


def decode_surface_geometry(surface: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    vertex_count = surface["vertex_count"]
    vertex_data = surface["vertex_data"]
    attribute_data = surface["attribute_data"]
    index_data = surface["index_data"]

    pos_bytes = vertex_count * 12
    if len(vertex_data) < pos_bytes:
        raise ValueError("vertex_data too short for positions")

    positions = np.frombuffer(vertex_data[:pos_bytes], dtype="<f4").reshape((vertex_count, 3)).copy()

    if len(attribute_data) >= vertex_count * 8:
        uvs = np.frombuffer(attribute_data[: vertex_count * 8], dtype="<f4").reshape((vertex_count, 2)).copy()
    else:
        uvs = np.zeros((vertex_count, 2), dtype=np.float32)

    indices = np.frombuffer(index_data, dtype="<u2").astype(np.uint32)
    if surface["index_count"] > 0:
        indices = indices[: surface["index_count"]]

    return positions, uvs, indices


def compute_vertex_normals(positions: np.ndarray, indices: np.ndarray) -> np.ndarray:
    normals = np.zeros_like(positions, dtype=np.float32)
    if indices.size < 3:
        normals[:, 2] = 1.0
        return normals

    tri = indices.reshape((-1, 3))
    p0 = positions[tri[:, 0]]
    p1 = positions[tri[:, 1]]
    p2 = positions[tri[:, 2]]

    fn = np.cross(p1 - p0, p2 - p0)

    np.add.at(normals, tri[:, 0], fn)
    np.add.at(normals, tri[:, 1], fn)
    np.add.at(normals, tri[:, 2], fn)

    lens = np.linalg.norm(normals, axis=1)
    lens = np.where(lens < 1e-8, 1.0, lens)
    normals /= lens[:, None]

    return normals


def build_plane_mesh(section: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    size = parse_vec2_property(section.get("lines", []), "size", [2.0, 2.0])
    half_w = size[0] * 0.5
    half_d = size[1] * 0.5

    positions = np.array(
        [
            [-half_w, 0.0, -half_d],
            [half_w, 0.0, -half_d],
            [half_w, 0.0, half_d],
            [-half_w, 0.0, half_d],
        ],
        dtype=np.float32,
    )
    uvs = np.array(
        [
            [0.0, 0.0],
            [1.0, 0.0],
            [1.0, 1.0],
            [0.0, 1.0],
        ],
        dtype=np.float32,
    )
    indices = np.array([0, 1, 2, 0, 2, 3], dtype=np.uint32)
    normals = np.array([[0.0, 1.0, 0.0]] * 4, dtype=np.float32)
    return positions, uvs, normals, indices


def build_box_mesh(section: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    sx, sy, sz = parse_vec3_property(section.get("lines", []), "size", [1.0, 1.0, 1.0])
    hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5

    corners = {
        "lbf": [-hx, -hy, hz],
        "rbf": [hx, -hy, hz],
        "rtf": [hx, hy, hz],
        "ltf": [-hx, hy, hz],
        "lbb": [-hx, -hy, -hz],
        "rbb": [hx, -hy, -hz],
        "rtb": [hx, hy, -hz],
        "ltb": [-hx, hy, -hz],
    }

    faces = [
        ("front", ["lbf", "rbf", "rtf", "ltf"], [0.0, 0.0, 1.0]),
        ("back", ["rbb", "lbb", "ltb", "rtb"], [0.0, 0.0, -1.0]),
        ("left", ["lbb", "lbf", "ltf", "ltb"], [-1.0, 0.0, 0.0]),
        ("right", ["rbf", "rbb", "rtb", "rtf"], [1.0, 0.0, 0.0]),
        ("top", ["ltf", "rtf", "rtb", "ltb"], [0.0, 1.0, 0.0]),
        ("bottom", ["lbb", "rbb", "rbf", "lbf"], [0.0, -1.0, 0.0]),
    ]

    positions: list[list[float]] = []
    normals: list[list[float]] = []
    uvs: list[list[float]] = []
    indices: list[int] = []

    uv4 = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]

    for _, keys, n in faces:
        base = len(positions)
        for i, key in enumerate(keys):
            positions.append(corners[key])
            normals.append(n)
            uvs.append(uv4[i])
        indices.extend([base + 0, base + 1, base + 2, base + 0, base + 2, base + 3])

    return (
        np.asarray(positions, dtype=np.float32),
        np.asarray(uvs, dtype=np.float32),
        np.asarray(normals, dtype=np.float32),
        np.asarray(indices, dtype=np.uint32),
    )


def build_cylinder_mesh(section: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    lines = section.get("lines", [])
    top_radius = parse_float_property(lines, "top_radius", 0.5)
    bottom_radius = parse_float_property(lines, "bottom_radius", 0.5)
    height = parse_float_property(lines, "height", 2.0)
    radial_segments = int(parse_float_property(lines, "radial_segments", 16.0))
    radial_segments = max(3, min(128, radial_segments))

    half_h = height * 0.5

    positions: list[list[float]] = []
    normals: list[list[float]] = []
    uvs: list[list[float]] = []
    indices: list[int] = []

    side_base = 0
    for i in range(radial_segments + 1):
        t = float(i) / float(radial_segments)
        ang = t * (2.0 * math.pi)
        ca = math.cos(ang)
        sa = math.sin(ang)

        x_top = ca * top_radius
        z_top = sa * top_radius
        x_bot = ca * bottom_radius
        z_bot = sa * bottom_radius

        n = np.array([ca, 0.0, sa], dtype=np.float32)
        n /= max(1e-8, float(np.linalg.norm(n)))

        positions.append([x_top, half_h, z_top])
        normals.append([float(n[0]), float(n[1]), float(n[2])])
        uvs.append([t, 0.0])

        positions.append([x_bot, -half_h, z_bot])
        normals.append([float(n[0]), float(n[1]), float(n[2])])
        uvs.append([t, 1.0])

    for i in range(radial_segments):
        a = side_base + i * 2
        b = a + 1
        c = a + 2
        d = a + 3
        indices.extend([a, b, c, c, b, d])

    top_center = len(positions)
    positions.append([0.0, half_h, 0.0])
    normals.append([0.0, 1.0, 0.0])
    uvs.append([0.5, 0.5])

    for i in range(radial_segments):
        t0 = float(i) / float(radial_segments)
        t1 = float(i + 1) / float(radial_segments)
        a0 = t0 * (2.0 * math.pi)
        a1 = t1 * (2.0 * math.pi)
        v0 = [math.cos(a0) * top_radius, half_h, math.sin(a0) * top_radius]
        v1 = [math.cos(a1) * top_radius, half_h, math.sin(a1) * top_radius]
        i0 = len(positions)
        i1 = i0 + 1
        positions.append(v0)
        positions.append(v1)
        normals.append([0.0, 1.0, 0.0])
        normals.append([0.0, 1.0, 0.0])
        uvs.append([0.5 + (v0[0] / max(1e-8, 2.0 * top_radius)), 0.5 + (v0[2] / max(1e-8, 2.0 * top_radius))])
        uvs.append([0.5 + (v1[0] / max(1e-8, 2.0 * top_radius)), 0.5 + (v1[2] / max(1e-8, 2.0 * top_radius))])
        indices.extend([top_center, i0, i1])

    bot_center = len(positions)
    positions.append([0.0, -half_h, 0.0])
    normals.append([0.0, -1.0, 0.0])
    uvs.append([0.5, 0.5])

    for i in range(radial_segments):
        t0 = float(i) / float(radial_segments)
        t1 = float(i + 1) / float(radial_segments)
        a0 = t0 * (2.0 * math.pi)
        a1 = t1 * (2.0 * math.pi)
        v0 = [math.cos(a0) * bottom_radius, -half_h, math.sin(a0) * bottom_radius]
        v1 = [math.cos(a1) * bottom_radius, -half_h, math.sin(a1) * bottom_radius]
        i0 = len(positions)
        i1 = i0 + 1
        positions.append(v0)
        positions.append(v1)
        normals.append([0.0, -1.0, 0.0])
        normals.append([0.0, -1.0, 0.0])
        uvs.append([0.5 + (v0[0] / max(1e-8, 2.0 * bottom_radius)), 0.5 + (v0[2] / max(1e-8, 2.0 * bottom_radius))])
        uvs.append([0.5 + (v1[0] / max(1e-8, 2.0 * bottom_radius)), 0.5 + (v1[2] / max(1e-8, 2.0 * bottom_radius))])
        indices.extend([bot_center, i1, i0])

    return (
        np.asarray(positions, dtype=np.float32),
        np.asarray(uvs, dtype=np.float32),
        np.asarray(normals, dtype=np.float32),
        np.asarray(indices, dtype=np.uint32),
    )


def build_quad_mesh(section: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    size = parse_vec2_property(section.get("lines", []), "size", [1.0, 1.0])
    half_w = size[0] * 0.5
    half_h = size[1] * 0.5

    positions = np.array(
        [
            [-half_w, -half_h, 0.0],
            [half_w, -half_h, 0.0],
            [half_w, half_h, 0.0],
            [-half_w, half_h, 0.0],
        ],
        dtype=np.float32,
    )
    uvs = np.array(
        [
            [0.0, 1.0],
            [1.0, 1.0],
            [1.0, 0.0],
            [0.0, 0.0],
        ],
        dtype=np.float32,
    )
    normals = np.array([[0.0, 0.0, 1.0]] * 4, dtype=np.float32)
    indices = np.array([0, 1, 2, 0, 2, 3], dtype=np.uint32)
    return positions, uvs, normals, indices


def write_runtime_mesh(
    output_path: Path,
    positions: np.ndarray,
    uvs: np.ndarray,
    normals: np.ndarray,
    indices: np.ndarray,
    texture_name: str,
    vertex_rgba: tuple[int, int, int, int] = (255, 255, 255, 255),
) -> None:
    if positions.shape[0] > 65535:
        raise ValueError(f"vertex count exceeds uint16 limit: {positions.shape[0]}")
    if indices.size > 0 and int(indices.max()) > 65535:
        raise ValueError(f"index value exceeds uint16 limit: {int(indices.max())}")

    colors = np.zeros((positions.shape[0], 4), dtype=np.uint8)
    colors[:, 0] = np.uint8(vertex_rgba[0])
    colors[:, 1] = np.uint8(vertex_rgba[1])
    colors[:, 2] = np.uint8(vertex_rgba[2])
    colors[:, 3] = np.uint8(vertex_rgba[3])

    min_xyz = positions.min(axis=0)
    max_xyz = positions.max(axis=0)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("wb") as fh:
        fh.write(struct.pack(">II", int(positions.shape[0]), int(indices.shape[0])))
        fh.write(struct.pack(">3f", float(min_xyz[0]), float(min_xyz[1]), float(min_xyz[2])))
        fh.write(struct.pack(">3f", float(max_xyz[0]), float(max_xyz[1]), float(max_xyz[2])))

        for i in range(positions.shape[0]):
            fh.write(
                struct.pack(
                    ">8f4B",
                    float(positions[i, 0]),
                    float(positions[i, 1]),
                    float(positions[i, 2]),
                    float(uvs[i, 0]),
                    float(uvs[i, 1]),
                    float(normals[i, 0]),
                    float(normals[i, 1]),
                    float(normals[i, 2]),
                    int(colors[i, 0]),
                    int(colors[i, 1]),
                    int(colors[i, 2]),
                    int(colors[i, 3]),
                )
            )

        for idx in indices.astype(np.uint16):
            fh.write(struct.pack(">H", int(idx)))

        fh.write(texture_name.encode("utf-8", errors="ignore"))
        fh.write(b"\0")


def convert_mesh_subresource(
    scene_rel: str,
    mesh_id: str,
    section: dict,
    sub_resources: dict[str, dict],
    ext_resources: dict[str, dict],
    texture_map: dict[str, str],
    output_dir: Path,
    texture_dir: Path,
    project_root: Path,
    prefix: str,
) -> list[str]:
    mesh_type = section.get("type", "")
    outputs: list[str] = []
    scene_token = scene_hash(scene_rel)

    if mesh_type == "ArrayMesh":
        surfaces = parse_arraymesh_surfaces(section.get("lines", []))
        for surface_idx, surface in enumerate(surfaces):
            positions, uvs, indices = decode_surface_geometry(surface)
            normals = compute_vertex_normals(positions, indices)

            material_id = surface.get("material_id", "")
            albedo_source = material_albedo_source(sub_resources, ext_resources, material_id)
            texture_name = resolve_texture_name(albedo_source, texture_map, texture_dir, project_root)
            vertex_rgba = material_albedo_rgba(sub_resources, material_id)

            out_name = f"{prefix}__{scene_token}__{mesh_id.lower()}_s{surface_idx:02d}.mesh"
            out_path = output_dir / out_name
            write_runtime_mesh(out_path, positions, uvs, normals, indices, texture_name, vertex_rgba=vertex_rgba)
            outputs.append(out_name)
        return outputs

    if mesh_type == "PlaneMesh":
        positions, uvs, normals, indices = build_plane_mesh(section)
    elif mesh_type == "BoxMesh":
        positions, uvs, normals, indices = build_box_mesh(section)
    elif mesh_type == "CylinderMesh":
        positions, uvs, normals, indices = build_cylinder_mesh(section)
    elif mesh_type == "QuadMesh":
        positions, uvs, normals, indices = build_quad_mesh(section)
    else:
        return outputs

    albedo_source = texture_source_for_section(section, sub_resources, ext_resources)
    texture_name = resolve_texture_name(albedo_source, texture_map, texture_dir, project_root)

    out_name = f"{prefix}__{scene_token}__{mesh_id.lower()}_s00.mesh"
    out_path = output_dir / out_name
    material_id = ""
    for line in section.get("lines", []):
        m = MATERIAL_SUB_RE.match(line)
        if m:
            material_id = m.group(1)
            break
    vertex_rgba = material_albedo_rgba(sub_resources, material_id)
    write_runtime_mesh(out_path, positions, uvs, normals, indices, texture_name, vertex_rgba=vertex_rgba)
    outputs.append(out_name)
    return outputs


def main() -> None:
    args = parse_args()
    project_root = Path(__file__).resolve().parents[2]
    scene_path = (project_root / args.scene).resolve()
    try:
        scene_rel = scene_path.relative_to(project_root).as_posix()
    except Exception:
        scene_rel = Path(args.scene).as_posix()
    output_dir = (project_root / args.output_dir).resolve()
    texture_dir = (project_root / args.texture_dir).resolve()
    manifest_path = (project_root / args.textures_manifest).resolve()
    output_manifest_path = (project_root / args.manifest).resolve()

    texture_map = load_texture_manifest(manifest_path)
    parsed_scenes: dict[str, dict] = {}
    scene_order: list[str] = []
    collect_scene_tree(
        scene_rel=scene_rel,
        project_root=project_root,
        parsed_scenes=parsed_scenes,
        order=scene_order,
        stack=set(),
    )

    requested_pairs: list[tuple[str, str]] = []
    if args.mesh_id:
        requested_pairs = [(scene_rel, mesh_id) for mesh_id in args.mesh_id]
    else:
        for cur_scene_rel in scene_order:
            scene_rec = parsed_scenes.get(cur_scene_rel)
            if not scene_rec:
                continue
            mesh_ids = collect_referenced_mesh_ids(scene_rec.get("node_sections", []))
            requested_pairs.extend((cur_scene_rel, mesh_id) for mesh_id in mesh_ids)

    records: list[dict] = []
    converted_count = 0

    for cur_scene_rel, mesh_id in requested_pairs:
        scene_rec = parsed_scenes.get(cur_scene_rel)
        if not scene_rec:
            records.append(
                {
                    "scene": cur_scene_rel,
                    "scene_hash": scene_hash(cur_scene_rel),
                    "mesh_id": mesh_id,
                    "mesh_type": "",
                    "status": "missing_scene",
                    "files": [],
                }
            )
            continue

        sub_resources = scene_rec.get("sub_resources", {})
        ext_resources = scene_rec.get("ext_resources", {})
        section = sub_resources.get(mesh_id)
        if not section:
            records.append(
                {
                    "scene": cur_scene_rel,
                    "scene_hash": scene_hash(cur_scene_rel),
                    "mesh_id": mesh_id,
                    "mesh_type": "",
                    "status": "missing_subresource",
                    "files": [],
                }
            )
            print(f"[convert_embedded_meshes] missing subresource: {cur_scene_rel}::{mesh_id}")
            continue

        mesh_type = section.get("type", "")
        if mesh_type not in SUPPORTED_TYPES:
            records.append(
                {
                    "scene": cur_scene_rel,
                    "scene_hash": scene_hash(cur_scene_rel),
                    "mesh_id": mesh_id,
                    "mesh_type": mesh_type,
                    "status": "unsupported",
                    "files": [],
                }
            )
            continue

        try:
            files = convert_mesh_subresource(
                scene_rel=cur_scene_rel,
                mesh_id=mesh_id,
                section=section,
                sub_resources=sub_resources,
                ext_resources=ext_resources,
                texture_map=texture_map,
                output_dir=output_dir,
                texture_dir=texture_dir,
                project_root=project_root,
                prefix=args.prefix,
            )
            status = "converted" if files else "empty"
            if files:
                converted_count += 1
            records.append(
                {
                    "scene": cur_scene_rel,
                    "scene_hash": scene_hash(cur_scene_rel),
                    "mesh_id": mesh_id,
                    "mesh_type": mesh_type,
                    "status": status,
                    "files": files,
                }
            )
            if files and args.verbose:
                print(f"[convert_embedded_meshes] {cur_scene_rel}::{mesh_id} ({mesh_type}): {len(files)}")
        except Exception as exc:
            records.append(
                {
                    "scene": cur_scene_rel,
                    "scene_hash": scene_hash(cur_scene_rel),
                    "mesh_id": mesh_id,
                    "mesh_type": mesh_type,
                    "status": "error",
                    "files": [],
                    "error": str(exc),
                }
            )
            print(f"[convert_embedded_meshes] {cur_scene_rel}::{mesh_id} ({mesh_type}) failed: {exc}")

    output_manifest_path.parent.mkdir(parents=True, exist_ok=True)
    output_manifest = {
        "generated_at_unix": int(time.time()),
        "scene": scene_rel,
        "output_dir": output_dir.relative_to(project_root).as_posix(),
        "mesh_ids_requested": len(requested_pairs),
        "scenes_scanned": len(parsed_scenes),
        "records": records,
    }
    output_manifest_path.write_text(json.dumps(output_manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    converted_files = sum(len(r.get("files", [])) for r in records if r.get("status") == "converted")
    unsupported = sum(1 for r in records if r.get("status") == "unsupported")
    failed = sum(1 for r in records if r.get("status") in {"error", "missing_scene"})
    print(
        "[convert_embedded_meshes] "
        f"requested={len(requested_pairs)} converted={converted_count} "
        f"files={converted_files} unsupported={unsupported} failed={failed}"
    )
    print(f"[convert_embedded_meshes] manifest={output_manifest_path}")


if __name__ == "__main__":
    main()
