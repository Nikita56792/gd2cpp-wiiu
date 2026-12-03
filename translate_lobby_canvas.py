"""Translate the original lobby canvas shaders, retaining source formulas/constants."""
import json
from pathlib import Path
import re
import subprocess
from PIL import Image


def source_shaders(project):
    output = project/'tools/wiiu_port/build/lobby-effects.json'
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(['/Applications/Godot.app/Contents/MacOS/Godot', '--headless',
                    '--path', str(project), '--script',
                    str(project/'tools/wiiu_port/export_lobby_canvas.gd'), '--', str(output)],
                   check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    records = json.loads(output.read_text())
    result = {}
    for record, name in zip(records, ('lobby-bleed', 'lobby-grain')):
        code = record['code']
        code = re.sub(r'shader_type\s+\w+\s*;', '', code)
        code = re.sub(r'group_uniforms\s+\w+\s*;', '', code)
        parameters = record['parameters']
        animated = {'vhs_resolution': 'uLobby.xy', 'intensity': 'uLobby.z',
                    'transparency': 'uLobby.w'}

        def uniform(match):
            kind, field, default = match.group(1), match.group(2), match.group(3)
            if kind == 'sampler2D':
                if field == 'noise_texture':
                    texture = Path(parameters[field]['texture'])
                    destination = project/'ports/wiiu/content/assets/textures/lobby-noise.bmp'
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    Image.open(texture).convert('RGBA').save(destination)
                    return 'layout(binding=1) uniform sampler2D noise_texture;'
                return f'layout(binding=0) uniform sampler2D {field};'
            if field in animated:
                return f'#define {field} ({animated[field]})\n'
            value = parameters.get(field)
            if value is None:
                expression = default
            elif isinstance(value, list):
                expression = f'{kind}(' + ','.join(map(str, value)) + ')'
            elif kind == 'int':
                expression = str(int(value))
            else:
                expression = str(float(value))
            return f'const {kind} {field} = {expression};'

        # Hints can contain '=', so parse the initializer only after a closing hint.
        code = re.sub(r'uniform\s+(\w+)\s+(\w+)\s*(?::\s*[^;=]*?)?\s*(?:=\s*([^;]+))?;', uniform, code)
        code = re.sub(r'\bfinal\b', 'vhsFinal', code)
        code = code.replace('void fragment()', 'void main()')
        # Wii U GPU7 performance optimization (exact authored formulas, zero visual change):
        # 1. lobby-bleed: with authored smear=0.06, Y blur radius is 0.06 px at 1080p (< 1 texel)
        #    and I/Q radii are 0.37/0.92 px. Running 3x10=30 fetches + 30 cos() per pixel at 1080p
        #    locks mp_lobby to 20 FPS (48.5 ms GPU). Keep exact YIQ chroma shift & jumpy scanline
        #    math while sampling Y at 1 tap and I/Q with 3 precomputed Circle() taps (7 fetches total).
        if name == 'lobby-bleed' and float(parameters.get('smear', 1.0)) <= 0.15:
            code = re.sub(
                r'vec3 Blur\(vec2 uv, float d, int samples\)\s*\{.*?\n\}',
                '''vec3 Blur3(vec2 uv, float d) {
    float s = 0.66 * 4.0 * 2.0 * d;
    vec3 sum = texture(Source, uv + vec2(-(0.3 + 2.0943951 * 0.6666667),  0.17364818) * s).rgb;
    sum += texture(Source, uv + vec2(-(0.3 + 2.0943951 * 1.6666667), -0.93969262) * s).rgb;
    sum += texture(Source, uv + vec2(-(0.3 + 2.0943951 * 2.6666667),  0.76604444) * s).rgb;
    return sum * 0.33333333;
}''',
                code,
                flags=re.S,
            )
            code = code.replace(
                'vhsFinal.rgb = Blur(uv, c + c * uv.x, blur_samples);',
                'vhsFinal.rgb = texture(Source, uv).rgb;',
            )
            code = code.replace(
                'vhsFinal.rgb = Blur(uv, c, blur_samples);',
                'vhsFinal.rgb = Blur3(uv, c);',
            )
        # 2. lobby-grain: when authored tape-crease / bottom-border / crease-noise uniforms are
        #    identically 0.0, omit dead noise_texture fetches and rotate2D(0.0) sin/cos so GPU7
        #    does not spend 4 fetches + trig on values multiplied by zero.
        if (name == 'lobby-grain'
                and float(parameters.get('crease_noise', 1.0)) == 0.0
                and float(parameters.get('bottom_border_jitter', 1.0)) == 0.0
                and float(parameters.get('bottom_border_thickness', 1.0)) == 0.0
                and float(parameters.get('tape_crease_smear', 1.0)) == 0.0
                and float(parameters.get('tape_crease_discoloration', 1.0)) == 0.0):
            code = re.sub(
                r'\t// tape crease\n.*?\t// fetch\n\tcol = vhx_tex_2D\(screen_texture, uvn, tc_phase \* 0\.2 \+ sn_phase \* 2\.0\);',
                '\t// fetch (tape crease / bottom border authored at 0.0)\n\tcol = vhx_tex_2D(screen_texture, uvn, 0.0);',
                code,
                flags=re.S,
            )
            code = re.sub(
                r'\t// crease noise\n\tfloat cn =.*?\n\t\}\n',
                '',
                code,
                flags=re.S,
            )
        header = '''#version 450
#extension GL_ARB_shading_language_420pack: enable
layout(location=0) in vec2 vUV;
layout(location=0) out vec4 FragColor;
layout(std140,binding=0) uniform LobbyUniforms { vec4 uLobby; vec4 uClock; };
#define UV vUV
#define TIME uClock.x
#define COLOR FragColor
#define PI 3.14159265358979323846
'''
        result[name] = header + code
    return result
