#!/usr/bin/env python3
"""Fetch a pinned, hash-verified official CafeGLSL host compiler, once."""
import argparse
import hashlib
from pathlib import Path
import platform
import tarfile
import urllib.request

VERSION = '1.0.0-rc1'
PACKAGES = {
    ('Darwin', 'arm64'): ('macos-arm64', '8bfd253ff82a6cd268a0df4a24eabb1da2324444816df81c34a8aa3f0aa24002'),
    ('Darwin', 'x86_64'): ('macos-x86_64', 'f798cdfa7493508422d0e70854b65101a8a6594cb300f3f9163778160fc0ae6f'),
    ('Linux', 'x86_64'): ('linux-x86_64', 'fdbd561539080f1db74ec3f248edee4e1988d329a4d20f2273c72adf55015f97'),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, required=True)
    args = parser.parse_args()
    target, expected = PACKAGES[(platform.system(), platform.machine())]
    package = f'cafeglsl-{VERSION}-{target}'
    args.cache.mkdir(parents=True, exist_ok=True)
    archive = args.cache / (package + '.tar.xz')
    if not archive.exists():
        temporary = archive.with_suffix('.download')
        url = f'https://github.com/Exzap/CafeGLSL/releases/download/v{VERSION}/{package}.tar.xz'
        with urllib.request.urlopen(url, timeout=60) as source, temporary.open('wb') as output:
            while block := source.read(1024 * 1024):
                output.write(block)
        temporary.replace(archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != expected:
        raise SystemExit('CafeGLSL archive SHA256 does not match the official release')
    binary = args.cache / package / 'bin/glslcompiler'
    with tarfile.open(archive) as bundle:
        member = bundle.extractfile(package + '/bin/glslcompiler')
        payload = member.read()
        if not binary.exists() or hashlib.sha256(binary.read_bytes()).digest() != hashlib.sha256(payload).digest():
            bundle.extractall(args.cache, filter='data')
    print(binary.resolve())


if __name__ == '__main__':
    main()
