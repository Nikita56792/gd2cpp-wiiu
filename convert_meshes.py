#!/usr/bin/env python3
"""Convert glTF/GLB meshes into Wii U runtime .mesh (big-endian)."""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import struct
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator

import numpy as np
from PIL import Image

GLTF_MAGIC = 0x46546C67
JSON_CHUNK = 0x4E4F534A
BIN_CHUNK = 0x004E4942

COMPONENT_DTYPES = {
    5120: np.int8,
    5121: np.uint8,
    5122: np.int16,
    5123: np.uint16,
    5125: np.uint32,
    5126: np.float32,
}

NUM_COMPONENTS = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT2": 4,
    "MAT3": 9,
    "MAT4": 16,
}


@dataclass
class MeshRecord:
    source: str
    output: str
    status: str
    vertices: int
    indices: int
    texture: str
    message: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Convert .glb/.gltf to .mesh")
    parser.add_argument(
        "--inputs",
        nargs="+",
        default=["models", ".assets/models"],
        help="Input directories to scan recursively",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("ports/wiiu/content/assets/meshes"),
        help="Output directory for .mesh files",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("tools/wiiu_port/build/meshes_manifest.json"),
        help="Output manifest path",
    )
    parser.add_argument(
        "--max-vertices",
        type=int,
        default=65535,
        help="Hard vertex cap due to uint16 index output",
    )
    parser.add_argument(
        "--textures-output",
        type=Path,
        default=Path("ports/wiiu/content/assets/textures"),
        help="Directory for textures extracted from glTF/glb (BMP runtime format)",
    )
    parser.add_argument(
        "--texture-max-size",
        type=int,
        default=256,
        help="Clamp max edge for extracted textures",
    )
    return parser.parse_args()


def iter_mesh_files(paths: Iterable[Path]) -> list[Path]:
    files: list[Path] = []
    for base in paths:
        if not base.exists() or not base.is_dir():
            continue
        for path in base.rglob("*"):
            if path.is_file() and path.suffix.lower() in {".glb", ".gltf"}:
                files.append(path)
    files.sort()
    return files


def load_glb(path: Path) -> tuple[dict, list[bytes]]:
    raw = path.read_bytes()
    if len(raw) < 12:
        raise ValueError("GLB too short")

    magic, version, total_length = struct.unpack_from("<III", raw, 0)
    if magic != GLTF_MAGIC:
        raise ValueError("Invalid GLB magic")
    if version != 2:
        raise ValueError(f"Unsupported GLB version: {version}")
    if total_length != len(raw):
        raise ValueError("GLB length mismatch")

    offset = 12
    json_bytes = None
    bins: list[bytes] = []

    while offset + 8 <= len(raw):
        chunk_len, chunk_type = struct.unpack_from("<II", raw, offset)
        offset += 8
        chunk = raw[offset: offset + chunk_len]
        offset += chunk_len

        if chunk_type == JSON_CHUNK:
            json_bytes = chunk
        elif chunk_type == BIN_CHUNK:
            bins.append(chunk)

    if json_bytes is None:
        raise ValueError("Missing JSON chunk in GLB")

    gltf = json.loads(json_bytes.decode("utf-8").rstrip("\x00 "))
    return gltf, bins


def load_data_uri(uri: str) -> bytes:
    prefix = "data:"
    if not uri.startswith(prefix):
        raise ValueError("Not a data URI")
    _, payload = uri.split(",", 1)
    return base64.b64decode(payload)


def load_gltf(path: Path) -> tuple[dict, list[bytes]]:
    gltf = json.loads(path.read_text(encoding="utf-8"))
    bins: list[bytes] = []

    for buffer_info in gltf.get("buffers", []):
        uri = buffer_info.get("uri", "")
        if uri.startswith("data:"):
            bins.append(load_data_uri(uri))
            continue
        if not uri:
            bins.append(b"")
            continue
        bin_path = (path.parent / uri).resolve()
        bins.append(bin_path.read_bytes())

    return gltf, bins


def load_gltf_any(path: Path) -> tuple[dict, list[bytes]]:
    if path.suffix.lower() == ".glb":
        return load_glb(path)
    return load_gltf(path)


def hash_rgba(image: Image.Image) -> str:
    digest = hashlib.sha256()
    digest.update(f"{image.width}x{image.height}".encode("utf-8"))
    digest.update(image.tobytes())
    return digest.hexdigest()


def quat_to_mat4(q: np.ndarray) -> np.ndarray:
    x, y, z, w = q
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z

    out = np.eye(4, dtype=np.float32)
    out[0, 0] = 1.0 - 2.0 * (yy + zz)
    out[0, 1] = 2.0 * (xy - wz)
    out[0, 2] = 2.0 * (xz + wy)
    out[1, 0] = 2.0 * (xy + wz)
    out[1, 1] = 1.0 - 2.0 * (xx + zz)
    out[1, 2] = 2.0 * (yz - wx)
    out[2, 0] = 2.0 * (xz - wy)
    out[2, 1] = 2.0 * (yz + wx)
    out[2, 2] = 1.0 - 2.0 * (xx + yy)
    return out


def node_matrix(node: dict) -> np.ndarray:
    if "matrix" in node:
        vals = np.asarray(node["matrix"], dtype=np.float32)
        if vals.size != 16:
            return np.eye(4, dtype=np.float32)
        # glTF matrix array is column-major.
        return vals.reshape((4, 4), order="F")

    t = np.asarray(node.get("translation", [0.0, 0.0, 0.0]), dtype=np.float32)
    s = np.asarray(node.get("scale", [1.0, 1.0, 1.0]), dtype=np.float32)
    q = np.asarray(node.get("rotation", [0.0, 0.0, 0.0, 1.0]), dtype=np.float32)

    mt = np.eye(4, dtype=np.float32)
    mt[:3, 3] = t[:3]

    mr = quat_to_mat4(q)

    ms = np.eye(4, dtype=np.float32)
    ms[0, 0] = s[0]
    ms[1, 1] = s[1]
    ms[2, 2] = s[2]

    return mt @ mr @ ms


def normalize_components(values: np.ndarray, component_type: int) -> np.ndarray:
    arr = values.astype(np.float32)
    if component_type == 5120:  # int8
        return np.maximum(arr / 127.0, -1.0)
    if component_type == 5121:  # uint8
        return arr / 255.0
    if component_type == 5122:  # int16
        return np.maximum(arr / 32767.0, -1.0)
    if component_type == 5123:  # uint16
        return arr / 65535.0
    return arr


def read_accessor(gltf: dict, buffers: list[bytes], accessor_idx: int) -> np.ndarray:
    accessors = gltf.get("accessors", [])
    buffer_views = gltf.get("bufferViews", [])

    accessor = accessors[accessor_idx]
    buffer_view = buffer_views[accessor["bufferView"]]

    component_type = accessor["componentType"]
    np_dtype = np.dtype(COMPONENT_DTYPES[component_type]).newbyteorder("<")
    component_count = NUM_COMPONENTS[accessor["type"]]
    count = accessor["count"]

    view_offset = int(buffer_view.get("byteOffset", 0))
    accessor_offset = int(accessor.get("byteOffset", 0))
    offset = view_offset + accessor_offset

    stride = int(buffer_view.get("byteStride", np_dtype.itemsize * component_count))
    elem_size = np_dtype.itemsize * component_count

    blob = buffers[buffer_view["buffer"]]

    if stride == elem_size:
        out = np.frombuffer(blob, dtype=np_dtype, count=count * component_count, offset=offset)
        out = out.reshape((count, component_count))
    else:
        out = np.empty((count, component_count), dtype=np_dtype)
        for i in range(count):
            start = offset + i * stride
            out[i] = np.frombuffer(blob, dtype=np_dtype, count=component_count, offset=start)

    if accessor.get("normalized", False):
        out = normalize_components(out, component_type)

    return np.array(out)


def image_blob_for_source(gltf: dict, buffers: list[bytes], src: Path, source_idx: int) -> bytes | None:
    images = gltf.get("images", [])
    if source_idx < 0 or source_idx >= len(images):
        return None
    image_info = images[source_idx]

    uri = image_info.get("uri")
    if uri:
        if uri.startswith("data:"):
            return load_data_uri(uri)
        img_path = (src.parent / uri).resolve()
        if img_path.exists():
            return img_path.read_bytes()
        return None

    buffer_view_idx = image_info.get("bufferView")
    if buffer_view_idx is None:
        return None

    buffer_views = gltf.get("bufferViews", [])
    if buffer_view_idx < 0 or buffer_view_idx >= len(buffer_views):
        return None

    view = buffer_views[buffer_view_idx]
    buf_idx = int(view.get("buffer", -1))
    if buf_idx < 0 or buf_idx >= len(buffers):
        return None

    byte_offset = int(view.get("byteOffset", 0))
    byte_length = int(view.get("byteLength", 0))
    if byte_length <= 0:
        return None

    blob = buffers[buf_idx]
    end = byte_offset + byte_length
    if end > len(blob):
        return None
    return blob[byte_offset:end]


def export_texture_blob(
    blob: bytes,
    textures_output: Path,
    texture_max_size: int,
    texture_cache: dict[str, str],
) -> str:
    if not blob:
        return ""
    try:
        with Image.open(io.BytesIO(blob)) as img_src:
            img = img_src.convert("RGBA")
            if max(img.size) > texture_max_size:
                img.thumbnail((texture_max_size, texture_max_size), Image.Resampling.LANCZOS)

            digest = hash_rgba(img)
            existing = texture_cache.get(digest)
            if existing:
                return existing

            out_name = f"{digest[:16]}.bmp"
            out_path = textures_output / out_name
            out_path.parent.mkdir(parents=True, exist_ok=True)
            if not out_path.exists():
                img.save(out_path, format="BMP")
            texture_cache[digest] = out_name
            return out_name
    except Exception:
        return ""


def material_texture_name(
    gltf: dict,
    buffers: list[bytes],
    src: Path,
    material_idx: int | None,
    textures_output: Path,
    texture_max_size: int,
    texture_cache: dict[str, str],
    source_cache: dict[int, str],
) -> str:
    if material_idx is None:
        return ""

    materials = gltf.get("materials", [])
    textures = gltf.get("textures", [])
    images = gltf.get("images", [])

    if material_idx < 0 or material_idx >= len(materials):
        return ""

    material = materials[material_idx]
    pbr = material.get("pbrMetallicRoughness", {})
    base = pbr.get("baseColorTexture")
    if not base:
        return ""

    texture_idx = base.get("index")
    if texture_idx is None or texture_idx < 0 or texture_idx >= len(textures):
        return ""

    source_idx = textures[texture_idx].get("source")
    if source_idx is None or source_idx < 0 or source_idx >= len(images):
        return ""

    cached = source_cache.get(source_idx)
    if cached is not None:
        return cached

    blob = image_blob_for_source(gltf, buffers, src, source_idx)
    tex_name = export_texture_blob(blob or b"", textures_output, texture_max_size, texture_cache)
    source_cache[source_idx] = tex_name
    return tex_name


def to_rgba(color_data: np.ndarray | None, count: int) -> np.ndarray:
    if color_data is None:
        return np.full((count, 4), 255, dtype=np.uint8)

    arr = np.array(color_data)

    if arr.ndim == 1:
        arr = arr.reshape((-1, 1))

    if arr.shape[1] == 3:
        if arr.dtype.kind == "f":
            alpha = np.ones((arr.shape[0], 1), dtype=np.float32)
        else:
            alpha = np.full((arr.shape[0], 1), 255, dtype=np.float32)
        arr = np.concatenate([arr, alpha], axis=1)

    if arr.dtype.kind == "f":
        arr = np.clip(arr, 0.0, 1.0) * 255.0
    else:
        arr = arr.astype(np.float32)
        max_val = float(arr.max()) if arr.size else 0.0
        if max_val <= 1.0:
            arr *= 255.0
        elif max_val > 255.0:
            arr *= 255.0 / max_val

    return np.clip(arr, 0, 255).astype(np.uint8)


def normalize_vectors(vectors: np.ndarray) -> np.ndarray:
    lens = np.linalg.norm(vectors, axis=1)
    lens = np.where(lens < 1e-8, 1.0, lens)
    return vectors / lens[:, None]


def walk_primitives(gltf: dict) -> Iterator[tuple[dict, np.ndarray]]:
    nodes = gltf.get("nodes", [])
    meshes = gltf.get("meshes", [])
    scenes = gltf.get("scenes", [])

    if not nodes or not meshes:
        return

    scene_idx = int(gltf.get("scene", 0)) if scenes else 0
    root_nodes = scenes[scene_idx].get("nodes", []) if scenes else [i for i, n in enumerate(nodes) if "mesh" in n]

    def dfs(node_idx: int, parent_world: np.ndarray) -> Iterator[tuple[dict, np.ndarray]]:
        node = nodes[node_idx]
        world = parent_world @ node_matrix(node)

        mesh_idx = node.get("mesh")
        if mesh_idx is not None and 0 <= mesh_idx < len(meshes):
            mesh = meshes[mesh_idx]
            for prim in mesh.get("primitives", []):
                yield prim, world

        for child_idx in node.get("children", []):
            yield from dfs(child_idx, world)

    identity = np.eye(4, dtype=np.float32)
    for idx in root_nodes:
        if 0 <= idx < len(nodes):
            yield from dfs(idx, identity)


def safe_output_name(relative_path: Path) -> str:
    rel = relative_path.as_posix()
    base = rel.replace("/", "__").replace(" ", "_")
    stem = base.rsplit(".", 1)[0]
    if len(stem) > 160:
        digest = hashlib.sha256(rel.encode("utf-8")).hexdigest()[:10]
        stem = stem[:120] + "__" + digest
    return stem + ".mesh"


def write_mesh(
    output_path: Path,
    positions: np.ndarray,
    uvs: np.ndarray,
    normals: np.ndarray,
    colors: np.ndarray,
    indices: np.ndarray,
    texture_name: str,
) -> None:
    vcount = positions.shape[0]
    icount = indices.shape[0]

    min_xyz = positions.min(axis=0)
    max_xyz = positions.max(axis=0)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("wb") as fh:
        fh.write(struct.pack(">II", vcount, icount))
        fh.write(struct.pack(">3f", float(min_xyz[0]), float(min_xyz[1]), float(min_xyz[2])))
        fh.write(struct.pack(">3f", float(max_xyz[0]), float(max_xyz[1]), float(max_xyz[2])))

        for i in range(vcount):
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

        for idx in indices:
            fh.write(struct.pack(">H", int(idx)))

        fh.write(texture_name.encode("utf-8", errors="ignore"))
        fh.write(b"\0")


def split_triangles(indices: np.ndarray, max_vertices: int) -> list[tuple[list[tuple[int, int, int]], set[int]]]:
    if indices.size == 0:
        return []
    if indices.size % 3 != 0:
        raise ValueError("Index array is not divisible by 3")

    triangles = indices.reshape((-1, 3))

    parts: list[tuple[list[tuple[int, int, int]], set[int]]] = []
    current_tris: list[tuple[int, int, int]] = []
    current_verts: set[int] = set()

    for tri in triangles:
        tri_tuple = (int(tri[0]), int(tri[1]), int(tri[2]))
        tri_verts = {tri_tuple[0], tri_tuple[1], tri_tuple[2]}
        merged = current_verts | tri_verts

        if current_tris and len(merged) > max_vertices:
            parts.append((current_tris, current_verts))
            current_tris = [tri_tuple]
            current_verts = set(tri_verts)
        else:
            current_tris.append(tri_tuple)
            current_verts = merged

    if current_tris:
        parts.append((current_tris, current_verts))

    return parts


def build_part_geometry(
    positions: np.ndarray,
    uvs: np.ndarray,
    normals: np.ndarray,
    colors: np.ndarray,
    triangles: list[tuple[int, int, int]],
    used_vertices: set[int],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    ordered = sorted(used_vertices)
    index_map = {old_idx: new_idx for new_idx, old_idx in enumerate(ordered)}

    local_indices = np.array(
        [index_map[idx] for tri in triangles for idx in tri],
        dtype=np.uint16,
    )
    ordered_np = np.array(ordered, dtype=np.int64)

    return (
        positions[ordered_np],
        uvs[ordered_np],
        normals[ordered_np],
        colors[ordered_np],
        local_indices,
    )


def convert_one(
    src: Path,
    project_root: Path,
    output_root: Path,
    textures_output: Path,
    max_vertices: int,
    texture_max_size: int,
    texture_cache: dict[str, str],
) -> list[MeshRecord]:
    rel_src = src.relative_to(project_root)

    try:
        gltf, buffers = load_gltf_any(src)
    except Exception as exc:
        return [MeshRecord(rel_src.as_posix(), "", "error", 0, 0, "", f"load failed: {exc}")]

    pos_chunks: list[np.ndarray] = []
    uv_chunks: list[np.ndarray] = []
    normal_chunks: list[np.ndarray] = []
    color_chunks: list[np.ndarray] = []
    index_chunks: list[np.ndarray] = []
    texture_candidates: list[str] = []
    source_texture_cache: dict[int, str] = {}

    vertex_base = 0

    try:
        for primitive, world in walk_primitives(gltf):
            mode = int(primitive.get("mode", 4))
            if mode != 4:
                # Only TRIANGLES are supported in runtime format.
                continue

            attrs = primitive.get("attributes", {})
            if "POSITION" not in attrs:
                continue

            pos = read_accessor(gltf, buffers, attrs["POSITION"]).astype(np.float32)
            pos = pos[:, :3]
            count = pos.shape[0]
            if count == 0:
                continue

            uv = (
                read_accessor(gltf, buffers, attrs["TEXCOORD_0"]).astype(np.float32)[:, :2]
                if "TEXCOORD_0" in attrs
                else np.zeros((count, 2), dtype=np.float32)
            )

            if "NORMAL" in attrs:
                nrm = read_accessor(gltf, buffers, attrs["NORMAL"]).astype(np.float32)[:, :3]
            else:
                nrm = np.tile(np.array([0.0, 0.0, 1.0], dtype=np.float32), (count, 1))

            color_data = read_accessor(gltf, buffers, attrs["COLOR_0"]) if "COLOR_0" in attrs else None
            rgba = to_rgba(color_data, count)

            pos_h = np.concatenate([pos, np.ones((count, 1), dtype=np.float32)], axis=1)
            world_pos = (world @ pos_h.T).T[:, :3]

            normal_m = np.linalg.inv(world[:3, :3]).T
            world_nrm = (normal_m @ nrm.T).T
            world_nrm = normalize_vectors(world_nrm)

            if "indices" in primitive:
                idx = read_accessor(gltf, buffers, primitive["indices"]).reshape(-1).astype(np.uint32)
            else:
                idx = np.arange(count, dtype=np.uint32)

            pos_chunks.append(world_pos)
            uv_chunks.append(uv)
            normal_chunks.append(world_nrm)
            color_chunks.append(rgba)
            index_chunks.append(idx + vertex_base)

            vertex_base += count

            tex_name = material_texture_name(
                gltf,
                buffers,
                src,
                primitive.get("material"),
                textures_output,
                texture_max_size,
                texture_cache,
                source_texture_cache,
            )
            if tex_name:
                texture_candidates.append(tex_name)

        if not pos_chunks:
            return [MeshRecord(rel_src.as_posix(), "", "skipped", 0, 0, "", "no triangle primitives")]

        positions = np.concatenate(pos_chunks, axis=0)
        uvs = np.concatenate(uv_chunks, axis=0)
        normals = np.concatenate(normal_chunks, axis=0)
        colors = np.concatenate(color_chunks, axis=0)
        indices = np.concatenate(index_chunks, axis=0)

        texture = sorted(texture_candidates)[0] if texture_candidates else ""
        base_name = safe_output_name(rel_src)
        base_stem = base_name[:-5] if base_name.endswith(".mesh") else base_name

        records: list[MeshRecord] = []
        if positions.shape[0] <= max_vertices:
            if int(indices.max(initial=0)) > 65535:
                return [MeshRecord(rel_src.as_posix(), "", "error", int(positions.shape[0]), int(indices.shape[0]), "", "index value exceeds uint16 range")]
            out_path = output_root / base_name
            write_mesh(out_path, positions, uvs, normals, colors, indices.astype(np.uint16), texture)
            records.append(
                MeshRecord(
                    source=rel_src.as_posix(),
                    output=out_path.relative_to(project_root).as_posix(),
                    status="converted",
                    vertices=int(positions.shape[0]),
                    indices=int(indices.shape[0]),
                    texture=texture,
                    message="",
                )
            )
            return records

        parts = split_triangles(indices, max_vertices)
        if not parts:
            return [MeshRecord(rel_src.as_posix(), "", "skipped", 0, 0, "", "no split parts generated")]

        total_parts = len(parts)
        for part_idx, (part_tris, part_vertices) in enumerate(parts):
            p_pos, p_uv, p_nrm, p_col, p_idx = build_part_geometry(
                positions, uvs, normals, colors, part_tris, part_vertices
            )
            part_name = f"{base_stem}_p{part_idx:02d}.mesh"
            out_path = output_root / part_name
            write_mesh(out_path, p_pos, p_uv, p_nrm, p_col, p_idx, texture)
            records.append(
                MeshRecord(
                    source=rel_src.as_posix(),
                    output=out_path.relative_to(project_root).as_posix(),
                    status="converted",
                    vertices=int(p_pos.shape[0]),
                    indices=int(p_idx.shape[0]),
                    texture=texture,
                    message=f"split part {part_idx + 1}/{total_parts}",
                )
            )

        return records

    except Exception as exc:  # pragma: no cover
        return [MeshRecord(rel_src.as_posix(), "", "error", 0, 0, "", f"convert failed: {exc}")]


def main() -> None:
    args = parse_args()
    project_root = Path(__file__).resolve().parents[2]

    input_dirs = [project_root / item for item in args.inputs]
    output_root = (project_root / args.output).resolve()
    textures_output = (project_root / args.textures_output).resolve()
    manifest_path = (project_root / args.manifest).resolve()

    output_root.mkdir(parents=True, exist_ok=True)
    textures_output.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)

    start = time.time()

    files = iter_mesh_files(input_dirs)
    records: list[MeshRecord] = []
    texture_cache: dict[str, str] = {}

    for src in files:
        records.extend(
            convert_one(
                src,
                project_root,
                output_root,
                textures_output,
                args.max_vertices,
                args.texture_max_size,
                texture_cache,
            )
        )

    converted = sum(1 for r in records if r.status == "converted")
    skipped = sum(1 for r in records if r.status == "skipped")
    errors = sum(1 for r in records if r.status == "error")

    manifest = {
        "generated_at_unix": int(time.time()),
        "inputs": [p.relative_to(project_root).as_posix() for p in input_dirs if p.exists()],
        "output_dir": output_root.relative_to(project_root).as_posix(),
        "stats": {
            "scanned": len(files),
            "converted": converted,
            "skipped": skipped,
            "errors": errors,
            "elapsed_ms": int((time.time() - start) * 1000),
        },
        "records": [r.__dict__ for r in records],
    }

    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[meshes] scanned={len(files)} converted={converted} skipped={skipped} errors={errors}")
    print(f"[meshes] output={output_root}")
    print(f"[meshes] manifest={manifest_path}")


if __name__ == "__main__":
    main()
