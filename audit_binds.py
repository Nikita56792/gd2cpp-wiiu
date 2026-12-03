#!/usr/bin/env python3
"""Static audit of manager @export node binds vs the scene node tree in main.layout.
Mirrors main.cpp's Binder::toAbsolute + resolve (manager-relative NodePath -> absolute,
then match against scene node paths or manager object paths). Reports binds that do NOT
resolve — those are the null/garbage @exports that corrupt the heap at runtime."""
import re, sys
from pathlib import Path

LAYOUT = Path("ports/wiiu/content/scenes/main.layout")
text = LAYOUT.read_text(errors="replace").splitlines()

node_paths = set()      # every scene node path
mgr_paths = set()       # every manager object path
# binds: list of (mgr_path, field, kind, [bind_paths])
binds = []

# Every record type that creates a scene-tree node (its first quoted token is the path).
NODE_RECORDS = ("node", "node3d", "mesh_instance", "ui_node", "light", "camera_socket", "speaker", "collider")
noderec_re = re.compile(r'^\s*(?:' + "|".join(NODE_RECORDS) + r')\s+"([^"]*)"')
mgr_re    = re.compile(r'^\s*manager\s+"([^"]*)"\s+"[^"]*"\s+"[^"]*"')
bind_re   = re.compile(r'^\s*manager_bind\s+"([^"]*)"\s+"(node|node_array)"\s+"([^"]*)"\s+(.*)$')

for ln in text:
    m = noderec_re.match(ln)
    if m: node_paths.add(m.group(1)); continue
    m = mgr_re.match(ln)
    if m: mgr_paths.add(m.group(1)); continue
    m = bind_re.match(ln)
    if m:
        mgrp, kind, field, rest = m.groups()
        paths = re.findall(r'"([^"]*)"', rest)
        if kind == "node_array":
            # rest starts with a count then the paths; findall already grabs the paths
            paths = [p for p in paths]
        binds.append((mgrp, field, kind, paths))

def to_absolute(base, rel):
    segs = [s for s in base.split("/") if s]
    for s in rel.split("/"):
        if s == "..":
            if segs: segs.pop()
        elif s and s != ".":
            segs.append(s)
    return "/".join(segs)

# Intermediate container nodes are NOT listed explicitly (the layout lists leaf nodes);
# they exist at runtime as ancestors. So a bind resolves if its path is any ancestor
# (prefix) of a listed node, or an exact node/manager path.
ancestors = set()
for np in node_paths:
    segs = np.split("/")
    for i in range(1, len(segs)):
        ancestors.add("/".join(segs[:i]))
resolvable = node_paths | mgr_paths | ancestors
total = ok = bad = 0
bad_by_mgr = {}
for mgrp, field, kind, paths in binds:
    for p in paths:
        if not p: continue
        total += 1
        abss = to_absolute(mgrp, p)
        if abss in resolvable:
            ok += 1
        else:
            bad += 1
            bad_by_mgr.setdefault(mgrp, []).append((field, p, abss))

print(f"scene nodes: {len(node_paths)}  managers: {len(mgr_paths)}  node binds: {total}")
print(f"RESOLVED: {ok}   UNRESOLVED: {bad}\n")

# Focus managers the big-bang crashed on
focus = [k for k in bad_by_mgr if any(s in k for s in
         ("dialogue manager", "health counter", "intro manager", "round manager"))]
print("=== UNRESOLVED binds for crashed managers ===")
for mgrp in sorted(focus):
    print(f"\n[{mgrp}]")
    for field, p, abss in bad_by_mgr[mgrp][:12]:
        print(f"  {field:24s} bind='{p}'  -> abs='{abss}'  (NOT FOUND)")

print(f"\n=== managers with most unresolved binds ===")
for mgrp, items in sorted(bad_by_mgr.items(), key=lambda kv: -len(kv[1]))[:8]:
    print(f"  {len(items):3d}  {mgrp}")
