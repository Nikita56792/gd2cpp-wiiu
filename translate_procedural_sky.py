"""Translate the authored MP ShaderMaterial sky, retaining its noise and colors."""
from pathlib import Path
import re

SKY_RESOURCE = 'multiplayer/misc/mp_sky shader.tres'
SKY_SHADER = 'multiplayer/misc/mp_shader_sky.gdshader'

def generate(root: Path, sky_shader: str) -> dict[str, str]:
    code=(root/SKY_SHADER).read_text()
    material=(root/SKY_RESOURCE).read_text()
    params=dict(re.findall(r'^shader_parameter/(\w+) = (.+)$',material,re.M))
    def uniform(m):
        kind,name,hint,default=m.groups()
        value=params.get(name,default).strip()
        if kind=='sampler2D':
            assert value=='null' or name=='stars_texture'
            return '' # Authored star texture is null (black).
        if value.startswith('Color('):
            values=[float(x) for x in value[6:-1].split(',')[:3]]
            if 'source_color' in hint:
                values=[v/12.92 if v<.04045 else ((v+.055)/1.055)**2.4 for v in values]
            value='vec3('+','.join(format(v,'.10g') if v%1 else f'{v:.1f}' for v in values)+')'
        if kind=='float' and '.' not in value:value+='.0'
        return f'const {kind} {name} = {value};'
    code=re.sub(r'^\s*uniform (\w+) (\w+)([^=;]*)=\s*(.+?);',uniform,code,flags=re.M)
    assert params.get('stars_texture') == 'null', 'Textured stars need a bound GX2 sampler'
    code=re.sub(r'^\s*uniform sampler2D[^;]*;', '', code, flags=re.M)
    code=re.sub(r'^\s*(?:shader_type|render_mode|group_uniforms)[^;]*;[^\n]*','',code,flags=re.M)
    code=code.replace('void sky()','vec3 sourceSky(vec3 EYEDIR)')
    code=code.replace('float time = overwritten_time', 'vec3 COLOR;\n\tfloat time = overwritten_time')
    code=re.sub(r'texture\( stars_texture, _stars_uv \).rgb','vec3(0.0)',code)
    # Unroll the source's five octaves rather than maintaining a nested GPU CF stack.
    loop=re.search(r'for\( int i = 0; i < OCTAVES; i\+\+ \)\s*\{(.*?)\n\s*\}',code,re.S)
    assert loop
    octaves=int(re.search(r'const int OCTAVES = (\d+);',code)[1])
    code=code[:loop.start()]+('\n'.join('{'+loop[1]+'\n}' for _ in range(octaves)))+code[loop.end():]
    end=code.rfind('}')
    code=code[:end]+'\nreturn COLOR;\n'+code[end:]
    # Same ACES/linear-to-display transfer as the native panorama sky.
    aces=sky_shader[sky_shader.index('vec3 acesTonemap'):sky_shader.index('void main()')]
    prefix='''#version 450
#extension GL_ARB_shading_language_420pack: enable
layout(location=0) in vec2 vUV;
layout(location=0) out vec4 FragColor;
layout(std140,binding=0) uniform SkyUniforms {
 vec4 uRight; vec4 uUp; vec4 uForward; vec4 uSkyParams; vec4 uSun;
};
#define TIME uSkyParams.z
#define PI 3.14159265358979323846
#define LIGHT0_DIRECTION uSun.xyz
#define LIGHT0_ENABLED true
#define LIGHT1_DIRECTION vec3(0.0,-1.0,0.0)
#define LIGHT1_ENABLED false
'''
    main='''
void main() {
 vec3 ray=normalize(uForward.xyz+uRight.xyz*(2.0*vUV.x-1.0)+uUp.xyz*(1.0-2.0*vUV.y));
 vec3 mapped=acesTonemap(sourceSky(ray)*uSkyParams.x*uSkyParams.y);
 vec3 srgb=mix(mapped*12.92,1.055*pow(max(mapped,vec3(0.0)),vec3(1.0/2.4))-0.055,step(vec3(0.0031308),mapped));
 FragColor=vec4(srgb,1.0);
}
'''
    copy='''#version 450
#extension GL_ARB_shading_language_420pack: enable
layout(location=0) in vec2 vUV;
layout(location=0) out vec4 FragColor;
layout(binding=0) uniform sampler2D uSky;
void main(){FragColor=texture(uSky,vUV);}
'''
    return {'kRuntimeProceduralSkyPixelShader':prefix+aces+code+main,'kRuntimeSkyCopyPixelShader':copy}
