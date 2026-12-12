#!/bin/bash
# Build winmm.dll (32-bit proxy) with mingw-w64. Output should match SHA-256 in README.md byte for byte.
set -e
cd "$(dirname "$0")"
CC=${CC:-i686-w64-mingw32-gcc}
$CC -O2 -Wall -shared -nostdlib -fno-builtin -fno-stack-protector -fno-tree-loop-distribute-patterns \
  -o winmm.dll -msse2 -mfpmath=sse diag.c battle.c xg.c tdb.c xv.c stubs.S fwd.S xiyu_patch.c winmm.def \
  -Wl,--no-insert-timestamp -Wl,--enable-stdcall-fixup -Wl,--kill-at -Wl,-e,_DllMain@12 -lkernel32 -luser32 -lgcc
shasum -a 256 winmm.dll 2>/dev/null || sha256sum winmm.dll
