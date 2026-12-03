# gd2cpp-wiiu

Offline GDScript-to-C++20 coroutine transpiler, Godot scene/animation exporter, binary asset packer, and CafeGLSL GX2 shader compilation pipeline targeting Nintendo Wii U (PowerPC Espresso / AMD Latte R700).

This repository contains the host-side build and conversion toolchain. The native Wii U C++20 runtime lives in [`cafe-gd-runtime`](https://github.com/Nikita56792/cafe-gd-runtime), and the Buckshot Roulette Wii U integration layer lives in [`buckshot-roulette-wiiu`](https://github.com/Nikita56792/buckshot-roulette-wiiu).

## Pipeline Stages

1. **GDScript to C++20 Transpilation**
   - `gd_to_cpp_transpiler.py` lowers GDScript classes, `@export` declarations, signal connections, and `await` expressions into C++20 headers/sources targeting `co::Task` coroutines (`await get_tree().create_timer(t).timeout` -> `co_await co::wait(t)`).
   - `gdscript_diagnostics.py` and `scene_signal_records.py` validate signal signatures and catch unsupported GDScript constructs in strict mode before emitting files.
   - `gen_manager_factory.py` generates the script-stem factory (`manager_factory.h` / `manager_factory.cpp`) and `ExportBinder` dispatch table from the transpiled headers.
   - `postfix_generated.sh`, `audit_binds.py`, and `check_generated.sh` post-process and audit generated bindings.

2. **Scene, Animation, and Localization Extraction**
   - `extract_main_layout.py` and `export_*_scenes.py` / `export_gameplay_prefabs.py` parse Godot `.tscn` / `.tres` hierarchies into deterministic text `.layout` manifests.
   - `extract_autoplay_animations.py` extracts Godot `AnimationPlayer` tracks, curves, and method/audio call keys into `.autoplay` files.
   - `export_scene_manifest.gd`, `export_skinned_meshes.gd`, `export_native_textures.gd`, and `export_lobby_canvas.gd` run under headless Godot to dump resolved resource manifests, bind poses, and native textures.
   - `build_binary_scenes.cpp` / `build_binary_scenes.py` compile text `.layout` and `.autoplay` files into big-endian binary `.blayout` (`OBL1`) and `.bautoplay` (`OBA1`) files and round-trip verify field-for-field equality.
   - `export_localization.py` exports game translation catalogs for the runtime localization table.

3. **Asset Conversion and `OBPK` Packing**
   - `convert_meshes.py` and `convert_embedded_meshes.py` convert geometry to big-endian GPU-ready vertex/index streams; `bake_cup_self_shadow.py` bakes static self-shadowing data where required.
   - `convert_textures.py` converts textures for Wii U GX2 upload policies; `build_font_atlases.py` and `generate_bitmap_font.py` rasterize glyph atlases from user-supplied TTF/OTF fonts.
   - `convert_audio.py` transcodes audio to Wii U WAV assets (PCM16 or 4-bit Microsoft IMA-ADPCM, `wFormatTag = 0x0011`, matching `wav_decoder.h` in `cafe-gd-runtime`).
   - `build_asset_packs.py` and `lz4_pack_helper.cpp` pack scene-grouped assets into big-endian LZ4-compressed `OBPK` v2 archives to avoid per-file Wii U FSA open/stat overhead.

4. **CafeGLSL Shader Compilation**
   - `prepare_cafeglsl.py` locates or provisions the pinned host `cafeglsl` compiler (`1.0.0-rc1`).
   - `build_cas_source.py`, `build_source_postprocess.py`, `translate_lobby_canvas.py`, and `translate_procedural_sky.py` assemble GLSL shader sources (including AMD FidelityFX CAS 720p->1080p upscaling variants).
   - `compile_cafeglsl.py` compiles all 28 vertex/pixel shader pairs (24 core renderer/post/sky pairs + 4 lobby canvas pairs) into GX2 `.gsh` (GFD) binaries and statically verifies explicit uniform blocks, zero UBO `VFETCH` instructions (`RID:128..159`), zero `ELSE` opcodes, and R700-safe stack depth.

## Binary Formats

| Format | Magic | Endianness | Purpose |
| --- | --- | --- | --- |
| `.blayout` | `OBL1` | Big-endian | Compiled scene hierarchy, transforms, materials, lights, and `@export` bindings |
| `.bautoplay` | `OBA1` | Big-endian | Compiled `AnimationPlayer` keyframes, curves, and timed callbacks |
| `.pack` | `OBPK` (v1/v2) | Big-endian | Indexed archive with 16-byte header, 24-byte directory entries, UTF-8 name table, and optional raw LZ4 block payloads (4-byte BE uncompressed size prefix, 4-byte aligned in v2, ordered by scene bucket) |
| `.wav` | `RIFF`/`WAVE` | Little-endian | PCM (`0x0001`) or 4-bit IMA-ADPCM (`0x0011`) with `fact` chunk for O(1) block seeking |
| `.gsh` | `Gfx2` | Big-endian | Precompiled Wii U GX2 GFD shader container emitted by CafeGLSL |

## Repository Layout

```text
.
├── gd_to_cpp_transpiler.py        # GDScript -> C++20 coroutine transpiler
├── gdscript_diagnostics.py        # Static diagnostics for unsupported constructs
├── scene_signal_records.py        # Signal signature & binding metadata
├── gen_manager_factory.py         # Generates manager_factory.{h,cpp}
├── postfix_generated.sh           # Post-processing fixes for transpiled units
├── audit_binds.py                 # Verifies @export bindings against scene layouts
├── check_generated.sh             # Syntax/compile check helper for generated C++
├── extract_main_layout.py         # Godot .tscn/.tres -> .layout extractor
├── extract_autoplay_animations.py # Godot AnimationPlayer -> .autoplay extractor
├── build_binary_scenes.{cpp,py}   # .layout/.autoplay -> OBL1/OBA1 binary compiler
├── build_asset_packs.py           # Scene-bucketed OBPK v2 archive builder
├── lz4_pack_helper.cpp            # Native LZ4 block compressor invoked by build_asset_packs.py
├── convert_audio.py               # Audio transcoding to PCM / 4-bit IMA-ADPCM WAV
├── convert_textures.py            # Texture conversion for GX2 upload
├── convert_meshes.py              # External mesh conversion
├── convert_embedded_meshes.py     # Embedded Godot mesh conversion
├── compile_cafeglsl.py            # Host CafeGLSL shader compiler & R700 verifier
├── prepare_cafeglsl.py            # Host CafeGLSL toolchain locator
├── build_gx2_shaders.py           # Legacy/auxiliary GX2 shader builder
├── build_cas_source.py            # AMD CAS GLSL source generator
├── build_source_postprocess.py    # Postprocess shader variant generator
├── build_font_atlases.py          # Runtime font atlas generator
├── generate_bitmap_font.py        # 128x128 CP1252 fallback bitmap font generator
├── export_*.py / export_*.gd      # Scene, prefab, localization, and Godot-side exporters
├── translate_lobby_canvas.py      # Lobby shader translation
├── translate_procedural_sky.py    # Procedural sky shader translation
├── bake_cup_self_shadow.py        # Offline self-shadow baker
└── tests/                         # Host C++ and Python unit/parity tests & fixtures
```

## Usage Examples

Requirements: Python 3.11+, Pillow, NumPy, FFmpeg (for audio conversion), a C++20 host compiler (`clang++` or `g++` for `build_binary_scenes.cpp`, `lz4_pack_helper.cpp`, and host tests), and CafeGLSL `1.0.0-rc1` (for `.gsh` compilation).

```bash
# Transpile a single GDScript file
python3 gd_to_cpp_transpiler.py \
    --input path/to/scripts/MusicManager.gd \
    --outdir path/to/ports/wiiu/src/generated/

# Batch-transpile a script directory
python3 gd_to_cpp_transpiler.py \
    --batch path/to/scripts/ \
    --outdir path/to/ports/wiiu/src/generated/

# Compile .layout / .autoplay text files into OBL1 / OBA1 binaries
python3 build_binary_scenes.py --scenes-dir path/to/ports/wiiu/content/scenes

# Compile GX2 shaders with pinned CafeGLSL
python3 compile_cafeglsl.py \
    --compiler /path/to/cafeglsl/bin/glslcompiler \
    --source path/to/ports/wiiu/src/gfx/runtime_shader_sources.h \
    --cas-header path/to/ports/wiiu/src/gfx/runtime_post_source.h \
    --output path/to/ports/wiiu/content/shaders

# Run transpiler semantic tests
python3 -m unittest discover -s tests -p "test_*.py"
```

## Legal Notice

This repository contains only original build tools, transpiler code, and synthetic test fixtures. No copyrighted game scripts, textures, meshes, fonts, or audio assets are included. Users must supply their own legally obtained game files when running this pipeline.

## License

Released under the **MIT License** — see [LICENSE](LICENSE).

This software is provided **"AS IS"**, without warranty of any kind, express or implied. In no event shall the authors or copyright holders be liable for any claim, damages, or other liability arising from its use.
