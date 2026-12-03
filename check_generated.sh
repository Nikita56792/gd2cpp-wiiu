#!/bin/bash
# Check actual compiler exit codes and retain diagnostics. --integrated selects
# precisely the generated translation units linked into the Wii U executable.
set -euo pipefail
cd "$(dirname "$0")/../.."
DKP="${DEVKITPRO:-/opt/devkitpro}"
GPP="$DKP/devkitPPC/bin/powerpc-eabi-g++"
SRC=ports/wiiu/src
GEN="$SRC/generated"
CHECK_LOG="$(mktemp "${TMPDIR:-/tmp}/openbr-ppc.XXXXXX")"
trap 'rm -f "$CHECK_LOG"' EXIT
files=()
if [ "${1:-}" = --integrated ]; then
    while IFS= read -r stem; do files+=("$GEN/$stem.cpp"); done < <(python3 - <<'PY'
from pathlib import Path
import re
text = Path('ports/wiiu/CMakeLists.txt').read_text()
block = re.search(r'set\(INTEGRATED_GENERATED_SOURCES(.*?)\n\)',text,re.S).group(1)
print('\n'.join(re.findall(r'src/generated/(\w+)\.cpp',block)))
PY
)
elif [ "$#" -eq 0 ]; then
    files=("$GEN"/*.cpp)
else
    for stem in "$@"; do files+=("$GEN/$stem.cpp"); done
fi
failed=0
for file in "${files[@]}"; do
    if "$GPP" -std=c++20 -fcoroutines -fno-exceptions -fno-jump-tables -fno-rtti \
        -fpermissive -fsyntax-only -D__WIIU__ -D__WUT__ -DESPRESSO \
        -I"$SRC" -I"$DKP/wut/include" -I"$DKP/portlibs/ppc/include" \
        -I"$DKP/portlibs/wiiu/include" "$file" >"$CHECK_LOG" 2>&1; then
        printf '%s PASS\n' "$(basename "$file" .cpp)"
    else
        failed=$((failed+1))
        printf '%s FAIL\n' "$(basename "$file" .cpp)"
        cat "$CHECK_LOG"
    fi
done
printf 'Checked %d files; %d failed\n' "${#files[@]}" "$failed"
[ "$failed" -eq 0 ]
