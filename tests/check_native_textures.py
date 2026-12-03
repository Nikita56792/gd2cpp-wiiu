#!/usr/bin/env python3
"""Verify the complete imported Godot mip chain reaches Wii U unchanged."""
import hashlib
import json
from pathlib import Path
import struct

root = Path(__file__).resolve().parents[3]
report = root/'tools/wiiu_port/build/native_textures.json'
records = json.loads(report.read_text())
assert records, 'Missing native texture export'
for record in records:
    path = root/'ports/wiiu/content/assets/textures'/record['file']
    with path.open('rb') as stream:
        header = stream.read(32)
        magic, version, fmt, width, height, levels, size, alpha = struct.unpack('>4s7I', header)
        assert magic == b'GXT1' and version == 1 and fmt <= 3 and alpha in (0, 1), path
        assert (width, height, levels, size) == (record['width'], record['height'], record['mipmaps'], record['bytes'])
        expected = 0
        for level in range(levels):
            w, h = max(1, width >> level), max(1, height >> level)
            expected += ((w+3)//4)*((h+3)//4)*(8 if fmt == 1 else 16) if fmt else w*h*4
        assert expected == size, (path, expected, size)
        data = stream.read()
        assert len(data) == size and hashlib.sha256(data).hexdigest() == record['sha256'], path
print(f'PASS: {len(records)} Godot texture payloads, dimensions and complete mip chains unchanged')
