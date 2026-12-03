#!/usr/bin/env python3
"""Embed AMD's MIT-licensed FP32 FidelityFX CAS GLSL in the runtime post shader."""
from pathlib import Path
import sys
import subprocess

source=Path(sys.argv[1])
destination=Path(sys.argv[2])
text='#define A_GPU 1\n#define A_GLSL 1\n'+(source/'ffx_a.h').read_text()
text+='''
AF3 CasLoad(ASU2 p) {
    ivec2 pixel=clamp(p,ivec2(0),ivec2(uCasSizes.xy)-ivec2(1));
    return texelFetch(uScene,pixel,0).rgb;
}
void CasInput(inout AF1 r,inout AF1 g,inout AF1 b) { r*=r;g*=g;b*=b; }
'''
text+=(source/'ffx_cas.h').read_text()
# CafeGLSL's preprocessor is sensitive to the upstream portability header.
# Resolve its GPU/GLSL branches offline; feed the real compiler plain FP32 GLSL.
processed=subprocess.run(['clang','-E','-P','-x','c','-'],input=text,
                         text=True,capture_output=True,check=True)
text=processed.stdout
destination.parent.mkdir(parents=True,exist_ok=True)
destination.write_text('#pragma once\nstatic constexpr const char* kFidelityFXCasSource=R"FFXCAS('+text+')FFXCAS";\n')
