#!/usr/bin/env python3
"""Bake soft self-shadow and contact occlusion into the SP backroom cup mesh.

In Godot (scenes/main.tscn), `backroom visual parent/cup` sits on top of
`backroom visual parent/TCom_AudioEquipment0064_S` and is lit by
`light parent/lght_backroom main LS` (`shadow_enabled = true`,
`shadow_blur = 3.948`). Because the Wii U GX2 renderer has no dynamic shadow
maps, light passes straight through the outer ceramic shell and lights the
hollow interior identically to the outside, making the mug look like a solid
white cylinder.

This tool ray-casts multi-sample soft visibility from the authoritative scene
light against the cup itself and its supporting rack (plus any other static
occluders in `backroom visual parent` whose AABB lies between the cup and the
light) and bakes the resulting linear attenuation into Vertex::color (encoded
in sRGB so the shader's sRGB->linear transform recovers exact linear shadow
attenuation). Positions, UVs, normals, vertex count, and indices are preserved
bit-for-bit so `check_mesh_attributes.py` remains strictly satisfied.
"""
from __future__ import annotations

import argparse
import math
import shlex
import struct
from pathlib import Path

import numpy as np


CUP_NODE_PATH = "backroom visual parent/cup"
LIGHT_NODE_PATH = "light parent/lght_backroom main LS"
RACK_PREFIX = "backroom visual parent/"


def transform12_to_mat4(vals: list[float]) -> np.ndarray:
    m = np.eye(4, dtype=np.float64)
    # Godot Transform3D serialises basis ROW-major:
    # vals[0..2] = row 0, vals[3..5] = row 1, vals[6..8] = row 2, vals[9..11] = origin.
    m[0, 0:3] = vals[0:3]
    m[1, 0:3] = vals[3:6]
    m[2, 0:3] = vals[6:9]
    m[0:3, 3] = vals[9:12]
    return m


def parse_layout(layout_path: Path):
    local_xforms: dict[str, np.ndarray] = {}
    mesh_instances: dict[str, tuple[str, int, int]] = {}
    lights: dict[str, dict] = {}

    for raw in layout_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if not line.startswith(("node3d ", "mesh_instance ", "light ")):
            continue
        toks = shlex.split(line)
        kind = toks[0]
        if kind == "node3d" and len(toks) >= 14:
            path = toks[1]
            local_xforms[path] = transform12_to_mat4([float(x) for x in toks[2:14]])
        elif kind == "mesh_instance" and len(toks) >= 17:
            path = toks[1]
            mesh_file = toks[2]
            local_xforms[path] = transform12_to_mat4([float(x) for x in toks[3:15]])
            layer_mask = int(toks[15])
            visible = int(toks[16])
            mesh_instances[path] = (mesh_file, layer_mask, visible)
        elif kind == "light" and len(toks) >= 12:
            path = toks[1]
            lights[path] = {
                "pos": np.array([float(toks[2]), float(toks[3]), float(toks[4])], dtype=np.float64),
                "color": np.array([float(toks[5]), float(toks[6]), float(toks[7])], dtype=np.float64),
                "energy": float(toks[8]),
                "range": float(toks[9]),
                "cull_mask": int(toks[12]) if len(toks) > 12 else 0xFFFFFFFF,
            }

    world_cache: dict[str, np.ndarray] = {}

    def world_xform(path: str) -> np.ndarray:
        if path in world_cache:
            return world_cache[path]
        mat = local_xforms.get(path, np.eye(4, dtype=np.float64))
        if "/" in path:
            parent = path.rsplit("/", 1)[0]
            mat = world_xform(parent) @ mat
        world_cache[path] = mat
        return mat

    return world_xform, mesh_instances, lights


def load_mesh(mesh_path: Path):
    data = bytearray(mesh_path.read_bytes())
    vcount, icount = struct.unpack_from(">II", data, 0)
    verts_off = 32
    idx_off = verts_off + vcount * 36
    tail_off = idx_off + icount * 2

    pos = np.empty((vcount, 3), dtype=np.float64)
    nrm = np.empty((vcount, 3), dtype=np.float64)
    for i in range(vcount):
        off = verts_off + i * 36
        x, y, z = struct.unpack_from(">3f", data, off)
        nx, ny, nz = struct.unpack_from(">3f", data, off + 20)
        pos[i] = (x, y, z)
        nrm[i] = (nx, ny, nz)

    indices = np.frombuffer(data, dtype=">u2", count=icount, offset=idx_off).astype(np.int32)
    return data, vcount, icount, pos, nrm, indices, tail_off


def transform_points(mat: np.ndarray, pts: np.ndarray) -> np.ndarray:
    return pts @ mat[0:3, 0:3].T + mat[0:3, 3]


def transform_normals(mat: np.ndarray, nrms: np.ndarray) -> np.ndarray:
    inv_t = np.linalg.inv(mat[0:3, 0:3]).T
    wn = nrms @ inv_t.T
    lens = np.linalg.norm(wn, axis=1, keepdims=True)
    return wn / np.maximum(lens, 1e-12)


def any_hit_rays(origins: np.ndarray, dirs: np.ndarray, max_t: np.ndarray,
                 v0: np.ndarray, e1: np.ndarray, e2: np.ndarray,
                 t_min: float = 1e-3, chunk_rays: int = 256) -> np.ndarray:
    """Vectorized Möller-Trumbore shadow-ray test (two-sided triangles)."""
    n_rays = origins.shape[0]
    occluded = np.zeros(n_rays, dtype=bool)
    eps = 1e-7

    # Precompute triangle AABBs for fast ray-batch culling
    tri_min = np.minimum(v0, np.minimum(v0 + e1, v0 + e2))
    tri_max = np.maximum(v0, np.maximum(v0 + e1, v0 + e2))

    for start in range(0, n_rays, chunk_rays):
        end = min(start + chunk_rays, n_rays)
        ro = origins[start:end]      # (R, 3)
        rd = dirs[start:end]         # (R, 3)
        mt = max_t[start:end]        # (R,)
        # Ray segment AABB over the batch
        seg_end = ro + rd * mt[:, None]
        bmin = np.minimum(ro.min(axis=0), seg_end.min(axis=0)) - 1e-3
        bmax = np.maximum(ro.max(axis=0), seg_end.max(axis=0)) + 1e-3
        cand = np.all((tri_max >= bmin) & (tri_min <= bmax), axis=1)
        if not np.any(cand):
            continue

        cv0 = v0[cand]               # (T, 3)
        ce1 = e1[cand]               # (T, 3)
        ce2 = e2[cand]               # (T, 3)

        # Broadcast (R, T, 3)
        h = np.cross(rd[:, None, :], ce2[None, :, :])
        a = np.einsum("ijk,jk->ij", h, ce1)
        valid = np.abs(a) > eps
        inv_a = np.where(valid, 1.0 / np.where(valid, a, 1.0), 0.0)

        s = ro[:, None, :] - cv0[None, :, :]
        u = inv_a * np.einsum("ijk,ijk->ij", s, h)
        valid &= (u >= 0.0) & (u <= 1.0)

        q = np.cross(s, ce1[None, :, :])
        v = inv_a * np.einsum("ik,ijk->ij", rd, q)
        valid &= (v >= 0.0) & (u + v <= 1.0)

        t = inv_a * np.einsum("jk,ijk->ij", ce2, q)
        hit = valid & (t > t_min) & (t < mt[:, None])
        occluded[start:end] = np.any(hit, axis=1)

    return occluded


def fibonacci_sphere_samples(n: int) -> np.ndarray:
    """Deterministic points distributed inside a unit sphere (concentric shells)."""
    pts = [np.zeros(3, dtype=np.float64)]
    golden = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(1, n):
        # Radial strata + Fibonacci direction
        r = ((i - 0.5) / (n - 1)) ** (1.0 / 3.0)
        y = 1.0 - (2.0 * (i - 0.5)) / (n - 1)
        rad = math.sqrt(max(0.0, 1.0 - y * y))
        theta = golden * i
        pts.append(np.array([math.cos(theta) * rad * r, y * r, math.sin(theta) * rad * r], dtype=np.float64))
    return np.stack(pts, axis=0)


def linear_to_shader_srgb(vis: np.ndarray) -> np.ndarray:
    """Exact inverse of the shader's sRGB->linear cubic polynomial:
    lin(c) = c * (c * (c * 0.305306011 + 0.682171111) + 0.012522878).
    """
    y = np.clip(vis, 0.0, 1.0)
    # Initial guess via standard gamma 1/2.2, then 5 Newton iterations
    c = np.where(y > 0.0, np.power(np.maximum(y, 1e-12), 1.0 / 2.2), 0.0)
    for _ in range(5):
        f = c * (c * (c * 0.305306011 + 0.682171111) + 0.012522878) - y
        df = c * (c * 0.915918033 + 1.364342222) + 0.012522878
        c = np.clip(c - f / np.maximum(df, 1e-8), 0.0, 1.0)
    return c


def bake_cup_shadow(layout_path: Path, meshes_dir: Path, *,
                    samples: int = 25, light_radius: float = 0.65,
                    ao_samples: int = 24, ao_radius: float = 1.6,
                    dry_run: bool = False) -> dict:
    world_xform, mesh_instances, lights = parse_layout(layout_path)
    if CUP_NODE_PATH not in mesh_instances:
        raise RuntimeError(f"Cup node not found in {layout_path}: {CUP_NODE_PATH}")
    if LIGHT_NODE_PATH not in lights:
        raise RuntimeError(f"Light node not found in {layout_path}: {LIGHT_NODE_PATH}")

    cup_mesh_name, cup_layers, _ = mesh_instances[CUP_NODE_PATH]
    cup_mesh_path = meshes_dir / cup_mesh_name
    cup_data, vcount, icount, cup_pos_l, cup_nrm_l, cup_idx, _ = load_mesh(cup_mesh_path)

    cup_mat = world_xform(CUP_NODE_PATH)
    cup_pos_w = transform_points(cup_mat, cup_pos_l)
    cup_nrm_w = transform_normals(cup_mat, cup_nrm_l)
    light_pos = lights[LIGHT_NODE_PATH]["pos"]

    cup_min = cup_pos_w.min(axis=0)
    cup_max = cup_pos_w.max(axis=0)
    # Bounding box covering cup and light segment for occluder gathering
    seg_min = np.minimum(cup_min, light_pos) - light_radius - 0.5
    seg_max = np.maximum(cup_max, light_pos) + light_radius + 0.5

    # Gather shadow-casting triangles: cup itself + visible meshes in backroom visual parent
    # whose world AABB intersects the cup->light volume (or AO neighbourhood).
    ao_min = cup_min - ao_radius
    ao_max = cup_max + ao_radius

    all_v0, all_e1, all_e2 = [], [], []
    occluder_names = []
    for path, (mfile, _mask, vis) in mesh_instances.items():
        if not vis:
            continue
        if path != CUP_NODE_PATH and not path.startswith(RACK_PREFIX):
            continue
        # Skip tiny LED blinker cubes
        if "/blinker parent_device left/" in path:
            continue
        mp = meshes_dir / mfile
        if not mp.is_file():
            continue
        _, _, _, p_l, _, idx, _ = load_mesh(mp)
        if len(idx) < 3:
            continue
        p_w = transform_points(world_xform(path), p_l)
        pmin, pmax = p_w.min(axis=0), p_w.max(axis=0)
        in_light_vol = np.all((pmax >= seg_min) & (pmin <= seg_max))
        in_ao_vol = np.all((pmax >= ao_min) & (pmin <= ao_max))
        if not (in_light_vol or in_ao_vol):
            continue
        tris = p_w[idx.reshape(-1, 3)]
        all_v0.append(tris[:, 0, :])
        all_e1.append(tris[:, 1, :] - tris[:, 0, :])
        all_e2.append(tris[:, 2, :] - tris[:, 0, :])
        occluder_names.append(f"{path} ({len(tris)} tris)")

    v0 = np.concatenate(all_v0, axis=0)
    e1 = np.concatenate(all_e1, axis=0)
    e2 = np.concatenate(all_e2, axis=0)

    # 1. Soft directional shadow from lght_backroom main LS
    # Bias origin slightly along normal to avoid self-intersection on smooth surfaces.
    origin_bias = 0.008
    origins = cup_pos_w + cup_nrm_w * origin_bias
    offsets = fibonacci_sphere_samples(samples) * light_radius

    vis_accum = np.zeros(vcount, dtype=np.float64)
    for s_idx in range(samples):
        target = light_pos + offsets[s_idx]
        to_l = target[None, :] - origins
        dist = np.linalg.norm(to_l, axis=1)
        dirs = to_l / np.maximum(dist[:, None], 1e-12)
        occ = any_hit_rays(origins, dirs, dist - 0.01, v0, e1, e2, t_min=0.006)
        vis_accum += (~occ).astype(np.float64)
    shadow_vis = vis_accum / float(samples)

    # 2. Local cavity + contact ambient occlusion (hemisphere around each vertex normal).
    # Deep interior vertices of the hollow mug have ~0% open hemisphere, while outer
    # rim/walls have ~80-100%, giving realistic soft contact & rim falloff matching
    # Godot's shadow_blur + cavity darkening even on vertices near the open mouth.
    hemi_dirs = fibonacci_sphere_samples(ao_samples * 2)
    # Keep unit directions
    hlens = np.linalg.norm(hemi_dirs, axis=1, keepdims=True)
    hemi_dirs = hemi_dirs[hlens[:, 0] > 0.1]
    hemi_dirs = hemi_dirs / np.linalg.norm(hemi_dirs, axis=1, keepdims=True)
    # Build tangent basis per vertex
    up = np.where(np.abs(cup_nrm_w[:, 1:2]) < 0.9,
                  np.array([[0.0, 1.0, 0.0]]),
                  np.array([[1.0, 0.0, 0.0]]))
    t_vec = np.cross(up, cup_nrm_w)
    t_vec /= np.maximum(np.linalg.norm(t_vec, axis=1, keepdims=True), 1e-12)
    b_vec = np.cross(cup_nrm_w, t_vec)

    # Take hemisphere samples with z > 0.12 (cosine-weighted-ish)
    hemi_pos = hemi_dirs[hemi_dirs[:, 2] > 0.12][:ao_samples]
    ao_accum = np.zeros(vcount, dtype=np.float64)
    ao_max_t = np.full(vcount, ao_radius, dtype=np.float64)
    for hdir in hemi_pos:
        wdir = (t_vec * hdir[0] + b_vec * hdir[1] + cup_nrm_w * hdir[2])
        wdir /= np.maximum(np.linalg.norm(wdir, axis=1, keepdims=True), 1e-12)
        occ = any_hit_rays(origins, wdir, ao_max_t, v0, e1, e2, t_min=0.006)
        ao_accum += (~occ).astype(np.float64)
    ao_vis = ao_accum / float(len(hemi_pos))

    # Combine physical shadow visibility with gentle cavity/contact AO:
    # - Fully shadowed cavity (shadow_vis == 0) stays pitch-black (0.0).
    # - Lit rim/outer shell gets subtle AO darkening near the rack contact & inner lip
    #   (outer fully exposed vertices have ao_vis ~ 0.9-1.0 -> near 1.0).
    ao_factor = np.clip(0.35 + 0.65 * np.clip(ao_vis / 0.85, 0.0, 1.0), 0.15, 1.0)
    combined_lin = shadow_vis * ao_factor

    # Encode linear visibility into sRGB vertex color bytes
    srgb_val = linear_to_shader_srgb(combined_lin)
    bytes_rgb = np.clip(np.round(srgb_val * 255.0), 0, 255).astype(np.uint8)

    if not dry_run:
        for i in range(vcount):
            off = 32 + i * 36 + 32
            c = int(bytes_rgb[i])
            cup_data[off] = c
            cup_data[off + 1] = c
            cup_data[off + 2] = c
            cup_data[off + 3] = 255
        cup_mesh_path.write_bytes(bytes(cup_data))

    inward = (cup_pos_l[:, 0] * cup_nrm_l[:, 0] + cup_pos_l[:, 2] * cup_nrm_l[:, 2]) < -0.05
    inner_bottom = cup_pos_l[:, 1] < 0.25
    inner_cav = inward | (inner_bottom & (cup_nrm_l[:, 1] > 0.5))
    outward = (cup_pos_l[:, 0] * cup_nrm_l[:, 0] + cup_pos_l[:, 2] * cup_nrm_l[:, 2]) > 0.05

    return {
        "mesh": str(cup_mesh_path),
        "vcount": vcount,
        "occluders": occluder_names,
        "total_tris": int(v0.shape[0]),
        "cup_world_center": cup_pos_w.mean(axis=0).tolist(),
        "light_world_pos": light_pos.tolist(),
        "all_byte_min": int(bytes_rgb.min()),
        "all_byte_max": int(bytes_rgb.max()),
        "inner_cav_count": int(inner_cav.sum()),
        "inner_cav_shadow_mean": float(shadow_vis[inner_cav].mean()),
        "inner_cav_byte_mean": float(bytes_rgb[inner_cav].mean()),
        "inner_bottom_byte_mean": float(bytes_rgb[inner_bottom & (cup_nrm_l[:, 1] > 0.5)].mean()) if np.any(inner_bottom & (cup_nrm_l[:, 1] > 0.5)) else -1.0,
        "outward_count": int(outward.sum()),
        "outward_shadow_mean": float(shadow_vis[outward].mean()),
        "outward_byte_mean": float(bytes_rgb[outward].mean()),
        "outward_byte_p90": float(np.percentile(bytes_rgb[outward], 90)),
        "outward_byte_p10": float(np.percentile(bytes_rgb[outward], 10)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layout", default="ports/wiiu/content/scenes/main.layout")
    parser.add_argument("--meshes-dir", default="ports/wiiu/content/assets/meshes")
    parser.add_argument("--samples", type=int, default=25)
    parser.add_argument("--light-radius", type=float, default=0.65)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[2]
    layout = (root / args.layout).resolve() if not Path(args.layout).is_absolute() else Path(args.layout)
    meshes = (root / args.meshes_dir).resolve() if not Path(args.meshes_dir).is_absolute() else Path(args.meshes_dir)

    stats = bake_cup_shadow(
        layout,
        meshes,
        samples=args.samples,
        light_radius=args.light_radius,
        dry_run=args.dry_run,
    )
    print(
        f"[bake-cup-shadow] {Path(stats['mesh']).name}: {stats['vcount']} verts, "
        f"{stats['total_tris']} occluder tris ({len(stats['occluders'])} meshes); "
        f"inner_cav byte mean={stats['inner_cav_byte_mean']:.1f} (bottom={stats['inner_bottom_byte_mean']:.1f}), "
        f"outward byte mean={stats['outward_byte_mean']:.1f} "
        f"[p10={stats['outward_byte_p10']:.0f}, p90={stats['outward_byte_p90']:.0f}] "
        f"range=[{stats['all_byte_min']}, {stats['all_byte_max']}]"
        + (" (DRY RUN)" if args.dry_run else ""),
        flush=True,
    )


if __name__ == "__main__":
    main()
