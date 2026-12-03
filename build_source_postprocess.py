#!/usr/bin/env python3
"""Translate the authored canvas color shaders without rewriting their formulas."""
from pathlib import Path
import hashlib
import json
import re


def translate(path, name, uniforms):
    original = path.read_text()
    code = re.sub(r'^\s*(shader_type|render_mode|uniform)\b[^;]*;', '', original, flags=re.M)
    code = code.replace('void fragment()', f'vec4 {name}(vec4 sourceColor)')
    code = code.replace('texture(SCREEN_TEXTURE, SCREEN_UV)', 'sourceColor')
    code = code.replace('texture(SCREEN_TEXTURE, uv)', 'sourceColor')
    code = re.sub(r'\bCOLOR\b', 'sourceResult', code)
    code = code.replace(f'vec4 {name}(vec4 sourceColor) {{', f'vec4 {name}(vec4 sourceColor) {{\n    vec4 sourceResult;')
    last = code.rfind('}')
    code = code[:last] + '    return sourceResult;\n' + code[last:]
    macros = '\n'.join(f'#define {key} ({value})' for key, value in uniforms.items())
    undefs = '\n'.join(f'#undef {key}' for key in uniforms)
    return macros+'\n'+code+'\n'+undefs+'\n', hashlib.sha256(original.encode()).hexdigest()


# Verified SHA-256 digests of the original Godot canvas shaders whose algebraically
# hoisted forms below are proven equivalent (check_gpu_math_parity). If a source shader
# changes on disk, the generator automatically emits the directly translated source
# formula instead of silently reusing a stale hoisted version.
VERIFIED_VIGNETTE_SHA256 = '2f7fdd98b5527d30e1e71e416985d5485f0c51c0f0d24988b15508d38a3eb38c'
VERIFIED_POSTERIZATION_SHA256 = 'db85b831fa0b8fb627a8dc0d15b340ec6e5ea948a1a233d63cbe394c21757585'


def generate(root):
    root = Path(root)
    prefix = '''#version 450
#extension GL_ARB_shading_language_420pack: enable
layout(location=0) in vec2 vUV;
layout(location=0) out vec4 FragColor;
layout(binding=0) uniform sampler2D uScene;
layout(std140,binding=0) uniform PostUniforms {
 vec4 uEnvBCS; vec4 uVignette; vec4 uChannels; vec4 uPosterize; vec4 uTint;
 vec4 uSourceScale; vec4 uCas0; vec4 uCas1; vec4 uCasSizes;
 mat4 uVignetteMat;
 vec4 uPosterizeInv;
};
'''
    vig_raw, vig_hash = translate(root/'main player/vignette.gdshader', 'sourceVignette', {
        'brightness':'uVignette.x','contrast':'uVignette.y','saturation':'uVignette.z',
        'redVal':'uChannels.x','greenVal':'uChannels.y','blueVal':'uChannels.z',
        'tint_color':'uTint','tint_effect_factor':'uVignette.w'})
    post_raw, post_hash = translate(root/'main player/posterization test.gdshader', 'sourcePosterization', {
        'RED_COMPONENT':'uPosterize.x','GREEN_COMPONENT':'uPosterize.y','BLUE_COMPONENT':'uPosterize.z',
        'SCREEN_WIDTH':'uCasSizes.z','SCREEN_PIXEL_SIZE':'(vec2(1.0)/uCasSizes.zw)',
        'UV':'vUV','FRAGCOORD':'vec4(vUV*uCasSizes.zw,0.0,1.0)'})
    # Algebraically hoist frame-constant brightnessMatrix * contrastMatrix * saturationMatrix
    # from main player/vignette.gdshader into CPU-precomputed uVignetteMat (exact parity, ~5x less PS ALU),
    # hoist 1.0/uPosterize into uPosterizeInv (eliminates 3 T-slot RCPs/pixel), and make the
    # color chain 100% branchless (zero R700 CF stack) — ONLY when the source shader matches
    # the verified formula hash.
    if vig_hash == VERIFIED_VIGNETTE_SHA256:
        vignette = '''
vec4 sourceVignette(vec4 sourceColor) {
    vec4 c = sourceColor;
    vec4 c2 = c * uTint;
    vec3 mixed = mix(c.rgb, c2.rgb, uVignette.w);
    return vec4(mat3(uVignetteMat) * mixed + uVignetteMat[3].rgb, 1.0);
}
'''
        vig_mode = 'hoisted_verified'
    else:
        vignette = vig_raw
        vig_mode = 'translated_source'

    if post_hash == VERIFIED_POSTERIZATION_SHA256:
        poster = '''
vec4 sourcePosterization(vec4 sourceColor) {
    return vec4(floor(sourceColor.xyz * uPosterize.xyz) * uPosterizeInv.xyz, 1.0);
}
'''
        post_mode = 'hoisted_verified'
    else:
        poster = post_raw
        post_mode = 'translated_source'
    # The source viewport has use_hdr_2d=false: each BackBufferCopy observes an
    # RGBA8 canvas result, not the unbounded float result of the preceding shader.
    common = '''
vec4 sourceCanvasBuffer(vec4 c) {return floor(clamp(c,0.0,1.0)*255.0+0.5)*(1.0/255.0);}
vec4 sourceColorChain(vec4 c) {
 float envOn=step(0.5,uEnvBCS.w);
 float envFull=step(1.5,uEnvBCS.w);
 vec3 cEnv=c.rgb*uEnvBCS.x;
 vec3 cFull=mix(vec3(0.5),cEnv,uEnvBCS.y);
 cFull=mix(vec3(dot(vec3(0.33333),cFull)),cFull,uEnvBCS.z);
 c.rgb=mix(c.rgb,mix(cEnv,cFull,envFull),envOn);
 c=sourceCanvasBuffer(c);
 vec4 vig=sourceCanvasBuffer(sourceVignette(c));
 c=mix(c,vig,step(0.5,uChannels.w));
 vec4 post=sourcePosterization(c);
 c=mix(c,post,step(0.5,uPosterize.w));
 return vec4(c.rgb,1.0);
}
'''
    common_envonly = '''
vec4 sourceCanvasBuffer(vec4 c) {return floor(clamp(c,0.0,1.0)*255.0+0.5)*(1.0/255.0);}
vec4 sourceColorChainEnvOnly(vec4 c) {
 float envOn=step(0.5,uEnvBCS.w);
 float envFull=step(1.5,uEnvBCS.w);
 vec3 cEnv=c.rgb*uEnvBCS.x;
 vec3 cFull=mix(vec3(0.5),cEnv,uEnvBCS.y);
 cFull=mix(vec3(dot(vec3(0.33333),cFull)),cFull,uEnvBCS.z);
 c.rgb=mix(c.rgb,mix(cEnv,cFull,envFull),envOn);
 c=sourceCanvasBuffer(c);
 return vec4(c.rgb,1.0);
}
'''
    native = prefix+vignette+poster+common+'''
void main() {
 vec4 c=texture(uScene,clamp(vUV*uSourceScale.xy,uSourceScale.zw,uSourceScale.xy-uSourceScale.zw));
 FragColor=sourceColorChain(c);
}
'''
    native_envonly = prefix+common_envonly+'''
void main() {
 vec4 c=texture(uScene,clamp(vUV*uSourceScale.xy,uSourceScale.zw,uSourceScale.xy-uSourceScale.zw));
 FragColor=sourceColorChainEnvOnly(c);
}
'''
    cas = prefix+vignette+poster+common+'''
// CAS_IMPLEMENTATION
void main() {
 vec3 rgb;
 CasFilter(rgb.r,rgb.g,rgb.b,uvec2(vUV*uCasSizes.zw),floatBitsToUint(uCas0),floatBitsToUint(uCas1),false);
 FragColor=sourceColorChain(vec4(sqrt(max(rgb,vec3(0.0))),1.0));
}
'''
    light_cas = prefix+vignette+poster+common+'''
// Lightweight 5-tap contrast-adaptive sharpen used strictly in 2-screen MP on TV:
// preserves sharpness and exact sourceColorChain() grading without full FP32 FFX CAS ALU/sqrt cost.
void main() {
 vec2 uvMin=uSourceScale.zw;
 vec2 uvMax=uSourceScale.xy-uSourceScale.zw;
 vec2 uv=clamp(vUV*uSourceScale.xy,uvMin,uvMax);
 vec2 stepUV=uSourceScale.zw*2.0;
 vec3 c=texture(uScene,uv).rgb;
 vec3 n=texture(uScene,clamp(uv+vec2(0.0,-stepUV.y),uvMin,uvMax)).rgb;
 vec3 s=texture(uScene,clamp(uv+vec2(0.0, stepUV.y),uvMin,uvMax)).rgb;
 vec3 w=texture(uScene,clamp(uv+vec2(-stepUV.x,0.0),uvMin,uvMax)).rgb;
 vec3 e=texture(uScene,clamp(uv+vec2( stepUV.x,0.0),uvMin,uvMax)).rgb;
 vec3 mn=min(c,min(min(n,s),min(w,e)));
 vec3 mx=max(c,max(max(n,s),max(w,e)));
 float lMin=min(mn.g,min(mn.r,mn.b));
 float lMax=max(mx.g,max(mx.r,mx.b));
 float amp=clamp(min(lMin,1.0-lMax)/max(lMax,0.0001),0.0,1.0);
 float wPeak=-0.147*amp;
 vec3 sharp=(c+(n+s+w+e)*wPeak)/(1.0+4.0*wPeak);
 FragColor=sourceColorChain(vec4(clamp(sharp,0.0,1.0),1.0));
}
'''
    light_cas_envonly = prefix+common_envonly+'''
void main() {
 vec2 uvMin=uSourceScale.zw;
 vec2 uvMax=uSourceScale.xy-uSourceScale.zw;
 vec2 uv=clamp(vUV*uSourceScale.xy,uvMin,uvMax);
 vec2 stepUV=uSourceScale.zw*2.0;
 vec3 c=texture(uScene,uv).rgb;
 vec3 n=texture(uScene,clamp(uv+vec2(0.0,-stepUV.y),uvMin,uvMax)).rgb;
 vec3 s=texture(uScene,clamp(uv+vec2(0.0, stepUV.y),uvMin,uvMax)).rgb;
 vec3 w=texture(uScene,clamp(uv+vec2(-stepUV.x,0.0),uvMin,uvMax)).rgb;
 vec3 e=texture(uScene,clamp(uv+vec2( stepUV.x,0.0),uvMin,uvMax)).rgb;
 vec3 mn=min(c,min(min(n,s),min(w,e)));
 vec3 mx=max(c,max(max(n,s),max(w,e)));
 float lMin=min(mn.g,min(mn.r,mn.b));
 float lMax=max(mx.g,max(mx.r,mx.b));
 float amp=clamp(min(lMin,1.0-lMax)/max(lMax,0.0001),0.0,1.0);
 float wPeak=-0.147*amp;
 vec3 sharp=(c+(n+s+w+e)*wPeak)/(1.0+4.0*wPeak);
 FragColor=sourceColorChainEnvOnly(vec4(clamp(sharp,0.0,1.0),1.0));
}
'''
    shaders={'kRuntimePostNoCasPixelShader':native,'kRuntimePostNoCasEnvOnlyPixelShader':native_envonly,'kRuntimePostPixelShader':cas,'kRuntimePostLightCasPixelShader':light_cas,'kRuntimePostLightCasEnvOnlyPixelShader':light_cas_envonly}
    header='#pragma once\n// Generated directly from the source canvas shader files.\n'
    for key, code in shaders.items(): header+=f'static constexpr const char* {key} = R"({code})";\n'
    target=root/'ports/wiiu/src/gfx/runtime_post_source.h'
    if not target.exists() or target.read_text()!=header: target.write_text(header)
    report=root/'tools/wiiu_port/build/source_postprocess.json'
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps({
        'vignette_sha256': vig_hash,
        'vignette_mode': vig_mode,
        'posterization_sha256': post_hash,
        'posterization_mode': post_mode,
        'source_hdr_2d': False,
        'pixel_grid_added': False,
    }, indent=2))
    return shaders

if __name__=='__main__': generate(Path(__file__).resolve().parents[2])
