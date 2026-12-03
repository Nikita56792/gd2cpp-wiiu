#!/usr/bin/env python3
"""Compile the actual renderer shaders on the host, preserving block bindings."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import tempfile


def verify_gsh_vs_ps_interface(name: str, payload: bytes, disasm: str) -> tuple[int, int]:
    """Verify GFD R700 VS/PS interface and real-hardware CF stack safety."""
    assert payload[:4] == b'Gfx2', f'{name}: expected Gfx2 container'
    pos = 32
    vs_prog = b''
    num_ps_in = None
    ps_sq_res = None
    while pos + 32 <= len(payload):
        magic, hdr_sz, _, _, btype, data_sz, _, _ = struct.unpack_from('>4sIIIIIII', payload, pos)
        assert magic == b'BLK{', f'{name}: invalid GFD block'
        body = payload[pos + hdr_sz : pos + hdr_sz + data_sz]
        pos += hdr_sz + data_sz
        if btype == 5:
            vs_prog = body
        elif btype == 6:
            ps_sq_res = struct.unpack_from('>I', body, 0)[0]
            num_ps_in = struct.unpack_from('>I', body, 16)[0]
    assert vs_prog and num_ps_in is not None and ps_sq_res is not None, (
        f'{name}: missing VS program or PS header'
    )
    param_exps = []
    pos_exps = 0
    for i in range(0, len(vs_prog) - 7, 8):
        w0, w1 = struct.unpack_from('<II', vs_prog, i)
        inst_alu = (w1 >> 26) & 0xF
        inst_non_alu = (w1 >> 23) & 0x7F
        if inst_alu not in (8, 9, 10, 11) and inst_non_alu in (0x27, 0x28):
            etype = (w0 >> 13) & 3
            abase = w0 & 0x1FFF
            if etype == 2:
                param_exps.append(abase)
            elif etype == 1:
                pos_exps += 1
            if (w1 >> 21) & 1:
                break
    expected_params = list(range(num_ps_in))
    assert pos_exps >= 1, f'{name}: VS emitted no POS export'
    assert param_exps == expected_params, (
        f'{name}: VS EXP PARAM mismatch (emitted {param_exps}, PS expects {expected_params})'
    )
    ps_gprs = ps_sq_res & 0xFF
    ps_stack = (ps_sq_res >> 8) & 0xFF
    else_cnt = len(re.findall(r'\bELSE\b', disasm))
    push_cnt = len(re.findall(r'\bALU_PUSH_BEFORE\b', disasm))
    assert else_cnt == 0, (
        f'{name}: R700 unsafe CF ELSE instructions emitted ({else_cnt}); risks GPU7 hang on real Wii U'
    )
    if name.startswith('mesh') or name in ('post-native', 'post-native-envonly', 'post-cas-light', 'post-cas-light-envonly'):
        assert ps_stack == 0 and push_cnt == 0, (
            f'{name}: shader must be branchless zero-stack (got stack={ps_stack} push={push_cnt})'
        )
    else:
        assert ps_stack <= 1, f'{name}: excessive PS CF stack ({ps_stack})'
    return ps_gprs, ps_stack


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compiler', type=Path, required=True)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--cas-header', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    source = args.source.read_text()
    shaders = dict(re.findall(r'static constexpr const char\* (kRuntime\w+Shader) = R"\((.*?)\)";', source, re.S))
    from build_source_postprocess import generate
    shaders.update(generate(Path(__file__).resolve().parents[2]))
    from translate_procedural_sky import generate as procedural_sky
    shaders.update(procedural_sky(Path(__file__).resolve().parents[2], shaders['kRuntimeSkyPixelShader']))
    cas = re.search(r'R"FFXCAS\((.*?)\)FFXCAS"', args.cas_header.read_text(), re.S).group(1)
    pairs = {
        'mesh': ('MeshVertex', 'MeshPixel'),
        'mesh-lit-pow8': ('MeshVertex', 'MeshLitPow8Pixel'),
        'mesh-lit-fast': ('MeshVertex', 'MeshLitFastPixel'),
        'mesh-lit-pow4': ('MeshVertex', 'MeshLitPow4Pixel'),
        'mesh-lit-fast2': ('MeshVertex', 'MeshLitFast2Pixel'),
        'mesh-lit-pow2': ('MeshVertex', 'MeshLitPow2Pixel'),
        'mesh-lit-att1-8': ('MeshVertex', 'MeshLitAtt1_8Pixel'),
        'mesh-lit-att1-5': ('MeshVertex', 'MeshLitAtt1_5Pixel'),
        'mesh-lit-att1-4': ('MeshVertex', 'MeshLitAtt1_4Pixel'),
        'mesh-lit-att1-2': ('MeshVertex', 'MeshLitAtt1_2Pixel'),
        'mesh-lit-att1-1': ('MeshVertex', 'MeshLitAtt1_1Pixel'),
        'mesh-lit-dir1': ('MeshDirVertex', 'MeshLitDir1Pixel'),
        'mesh-lit-0': ('MeshUnshadedVertex', 'MeshLit0Pixel'),
        'mesh-unshaded': ('MeshUnshadedVertex', 'MeshUnshadedPixel'),
        'ui': ('UIVertex', 'UIPixel'),
        'ui-solid': ('UISolidVertex', 'UISolidPixel'),
        'post-native': ('PostVertex', 'PostNoCasPixel'),
        'post-native-envonly': ('PostVertex', 'PostNoCasEnvOnlyPixel'),
        'post-cas': ('PostVertex', 'PostPixel'),
        'post-cas-light': ('PostVertex', 'PostLightCasPixel'),
        'post-cas-light-envonly': ('PostVertex', 'PostLightCasEnvOnlyPixel'),
        'sky': ('SkyVertex', 'SkyPixel'),
        'procedural-sky': ('SkyVertex', 'ProceduralSkyPixel'),
        'sky-copy': ('SkyVertex', 'SkyCopyPixel'),
    }
    from translate_lobby_canvas import source_shaders
    lobby = source_shaders(Path(__file__).resolve().parents[2])
    for name, code in lobby.items():
        key = name.replace('-', '').title()
        shaders['kRuntime'+key+'Shader'] = code
        pairs[name] = ('PostVertex', key)
    # Remove retired skinned VFETCH shaders if left over from earlier builds
    for stale in ('native-mesh-skinned.gsh', 'native-mesh-skinned-unshaded.gsh'):
        stale_path = args.output / stale
        if stale_path.exists():
            stale_path.unlink()
    manifest = {'format': 1, 'uniform_mode': 'block', 'shaders': {}}
    args.output.mkdir(parents=True, exist_ok=True)
    unsafe_vfetch_re = re.compile(r'\bVFETCH\b.*\bRID:(?:12[89]|1[345]\d)\b')
    with tempfile.TemporaryDirectory(prefix='openbr-shaders-') as temporary:
        tmp = Path(temporary)
        for name, (vertex, pixel) in pairs.items():
            texts = [shaders['kRuntime' + kind + 'Shader'].replace('// CAS_IMPLEMENTATION', cas)
                     for kind in (vertex, pixel)]
            files = [tmp / (name + suffix) for suffix in ('.vert', '.frag')]
            for file, text in zip(files, texts):
                file.write_text(text)
            output = tmp / (name + '.gsh')
            res = subprocess.run([str(args.compiler.resolve()), '-vs', str(files[0]), '-ps', str(files[1]),
                                  '--uniform-mode', 'block', '-v', '-o', str(output)],
                                 capture_output=True, text=True, check=True)
            disasm = (res.stdout or '') + '\n' + (res.stderr or '')
            bad = unsafe_vfetch_re.findall(disasm)
            assert not bad, f'{name}: unsafe constant-buffer VFETCH emitted (hangs real Wii U GPU): {bad[:3]}'
            payload = output.read_bytes()
            ps_gprs, ps_stack = verify_gsh_vs_ps_interface(name, payload, disasm)
            destination = args.output / ('native-' + name + '.gsh')
            destination.write_bytes(payload)
            manifest['shaders'][name] = {'source_sha256': hashlib.sha256('\0'.join(texts).encode()).hexdigest(),
                                         'sha256': hashlib.sha256(payload).hexdigest(), 'bytes': len(payload),
                                         'ps_gprs': ps_gprs, 'ps_stack': ps_stack}
    (args.output / 'native-shaders.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(f'PASS: all {len(pairs)} source shader pairs compiled with explicit uniform blocks, zero UBO VFETCH, zero ELSE & R700-safe stack')


if __name__ == '__main__':
    main()
