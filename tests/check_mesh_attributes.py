#!/usr/bin/env python3
"""Compare shipped vertex data with independently decoded Godot mesh arrays."""
import json
import shlex
import struct
from pathlib import Path
root=Path(__file__).resolve().parents[3]
content=root/"ports/wiiu/content"
references=list((root/"tools/wiiu_port/build/scene_manifests").glob("*.skins.json"))
references+=list((root/"tools/wiiu_port/build").glob("prefab_*.attributes.json"))
checked=0
for reference in references:
    name=reference.name.split(".")[0]
    layout=content/"scenes"/(name+".layout")
    if not layout.is_file(): continue
    instances={}
    surfaces={}
    for line in layout.read_text().splitlines():
        if line.startswith("mesh_instance "):
            fields=shlex.split(line);instances[fields[1]]=fields[2]
        elif line.startswith("mesh_surface "):
            fields=shlex.split(line);surfaces[(fields[2],int(fields[3]))]=fields[1]
    for record in json.loads(reference.read_text())["source_normals"]:
        path=surfaces[(record["owner"],record["surface"])]
        data=(content/"assets/meshes"/instances[path]).read_bytes()
        source=Path(record["file"]).read_bytes()
        count,=struct.unpack_from(">I",source)
        assert struct.unpack_from(">I",data)[0]==count,(name,path)
        position=Path(record["positions_file"]).read_bytes() if record.get("positions_file") else None
        uv=Path(record["uv_file"]).read_bytes() if record.get("uv_file") else None
        for index in range(count):
            assert data[32+index*36+20:32+index*36+32]==source[4+index*12:4+(index+1)*12],(name,path,"normal",index)
            if position: assert data[32+index*36:32+index*36+12]==position[index*12:(index+1)*12],(name,path,"position",index)
            if uv: assert data[32+index*36+12:32+index*36+20]==uv[index*8:(index+1)*8],(name,path,"UV",index)
        checked+=1
# Synthetic surface nodes inherit owner visibility; they must not independently
# retain visible=false when a source script reveals the MeshInstance.
for layout in (content/"scenes").glob("*.layout"):
    for line in layout.read_text().splitlines():
        if line.startswith("mesh_instance "):
            fields=shlex.split(line)
            if fields[1].split("/")[-1].startswith("__surface_"):
                assert fields[16]=="1",(layout.name,fields[1],"hidden synthetic surface")
# The visible barrel override and animated material must resolve the same texture.
fields=[shlex.split(line) for line in (content/"scenes/main.layout").read_text().splitlines() if line.startswith(("material ","mesh_instance "))]
material=next(f for f in fields if f[0]=="material" and f[1]=="materials/overwrite.tres")
barrel=next(f for f in fields if f[0]=="mesh_instance" and f[1].endswith("shotgun parent new/shotgun cut segment"))
assert material[15]==barrel[17]
assert material[16]=="1", "Barrel source material must write depth while blending"
assert (content/"assets/textures"/material[15]).is_file()
assert checked>800,checked
print(f"PASS: {checked} Godot surfaces preserve authored normals/UVs, barrel material resolves its texture")
