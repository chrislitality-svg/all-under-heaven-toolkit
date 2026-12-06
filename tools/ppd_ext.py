#!/usr/bin/env python3
"""Extend ppd_stats with the HLCI (connectivity) census and section sizes.
Layout per CAIME PpdFile.cs; validated against retail Attila main_attila_map ppd.
"""
import sys, struct, os
d = open(sys.argv[1], 'rb').read(); p = 0
magic, ver, nland = struct.unpack_from('<QIi', d, p); p += 16
for _ in range(nland):
    n = struct.unpack_from('<i', d, p)[0]; p += 4 + n
w, h = struct.unpack_from('<HH', d, p); p += 4
hex_off = p; p += w * h * 8
nmc_off = p
nmc = struct.unpack_from('<i', d, p)[0]; p += 4 + 2 * nmc
ntg_off = p
ntg = struct.unpack_from('<H', d, p)[0]; p += 2
groups = [struct.unpack_from('<HH', d, p + 4 * i) for i in range(ntg)]
p += 4 * ntg
hlci = [g[0] for g in groups]
print(f'grid {w}x{h}  land regions {nland}  movement costs {nmc}  tile groups {ntg}')
print(f'hex block   {hex_off:>9,} .. {hex_off + w*h*8:>9,}  ({w*h*8:,} B = 8 B/hex)')
print(f'tile groups {ntg_off:>9,} .. {p:>9,}')
print(f'distinct HLCI (connectivity areas): {len(set(hlci))}  max={max(hlci)}  cap=255')
sizes = {}
for v in sorted(set(hlci)):
    sizes[v] = sum(1 for x in hlci if x == v)
print('largest connectivity areas (HLCI: tile groups):',
      sorted(sizes.items(), key=lambda kv: -kv[1])[:6])
cache = ntg * ntg * 4
print(f'heuristic cache {cache:,} B  -> ppd total at {ntg} groups = '
      f'{p + cache:,} B before tail sections')
