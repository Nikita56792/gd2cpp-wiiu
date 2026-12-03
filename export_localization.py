#!/usr/bin/env python3
"""Export the original UTF-8 localisation CSV without altering line breaks."""
import csv
import struct
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

def source_rows(root=ROOT):
    # Godot loads the shared/multiplayer sheet first, then single-player.
    # Several main-menu captions live in the former, even without MP gameplay.
    paths = []
    for resource in re.findall(r'"res://([^"\n]+\.translation)"', (root / "project.godot").read_text()):
        path = root / (resource.rsplit(".", 2)[0] + ".csv")
        if path not in paths: paths.append(path)
    if not paths: raise ValueError("No source translation catalogs configured in project.godot")
    rows, locales = {}, []
    for path in paths:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            for locale in reader.fieldnames:
                if locale != "key" and locale not in locales: locales.append(locale)
            for row in reader:
                if row["key"]: rows.setdefault(row["key"], {}).update(row)
    return list(rows.values()), locales


def main():
    rows, locales = source_rows()
    output = ROOT / "ports/wiiu/content/localization"
    output.mkdir(parents=True, exist_ok=True)
    for locale in locales:
        entries = [(row["key"], row.get(locale) or row.get("EN") or row["key"])
                   for row in rows if row["key"]]
        blob = bytearray(b"BRLOC1") + struct.pack("<I", len(entries))
        for pair in entries:
            for value in pair:
                data = value.encode("utf-8")
                blob += struct.pack("<I", len(data)) + data
        (output / (locale + ".loc")).write_bytes(blob)
    print(f"Exported {len(rows)} merged localisation rows in {len(locales)} languages")

if __name__ == "__main__": main()
