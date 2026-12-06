#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hexbuild.py — Plan B campaign map source assembly for Attila (CAIME v15 map.hex).

Pipeline:
  resize         template (1016 cols) -> 1168 cols, per S0 T5 semantics
                 (columns 0..1015 byte-identical; each new column = copy of column 1015).
  paint-regions  append the 23 new Central Asia land regions (regions.csv order,
                 indices 187..209; vanilla sea indices remapped +23), paint their
                 hex sets (DRAFT compact blobs around each capital), set capital
                 town slots (MAIN slot 0), and apply pilot .hex_layer drafts to
                 painted hexes inside the pilot window.
  connect (v2)   read the v1 painted map and: sever the unintended
                 bukhara<->dahistan contact (regrow bukhara clear of vanilla
                 land), reshape bamiyan into a passable valley (weighted regrow
                 along the pilot's Hindu-Kush passes), absorb the residual
                 khujand lake fragment (37 hexes, U3), open 2-hex-wide vanilla
                 gates through merv/kath impassable rims where no passable
                 contact exists, and carve passable corridors (width >= 2 hexes)
                 realising all 28 design adjacency pairs from
                 attila_ca_design/30_regions (adjacency_check.csv order).
  validate       S0-style checks: region counts, contiguity, byte-level audit of
                 every change vs template/resize, sea-region adjacency rule
                 (CAIME RegionsValidator: beach/port-slot neighbours, >9 warning),
                 CRC32, optional cross-parse with s0/tools/maphex.py.
                 v2 additions when the map contains corridors: per-pair passable
                 edges, corridor width (no single-hex pinch between the two
                 capitals), unintended-adjacency rule, enclosed-region rule,
                 land budget.
  preview        PIL render of the regions layer (full map + eastern zoom).

Layer verification status (S0 judgement 2026-10-28):
  Impassable layer polarity: VERIFIED (1 = passable, row 0 first).
  GroundTypes / Climates / Attritions layer encodings: NOT VERIFIED in CAIME —
  applied only to painted hexes inside the pilot window and flagged UNVERIFIED
  in region_stats.csv / hexbuild_report.md.

Region shapes are a DRAFT fallback (compact BFS blob around the capital,
area target 91/76/61 hexes by design fertility >=4/==3/else) because the map
pilot contains no region partition. Design adjacencies are NOT realised by
these blobs; validate reports the realised adjacency matrix.

Pure standard library except `preview` (PIL). Python 3.8+.
"""

import argparse
import csv
import json
import os
import re
import struct
import sys
import zlib
from collections import Counter, deque

# ---------------------------------------------------------------------------
# Constants

V15 = 0x0F
TEMPLATE_WIDTH = 1016
TEMPLATE_HEIGHT = 720
NEW_WIDTH = 1168
RIGHT_MARGIN = 11            # painted hexes must stay at col <= NEW_WIDTH-1-11 = 1157
MAX_PAINT_COL = NEW_WIDTH - 1 - RIGHT_MARGIN

# Hex neighbours, flat-top offset grid, indexed by column parity (CAIME
# Hex.Directions_FlatTop; first ctor arg is Q=column, second is R=row).
NBR_EVEN = ((0, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0))
NBR_ODD = ((0, 1), (1, 1), (1, 0), (0, -1), (-1, 0), (-1, 1))

LAND_COLOURS_COUNT = 290
SEA_COLOURS_COUNT = 289

# regions.csv column names (file is utf-8-sig)
COL_ORDER = u'\u5217\u5e8f\uff08\u65b0\u589e\u9678\u5340\u5167\uff1b\u5efa\u7f6e\u6642\u63a5\u5728\u539f\u7248 187 \u9678\u5340\u4e4b\u5f8c\uff09'
COL_KEY = 'region_key'
COL_NAME = u'\u4e2d\u6587\u540d'
COL_BATCH = u'\u6279\u6b21'
COL_PROV_CAP = u'\u662f\u5426\u7701\u6703'
COL_FERT = u'\u80a5\u6c83\u5ea6(0-5)'
COL_GROUND = u'\u4e3b ground type'
COL_CLIMATE = u'\u5730\u5716\u6c23\u5019'
COL_CX = 'cx(=col)'
COL_CY = u'cy(=row\uff0c\u7b2c0\u5217\u5728\u5357)'
COL_PASS = u'\u53ef\u901a\u884c\u6027'
COL_ADJ = u'\u9130\u63a5\u5340\u57df'

GROUND_TOKENS = ('dense_forest', 'hilly_light_forest', 'light_forest',
                 'grassland', 'mountain', 'hills', 'desert', 'plains',
                 'jungle', 'marsh', 'river', 'swamp', 'tundra')

PILOT_WINDOW = (945, 1015, 250, 420)   # cols 945-1015, rows 250-420 (inclusive)


def in_pilot_window(col, row):
    c0, c1, r0, r1 = PILOT_WINDOW
    return c0 <= col <= c1 and r0 <= row <= r1


def neighbours(col, row, width, height):
    table = NBR_EVEN if (col & 1) == 0 else NBR_ODD
    for dq, dr in table:
        q, r = col + dq, row + dr
        if 0 <= q < width and 0 <= r < height:
            yield q, r


# ---------------------------------------------------------------------------
# v15 map.hex container

class MapHex16(object):
    """Reader/writer for 16-byte-record v15 (minor 0x0F) CAIME map.hex files.

    Layout (MapHexFile.cs, commit 20a83512):
      i32 major, i32 minor, str game, str campaign,
      str[] landRegions, str[] seaRegions, str[] landGroundTypes,
      str[] seaGroundTypes, str[] climates, str[] attritions,
      i32[] landColours (290), i32[] seaColours (289),
      u32 width, u32 height, cells[width*height][16],
      u32 CRC32 of everything before it (little-endian, zlib polynomial).
    """

    def __init__(self):
        self.major = 0
        self.minor = V15
        self.game = ''
        self.campaign = ''
        self.land_regions = []
        self.sea_regions = []
        self.land_ground = []
        self.sea_ground = []
        self.climates = []
        self.attritions = []
        self.land_colours = []
        self.sea_colours = []
        self.width = 0
        self.height = 0
        self.cells = bytearray()

    # -- reading ------------------------------------------------------------

    @classmethod
    def load(cls, path):
        with open(path, 'rb') as f:
            d = f.read()
        if len(d) < 8:
            raise ValueError('%s: too small' % path)
        body, trailer = d[:-4], d[-4:]
        if (zlib.crc32(body) & 0xFFFFFFFF) != struct.unpack('<I', trailer)[0]:
            raise ValueError('%s: CRC32 mismatch (trailer %s)' %
                             (path, struct.unpack('<I', trailer)[0]))
        m = cls()
        p = [0]

        def i32():
            v = struct.unpack_from('<i', d, p[0])[0]; p[0] += 4; return v

        def u32():
            v = struct.unpack_from('<I', d, p[0])[0]; p[0] += 4; return v

        def s():
            n = i32()
            v = d[p[0]:p[0] + n].decode('ascii'); p[0] += n; return v

        def sarr():
            return [s() for _ in range(i32())]

        def iarr():
            return [i32() for _ in range(i32())]

        m.major = i32()
        m.minor = i32()
        if m.minor != V15:
            raise ValueError('%s: minor version 0x%X, expected 0x0F (v15)' % (path, m.minor))
        m.game = s()
        m.campaign = s()
        m.land_regions = sarr()
        m.sea_regions = sarr()
        m.land_ground = sarr()
        m.sea_ground = sarr()
        m.climates = sarr()
        m.attritions = sarr()
        m.land_colours = iarr()
        m.sea_colours = iarr()
        m.width = u32()
        m.height = u32()
        hex_start = p[0]
        n = m.width * m.height
        if len(d) != hex_start + 16 * n + 4:
            raise ValueError('%s: cell block size mismatch' % path)
        m.cells = bytearray(d[hex_start:hex_start + 16 * n])
        return m

    # -- writing ------------------------------------------------------------

    def body_bytes(self):
        out = bytearray()
        out += struct.pack('<ii', self.major, self.minor)

        def ws(x):
            b = x.encode('ascii')
            out.extend(struct.pack('<i', len(b)))
            out.extend(b)

        def warr(arr):
            out.extend(struct.pack('<i', len(arr)))
            for x in arr:
                ws(x)

        def wintarr(arr):
            out.extend(struct.pack('<i', len(arr)))
            for x in arr:
                out.extend(struct.pack('<i', x))

        ws(self.game)
        ws(self.campaign)
        warr(self.land_regions)
        warr(self.sea_regions)
        warr(self.land_ground)
        warr(self.sea_ground)
        warr(self.climates)
        warr(self.attritions)
        wintarr(self.land_colours)
        wintarr(self.sea_colours)
        out += struct.pack('<II', self.width, self.height)
        out += self.cells
        return bytes(out)

    def save(self, path):
        body = self.body_bytes()
        crc = zlib.crc32(body) & 0xFFFFFFFF
        with open(path, 'wb') as f:
            f.write(body)
            f.write(struct.pack('<I', crc))
        return crc

    # -- cell field access (16-byte records) ---------------------------------

    def idx(self, col, row):
        return row * self.width + col

    def col_row(self, index):
        return index % self.width, index // self.width

    def get_region(self, i):
        v = ((self.cells[i * 16 + 1] << 5) | (self.cells[i * 16] >> 3)) - 1
        return v

    def set_region(self, i, region):
        v = region + 1
        b0 = self.cells[i * 16] & 0b111
        self.cells[i * 16] = b0 | ((v << 3) & 0xFF)
        self.cells[i * 16 + 1] = (v >> 5) & 0xFF

    def get_sealow(self, i):
        return self.cells[i * 16] & 3          # 0 land, 1 sea, 2 beach, 3 cliff

    def set_sealow(self, i, val):
        c = self.cells[i * 16]
        self.cells[i * 16] = (c & ~3) | (val & 3)

    def is_sea(self, i):
        return self.get_sealow(i) == 1

    def get_passable(self, i):
        return (self.cells[i * 16 + 2] & 0b1000) == 0

    def set_passable(self, i, ok):
        b2 = self.cells[i * 16 + 2]
        self.cells[i * 16 + 2] = (b2 & ~0x08) | (0 if ok else 0x08)

    def get_slot(self, i):
        return (self.cells[i * 16 + 2] >> 4) - 1

    def set_slot(self, i, slot):
        b2 = self.cells[i * 16 + 2] & 0x0F
        self.cells[i * 16 + 2] = b2 | ((slot + 1) << 4)

    def get_ground(self, i):
        return (((self.cells[i * 16 + 6] & 0b111) << 4) |
                (self.cells[i * 16 + 5] >> 4)) - 1

    def set_ground(self, i, ground):
        v = ground + 1
        b5 = self.cells[i * 16 + 5] & 0x0F
        self.cells[i * 16 + 5] = b5 | ((v & 0xF) << 4)
        b6 = self.cells[i * 16 + 6] & 0xF8
        self.cells[i * 16 + 6] = b6 | ((v >> 4) & 0b111)

    def get_attrition(self, i):
        return (self.cells[i * 16 + 6] >> 3) - 1

    def set_attrition(self, i, a):
        b6 = self.cells[i * 16 + 6] & 0b00000111
        self.cells[i * 16 + 6] = b6 | ((a + 1) << 3)

    def get_climate(self, i):
        return (self.cells[i * 16 + 7] >> 1) - 1

    def set_climate(self, i, c):
        b7 = self.cells[i * 16 + 7] & 0b1
        self.cells[i * 16 + 7] = b7 | ((c + 1) << 1)

    def region_name(self, region_index):
        n_land = len(self.land_regions)
        if 0 <= region_index < n_land:
            return self.land_regions[region_index]
        if n_land <= region_index < n_land + len(self.sea_regions):
            return self.sea_regions[region_index - n_land]
        return None

    def regions_flat(self):
        return list(self.land_regions) + list(self.sea_regions)


# ---------------------------------------------------------------------------
# Pilot layers

def load_pilot_layer(path, expected_layer_id):
    """Return bytes[width*height] for a .hex_layer file (4-byte layer id + data)."""
    with open(path, 'rb') as f:
        d = f.read()
    layer_id = struct.unpack_from('<i', d, 0)[0]
    if layer_id != expected_layer_id:
        raise ValueError('%s: layer id %d, expected %d' % (path, layer_id, expected_layer_id))
    data = d[4:]
    if len(data) != TEMPLATE_WIDTH * TEMPLATE_HEIGHT:
        raise ValueError('%s: %d data bytes, expected %d (=1016x720)' %
                         (path, len(data), TEMPLATE_WIDTH * TEMPLATE_HEIGHT))
    return data


def load_pilot_layers(pilot_dir):
    """Load the four pilot drafts. Returns dict layer_name -> bytes or None."""
    names = {
        'impassable': ('pilot_draft_ImpassableLayer_0.hex_layer', 0),
        'ground': ('pilot_draft_GroundTypesLayer_12.hex_layer', 12),
        'climate': ('pilot_draft_ClimatesLayer_11.hex_layer', 11),
        'attrition': ('pilot_draft_AttritionsLayer_10.hex_layer', 10),
    }
    out = {}
    for key, (fn, lid) in names.items():
        p = os.path.join(pilot_dir, fn)
        out[key] = load_pilot_layer(p, lid) if os.path.exists(p) else None
    return out


# ---------------------------------------------------------------------------
# regions.csv

def parse_design_ground(spec):
    """Return ('grassland'|'desert'|...|'oasis', token). 'oasis' = desert with
    grassland reserved for the capital hex (design wording: desert 與綠洲 grassland)."""
    s = spec or ''
    has_desert = 'desert' in s
    has_grass = 'grassland' in s
    if has_desert and has_grass:
        return 'oasis'
    for tok in GROUND_TOKENS:
        if tok in s:
            return tok
    return 'grassland'


def parse_design_climate(spec):
    m = re.search(r'(ROME_[A-Za-z_]+)', spec or '')
    return m.group(1) if m else None


def load_regions_csv(path):
    rows = []
    with open(path, encoding='utf-8-sig', newline='') as f:
        for rec in csv.DictReader(f):
            if not (rec.get(COL_ORDER) or '').strip().isdigit():
                continue  # skip 沿用既有 / — rows
            rows.append(rec)
    rows.sort(key=lambda r: int(r[COL_ORDER]))
    out = []
    for rec in rows:
        cx, cy = float(rec[COL_CX]), float(rec[COL_CY])
        fert = int(rec[COL_FERT]) if str(rec[COL_FERT]).strip().isdigit() else 0
        out.append({
            'order': int(rec[COL_ORDER]),
            'key': rec[COL_KEY].strip(),
            'name': rec[COL_NAME].strip(),
            'batch': rec[COL_BATCH].strip(),
            'province_key': rec['province_key'].strip(),
            'is_prov_capital': rec[COL_PROV_CAP].strip() == u'\u662f',
            'fert': fert,
            'col': int(cx + 0.5),
            'row': int(cy + 0.5),
            'ground_spec': rec[COL_GROUND].strip(),
            'ground_design': parse_design_ground(rec[COL_GROUND]),
            'climate_design': parse_design_climate(rec[COL_CLIMATE]),
            'passability_design': rec[COL_PASS].strip(),
            'design_adjacency': [a for a in (rec[COL_ADJ] or '').split(';') if a],
        })
    return out


def target_area(fert):
    if fert >= 4:
        return 91
    if fert == 3:
        return 76
    return 61


def hex_dist(c1, r1, c2, r2):
    """Hex-grid distance on the odd-q offset grid used by NBR_EVEN/NBR_ODD."""
    def cube(c, r):
        x = c
        z = r - (c - (c & 1)) // 2
        return x, -x - z, z
    x1, y1, z1 = cube(c1, r1)
    x2, y2, z2 = cube(c2, r2)
    return max(abs(x1 - x2), abs(y1 - y2), abs(z1 - z2))


def load_adjacency_check(path):
    """Ordered design adjacency pairs from 30_regions/adjacency_check.csv."""
    pairs = []
    with open(path, encoding='utf-8-sig', newline='') as f:
        for rec in csv.DictReader(f):
            a = (rec.get('region_a') or '').strip()
            b = (rec.get('region_b') or '').strip()
            if a and b and a != b:
                pairs.append((a, b))
    return pairs


def load_provinces_csv(path):
    """province_key -> {'name', 'regions': [keys]} from 30_regions/provinces.csv."""
    out = {}
    with open(path, encoding='utf-8-sig', newline='') as f:
        for rec in csv.DictReader(f):
            key = (rec.get('province_key') or '').strip()
            members = [x for x in (rec.get(u'\u5340\u57df') or '').split(';') if x]
            if key and members:
                out[key] = {'name': (rec.get(u'\u4e2d\u6587\u540d') or '').strip(),
                            'regions': members}
    return out


CHAIN_TOL = 8   # hex slack for "B lies on the line between A and C"


def derive_design_pairs(regions, provinces, vanilla_keys=()):
    """Derive the design adjacency set from province co-membership + capital
    geography, independently of the regions.csv adjacency column.

    Rule: (a) every same-province pair (A,C) is a design pair unless a third
    co-province capital B lies on the A-C line (dist(A,B)+dist(B,C) <=
    dist(A,C)+CHAIN_TOL) -- linear province chains only neighbour along the
    chain; (b) every regions.csv 鄰接區域 pair across provinces (vanilla
    partners like merv/kath count as their own "province"; capital geography
    already vetted by the design side).

    Returns (pair_set, breakdown) where breakdown documents the derivation.
    """
    caps = {r['key']: (r['col'], r['row']) for r in regions}
    vanilla_keys = set(vanilla_keys)
    prov_of = {}
    for pk, pv in provinces.items():
        for rk in pv['regions']:
            prov_of[rk] = pk
    intra, chained_out = set(), []
    for pk, pv in provinces.items():
        mem = pv['regions']
        for i in range(len(mem)):
            for j in range(i + 1, len(mem)):
                a, c = mem[i], mem[j]
                if a not in caps or c not in caps:
                    continue
                middle = None
                for b in mem:
                    if b in (a, c) or b not in caps:
                        continue
                    if (hex_dist(*caps[a], *caps[b]) + hex_dist(*caps[b], *caps[c])
                            <= hex_dist(*caps[a], *caps[c]) + CHAIN_TOL):
                        middle = b
                        break
                if middle is None:
                    intra.add(frozenset((a, c)))
                else:
                    chained_out.append((a, c, middle))
    cross = set()
    for reg in regions:
        for other in reg['design_adjacency']:
            if (other in caps or other in vanilla_keys) and \
                    prov_of.get(other) != prov_of.get(reg['key']):
                cross.add(frozenset((reg['key'], other)))
    csv_pairs = set()
    for reg in regions:
        for other in reg['design_adjacency']:
            if other in caps or other in vanilla_keys:
                csv_pairs.add(frozenset((reg['key'], other)))
    return intra | cross, {
        'intra_kept': intra, 'intra_chained_out': chained_out, 'cross': cross,
        'csv_pairs': csv_pairs,
    }


# ---------------------------------------------------------------------------
# shared per-hex paint policy (v1 paint-regions semantics; reused by connect)


def hex_policy(m, col, row, i, reg, pilot, ground_idx, climate_idx, cap_i):
    """Decide (passable, ground_name, src_pass, src_ground, climate_idx,
    src_climate, attrition) for painting hex i of new region `reg`.

    Mirrors the v1 paint-regions policy exactly: pilot layers apply only inside
    the pilot window (cols 945-1015 x rows 250-420); outside it the design
    values apply (all-passable, design ground/climate, vanilla attrition kept).
    attrition is 'keep' (leave the cell byte alone) or the raw pilot value-1.
    """
    win = in_pilot_window(col, row) and col < TEMPLATE_WIDTH
    pil = win and pilot
    ok = True
    src_p = 'design(all-passable)'
    if pil and pilot.get('impassable'):
        ok = pilot['impassable'][row * TEMPLATE_WIDTH + col] == 1
        src_p = 'pilot(Impassable layer, VERIFIED polarity)'
    if i == cap_i:
        ok = True
    gname, src_g = None, 'design'
    if pil and pilot.get('ground'):
        gi = pilot['ground'][row * TEMPLATE_WIDTH + col] - 1
        if 0 <= gi < len(m.land_ground):
            gname = m.land_ground[gi]
            src_g = 'pilot(UNVERIFIED)'
    if gname is None:
        d = reg['ground_design']
        if d == 'oasis':
            gname = 'grassland' if i == cap_i else 'desert'
        elif d in ground_idx:
            gname = d
        else:
            gname = 'grassland'
    clim, src_c = None, 'design'
    if pil and pilot.get('climate'):
        ci = pilot['climate'][row * TEMPLATE_WIDTH + col] - 1
        if 0 <= ci < len(m.climates):
            clim = ci
            src_c = 'pilot(UNVERIFIED)'
    if clim is None:
        cname = reg['climate_design'] or 'ROME_East_Desert'
        clim = climate_idx[cname]
    attr = 'keep'
    if pil and pilot.get('attrition'):
        attr = pilot['attrition'][row * TEMPLATE_WIDTH + col] - 1
    return ok, gname, src_p, src_g, clim, src_c, attr


def apply_policy_hex(m, i, ridx, reg, pilot, ground_idx, climate_idx, cap_i,
                     st=None):
    """Paint hex i as region ridx with the v1 policy; update stats if given."""
    col, row = m.col_row(i)
    ok, gname, src_p, src_g, clim, src_c, attr = hex_policy(
        m, col, row, i, reg, pilot, ground_idx, climate_idx, cap_i)
    m.set_region(i, ridx)
    m.set_sealow(i, 0)
    m.set_passable(i, ok)
    m.set_ground(i, ground_idx[gname])
    if attr != 'keep':
        if attr < 0:
            m.set_attrition(i, -1)
        elif attr < len(m.attritions):
            m.set_attrition(i, attr)
    m.set_climate(i, clim)
    if st is not None:
        st['passable' if ok else 'impassable'] += 1
        st['ground_mix'][gname] += 1
        st['climate_mix'][m.climates[clim]] += 1
        st['src_passable'][src_p] += 1
        st['src_ground'][src_g] += 1
        st['src_climate'][src_c] += 1
        if attr == 'keep':
            st['src_attrition']['vanilla-kept'] += 1
        elif attr < 0:
            st['src_attrition']['pilot:none'] += 1
        elif attr < len(m.attritions):
            st['src_attrition']['pilot:' + m.attritions[attr]] += 1
    return ok, gname, clim


# ---------------------------------------------------------------------------
# resize

def cmd_resize(args):
    tpl = MapHex16.load(args.template)
    if tpl.width != TEMPLATE_WIDTH or tpl.height != TEMPLATE_HEIGHT:
        raise SystemExit('template is %dx%d, expected %dx%d' %
                         (tpl.width, tpl.height, TEMPLATE_WIDTH, TEMPLATE_HEIGHT))
    old_w, old_h = tpl.width, tpl.height
    new_w = args.width
    if new_w <= old_w:
        raise SystemExit('new width %d must be > %d' % (new_w, old_w))

    src = tpl.cells
    rec = 16 * old_w
    out = bytearray(16 * new_w * old_h)
    row_out = 16 * new_w
    for r in range(old_h):
        base_in = r * rec
        base_out = r * row_out
        out[base_out:base_out + rec] = src[base_in:base_in + rec]
        # every new column copies the last original column (T5 / CAIME clamp)
        last = src[base_in + rec - 16: base_in + rec]
        for c in range(old_w, new_w):
            o = base_out + 16 * c
            out[o:o + 16] = last
    tpl.cells = out
    tpl.width = new_w
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    crc = tpl.save(args.out)
    print('resize: %s (%dx%d, %d bytes) -> %s (%dx%d, %d bytes)' %
          (args.template, old_w, old_h, 16 * old_w * old_h,
           args.out, new_w, old_h, len(tpl.cells)))
    print('  added columns %d..%d = copies of column %d; +%d hexes' %
          (old_w, new_w - 1, old_w - 1, (new_w - old_w) * old_h))
    print('  crc32 = 0x%08X' % crc)


# ---------------------------------------------------------------------------
# paint-regions

def cmd_paint(args):
    m = MapHex16.load(args.map)
    regions = load_regions_csv(args.csv)
    if len(regions) != 23:
        raise SystemExit('regions.csv: expected 23 new regions, found %d' % len(regions))
    base_land = len(m.land_regions)
    if base_land != 187:
        raise SystemExit('expected 187 vanilla land regions, found %d' % base_land)
    shift = len(regions)

    ti_idx = m.land_regions.index('att_reg_terra_incognita')
    flat = m.regions_flat()
    lake_idx = flat.index('att_sea_lake')
    mi_idx = flat.index('att_sea_mare_indicum')

    # 1. remap vanilla sea region indices (+shift) — land-first ordering requires it.
    #    After this, lake/mare-indicum hexes read at their SHIFTED indices.
    n = m.width * m.height
    remapped = 0
    for i in range(n):
        r = m.get_region(i)
        if r >= base_land:
            m.set_region(i, r + shift)
            remapped += 1
    paintable_ids = {ti_idx, lake_idx + shift, mi_idx + shift}

    # 2. append the new land region keys, regions.csv order
    m.land_regions.extend(reg['key'] for reg in regions)
    new_index = {reg['key']: base_land + k for k, reg in enumerate(regions)}

    # 3. pilot layers
    pilot = load_pilot_layers(args.pilot) if args.pilot else {}
    if not pilot.get('impassable'):
        print('WARNING: pilot Impassable layer missing; all painted hexes passable',
              file=sys.stderr)

    n_land_ground = len(m.land_ground)
    ground_idx = {g: k for k, g in enumerate(m.land_ground)}
    climate_idx = {c: k for k, c in enumerate(m.climates)}
    attrition_idx = {a: k for k, a in enumerate(m.attritions)}

    painted_total = {}   # index -> list of hex indices
    stats = []

    for k, reg in enumerate(regions):
        ridx = base_land + k
        cap_col, cap_row = reg['col'], reg['row']
        cap_i = m.idx(cap_col, cap_row)
        want = target_area(reg['fert'])

        # BFS over paintable hexes only (TI land, lake, mare indicum), col margin
        blob = []
        seen = {cap_i}
        dq = deque([(cap_col, cap_row)])
        while dq and len(blob) < want:
            col, row = dq.popleft()
            i = m.idx(col, row)
            if m.get_region(i) not in paintable_ids:
                continue   # capital included below even if not paintable? see guard
            blob.append(i)
            for q, r in neighbours(col, row, m.width, m.height):
                if q > MAX_PAINT_COL:
                    continue
                j = m.idx(q, r)
                if j in seen:
                    continue
                if m.get_region(j) in paintable_ids:
                    seen.add(j)
                    dq.append((q, r))

        if m.get_region(cap_i) not in paintable_ids:
            raise SystemExit('capital %s (%d,%d) is on region %s, not paintable' %
                             (reg['key'], cap_col, cap_row,
                              m.region_name(m.get_region(cap_i))))
        if cap_i not in blob:
            blob.insert(0, cap_i)

        painted_total[ridx] = blob
        st = {
            'index': ridx, 'key': reg['key'], 'name': reg['name'],
            'batch': reg['batch'], 'province': reg['province_key'],
            'is_prov_capital': reg['is_prov_capital'],
            'capital_col': cap_col, 'capital_row': cap_row,
            'target_area': want, 'hexes': len(blob),
            'fert': reg['fert'],
            'lake_hexes': 0, 'mi_hexes': 0, 'ti_hexes': 0,
            'passable': 0, 'impassable': 0,
            'ground_mix': Counter(), 'climate_mix': Counter(),
            'src_ground': Counter(), 'src_climate': Counter(),
            'src_attrition': Counter(), 'src_passable': Counter(),
        }

        prev_regions = {}
        for i in blob:
            prev_regions[i] = m.get_region(i)

        for i in blob:
            apply_policy_hex(m, i, ridx, reg, pilot, ground_idx, climate_idx,
                             cap_i, st)
            # provenance of the hex before painting (post-remap indices)
            pr = prev_regions[i]
            if pr == lake_idx + shift:
                st['lake_hexes'] += 1
            elif pr == mi_idx + shift:
                st['mi_hexes'] += 1
            else:
                st['ti_hexes'] += 1

        # capital town slot: MAIN slot 0
        m.set_slot(cap_i, 0)

        st['in_window'] = sum(1 for i in blob if in_pilot_window(*m.col_row(i))
                              and m.col_row(i)[0] < TEMPLATE_WIDTH)
        st['out_window'] = len(blob) - st['in_window']
        stats.append(st)

    # 4. cliff pass over painted hexes (CAIME UpdateCliffs: land adjacent to sea)
    cliffs = 0
    for ridx, blob in painted_total.items():
        for i in blob:
            col, row = m.col_row(i)
            if any(m.is_sea(m.idx(q, r)) for q, r in neighbours(col, row, m.width, m.height)):
                m.set_sealow(i, 3)
                cliffs += 1

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    crc = m.save(args.out)
    print('paint-regions: %s -> %s' % (args.map, args.out))
    print('  land regions %d -> %d, sea regions %d (indices +%d), sea hexes remapped %d' %
          (base_land, len(m.land_regions), len(m.sea_regions), shift, remapped))
    print('  painted %d hexes in 23 regions; %d cliff hexes; crc32 = 0x%08X' %
          (sum(len(b) for b in painted_total.values()), cliffs, crc))

    # region_stats.csv
    if args.stats:
        flat_names = m.regions_flat()
        # realised adjacency for stats
        adj_new, adj_van = realised_adjacency(m, painted_total, base_land)
        os.makedirs(os.path.dirname(os.path.abspath(args.stats)), exist_ok=True)
        cols = ['index', 'key', 'name', 'batch', 'province', 'is_prov_capital',
                'capital_col', 'capital_row', 'fert', 'target_area', 'hexes',
                'in_pilot_window', 'out_pilot_window', 'passable', 'impassable',
                'lake_hexes_repainted', 'mi_hexes_repainted', 'ti_hexes',
                'ground_mix', 'climate_mix', 'src_passable', 'src_ground',
                'src_climate', 'src_attrition', 'realised_adj_new',
                'realised_adj_vanilla']
        with open(args.stats, 'w', encoding='utf-8-sig', newline='') as f:
            w = csv.writer(f)
            w.writerow(cols)
            for st in stats:
                w.writerow([
                    st['index'], st['key'], st['name'], st['batch'], st['province'],
                    st['is_prov_capital'], st['capital_col'], st['capital_row'],
                    st['fert'], st['target_area'], st['hexes'],
                    st['in_window'], st['out_window'], st['passable'], st['impassable'],
                    st['lake_hexes'], st['mi_hexes'], st['ti_hexes'],
                    ';'.join('%s:%d' % kv for kv in sorted(st['ground_mix'].items())),
                    ';'.join('%s:%d' % kv for kv in sorted(st['climate_mix'].items())),
                    ';'.join('%s:%d' % kv for kv in sorted(st['src_passable'].items())),
                    ';'.join('%s:%d' % kv for kv in sorted(st['src_ground'].items())),
                    ';'.join('%s:%d' % kv for kv in sorted(st['src_climate'].items())),
                    ';'.join('%s:%d' % kv for kv in sorted(st['src_attrition'].items())),
                    ';'.join(sorted(flat_names[j] for j in adj_new.get(st['index'], ()))),
                    ';'.join(sorted(flat_names[j] for j in adj_van.get(st['index'], ()))),
                ])
        print('  stats -> %s' % args.stats)


def realised_adjacency(m, painted_total, base_land):
    """Edge-adjacency sets of the new regions: (new->new, new->vanilla-land)."""
    adj_new, adj_van = {}, {}
    for ridx, blob in painted_total.items():
        s_new, s_van = set(), set()
        for i in blob:
            col, row = m.col_row(i)
            for q, r in neighbours(col, row, m.width, m.height):
                j = m.idx(q, r)
                rj = m.get_region(j)
                if rj == ridx:
                    continue
                if rj < base_land:
                    if not m.is_sea(j):
                        s_van.add(rj)
                elif rj >= base_land + len(painted_total):
                    continue  # sea
                elif rj >= base_land:
                    s_new.add(rj)
        adj_new[ridx] = s_new
        adj_van[ridx] = s_van
    return adj_new, adj_van


# ---------------------------------------------------------------------------
# connect (v2): corridors, gates, regrows

VANILLA_UNLOCK_LIMIT = 16      # sanity cap on vanilla passability unlocks
GATE_PENALTY = 14              # dijkstra cost per unlock-depth hex at a gate
CORRIDOR_MOUNTAIN_COST = 6     # extra cost for pilot-impassable transit hexes


def collect_new_region_hexes(m, base_land, count):
    out = {base_land + k: [] for k in range(count)}
    for i in range(m.width * m.height):
        r = m.get_region(i)
        if r in out:
            out[r].append(i)
    return out


def vanilla_land_adjacent(m, i, base_land, ti_idx):
    col, row = m.col_row(i)
    for q, r in neighbours(col, row, m.width, m.height):
        j = m.idx(q, r)
        rg = m.get_region(j)
        if 0 <= rg < base_land and rg != ti_idx and not m.is_sea(j):
            return True
    return False


def new_region_adjacent(m, i, allowed_new):
    col, row = m.col_row(i)
    for q, r in neighbours(col, row, m.width, m.height):
        j = m.idx(q, r)
        if m.get_region(j) in allowed_new:
            return True
    return False


def passable_edge_map(m, a_hexes):
    """For hex set A: {other region index: count of edges between two passable
    land hexes (a in A, b in other)}."""
    out = {}
    for i in a_hexes:
        if not m.get_passable(i) or m.is_sea(i):
            continue
        col, row = m.col_row(i)
        for q, r in neighbours(col, row, m.width, m.height):
            j = m.idx(q, r)
            if j == i or m.get_region(j) == m.get_region(i):
                continue
            if m.get_passable(j) and not m.is_sea(j):
                out[m.get_region(j)] = out.get(m.get_region(j), 0) + 1
    return out


def _reachable(m, graph, start, targets, blocked):
    if start == blocked:
        return False
    seen = {start}
    dq = deque([start])
    while dq:
        i = dq.popleft()
        if i in targets:
            return True
        col, row = m.col_row(i)
        for q, r in neighbours(col, row, m.width, m.height):
            j = m.idx(q, r)
            if j == blocked or j not in graph or j in seen:
                continue
            seen.add(j)
            dq.append(j)
    return False


def pair_width_ok(m, cap_i, a_hexes, b_hexes):
    """Corridor width >= 2 in the robust sense: within the passable graph of
    A's and B's hexes, no single hex removal disconnects A's capital from all
    passable B hexes (no one-hex pinch anywhere on the connection)."""
    return find_cut(m, cap_i, a_hexes, b_hexes) is None


def find_cut(m, cap_i, a_hexes, b_hexes):
    """Return None if the connection is 2-vertex-connected, 'nobase' if not
    even connected, or the first hex whose removal disconnects cap from B."""
    graph = set(i for i in set(a_hexes) | set(b_hexes)
                if not m.is_sea(i) and m.get_passable(i))
    if cap_i not in graph:
        return 'nobase'
    targets = set(i for i in b_hexes if i in graph)
    if not targets or not _reachable(m, graph, cap_i, targets, None):
        return 'nobase'
    for v in sorted(graph):
        if v != cap_i and not _reachable(m, graph, cap_i, targets, v):
            return v
    return None


def gate_zone(m, a_hexes, b_all, rings=4):
    """B hexes within `rings` rings of any A hex (bounds the width graph for
    vanilla partners whose full region is huge)."""
    zone = set()
    frontier = set(a_hexes)
    for _ in range(rings):
        nxt = set()
        for i in frontier:
            col, row = m.col_row(i)
            for q, r in neighbours(col, row, m.width, m.height):
                j = m.idx(q, r)
                if j in b_all and j not in zone:
                    nxt.add(j)
        zone |= nxt
        frontier = nxt
        if not nxt:
            break
    return zone


def vanilla_depth(m, vidx):
    """Multi-source BFS depth through the vanilla region's impassable hexes:
    depth[i] = number of impassable hexes to unlock to connect i to the
    region's passable network (0 for passable hexes)."""
    depth = {}
    dq = deque()
    for i in range(m.width * m.height):
        if m.get_region(i) == vidx:
            if m.get_passable(i):
                depth[i] = 0
                dq.append(i)
    while dq:
        i = dq.popleft()
        col, row = m.col_row(i)
        for q, r in neighbours(col, row, m.width, m.height):
            j = m.idx(q, r)
            if m.get_region(j) == vidx and j not in depth:
                depth[j] = depth[i] + 1
                dq.append(j)
    return depth


def unlock_chain(m, vidx, start, depth):
    """Set passable=True along a shortest chain of `vidx` hexes from `start`
    to the region's passable network. Returns the unlocked hex list."""
    unlocked = []
    cur = start
    guard = 0
    while depth.get(cur, 1 << 30) > 0 and guard < 64:
        guard += 1
        if not m.get_passable(cur):
            m.set_passable(cur, True)
            unlocked.append(cur)
        col, row = m.col_row(cur)
        nxt = None
        for q, r in neighbours(col, row, m.width, m.height):
            j = m.idx(q, r)
            if m.get_region(j) == vidx and depth.get(j, 1 << 30) < depth.get(cur, 1 << 30):
                nxt = j
                break
        if nxt is None:
            break
        cur = nxt
    return unlocked


def corridor_cost(m, i, paintable, pilot, mi_idx):
    col, row = m.col_row(i)
    rg = m.get_region(i)
    cost = 1.0
    if rg in paintable:
        if in_pilot_window(col, row) and col < TEMPLATE_WIDTH and pilot.get('impassable'):
            if pilot['impassable'][row * TEMPLATE_WIDTH + col] == 0:
                cost += CORRIDOR_MOUNTAIN_COST
        if rg == mi_idx:
            cost += 3.0
    return cost


def corridor_path(m, ra_hexes, paintable, ra, rb, transit_regions,
                  contact_regions, pilot, depth_b=None):
    """Dijkstra from the paintable frontier of region ra to the first hex
    adjacent to region rb (a new region, or vanilla with a depth map).

    Returns the list of NEW paintable hexes from the ra side to the rb side
    (region hexes of ra/rb excluded), or None.
    """
    import heapq
    ti_any = m.land_regions.index('att_reg_terra_incognita')
    mi_idx = m.regions_flat().index('att_sea_mare_indicum')

    def allowed(i):
        col, row = m.col_row(i)
        if col > MAX_PAINT_COL:
            return False
        if m.get_region(i) not in transit_regions:
            return False
        # contact rule: no land neighbour outside the allowed set
        for q, r in neighbours(col, row, m.width, m.height):
            j = m.idx(q, r)
            rj = m.get_region(j)
            if rj == ti_any or m.is_sea(j) or rj in contact_regions:
                continue
            return False
        return True

    # starts: paintable hexes adjacent to a passable hex of ra
    start_set = set()
    for i in ra_hexes:
        if not m.get_passable(i) or m.is_sea(i):
            continue
        col, row = m.col_row(i)
        for q, r in neighbours(col, row, m.width, m.height):
            j = m.idx(q, r)
            if m.get_region(j) in paintable and allowed(j):
                start_set.add(j)
    if not start_set:
        return None
    dist = {}
    prev = {}
    heap = []
    seq = 0
    for s in sorted(start_set):
        dist[s] = corridor_cost(m, s, paintable, pilot, mi_idx)
        seq += 1
        heapq.heappush(heap, (dist[s], seq, s))
    best = None       # (total, terminal_hex)
    settled = set()
    while heap:
        d, _, u = heapq.heappop(heap)
        if u in settled:
            continue
        settled.add(u)
        if best is not None and d >= best[0]:
            break
        col, row = m.col_row(u)
        # target check: neighbour belonging to rb
        for q, r in neighbours(col, row, m.width, m.height):
            j = m.idx(q, r)
            if m.get_region(j) != rb:
                continue
            if depth_b is None:
                total = d + 1.0
                if m.get_passable(j) and not m.is_sea(j):
                    cand = (total, u)
                    if best is None or cand < best:
                        best = cand
            else:
                dep = depth_b.get(j)
                if dep is not None:
                    total = d + 1.0 + GATE_PENALTY * dep
                    cand = (total, u)
                    if best is None or cand < best:
                        best = cand
        # relax
        for q, r in neighbours(col, row, m.width, m.height):
            j = m.idx(q, r)
            if j in settled or not allowed(j):
                continue
            rj = m.get_region(j)
            if rj not in paintable:
                continue      # rb hexes are terminals, not transit
            nd = d + corridor_cost(m, j, paintable, pilot, mi_idx)
            if nd < dist.get(j, 1 << 30):
                dist[j] = nd
                prev[j] = u
                seq += 1
                heapq.heappush(heap, (nd, seq, j))
    if best is None:
        return None
    total, term = best
    path = [term]
    while path[-1] in prev:
        path.append(prev[path[-1]])
    path.reverse()
    return path


def _parallel_lanes(m, path, k):
    """Neighbours of path[k] (excluding path neighbours) that are also
    adjacent to a path neighbour -- hexes that form a true 2-wide lane."""
    i = path[k]
    pn = set()
    for kk in (k - 1, k + 1):
        if 0 <= kk < len(path):
            pn.add(path[kk])
    col, row = m.col_row(i)
    out = []
    for q, r in neighbours(col, row, m.width, m.height):
        j = m.idx(q, r)
        if j in pn:
            continue
        jc, jr = m.col_row(j)
        if any(m.idx(qq, rr) in pn
               for qq, rr in neighbours(jc, jr, m.width, m.height)):
            out.append(j)
    return out


def widen_strip(m, path, is_allowed):
    """Return [(hex, anchor_path_index)] -- the path plus one lateral lane hex
    per path hex, anchored to the path hex it runs beside (so ownership
    follows the anchor, keeping strips contiguous per owner)."""
    items = [(i, k) for k, i in enumerate(path)]
    in_strip = set(path)
    for k, i in enumerate(path):
        if any(j in in_strip for j in _parallel_lanes(m, path, k)):
            continue
        added = False
        for j in _parallel_lanes(m, path, k):
            if j not in in_strip and is_allowed(j):
                items.append((j, k))
                in_strip.add(j)
                added = True
                break
        if not added:
            col, row = m.col_row(i)
            for q, r in neighbours(col, row, m.width, m.height):
                j = m.idx(q, r)
                if j not in in_strip and is_allowed(j):
                    items.append((j, k))
                    in_strip.add(j)
                    break
    return items


def apply_corridor_hex(m, i, ridx, reg, pilot, ground_idx, climate_idx):
    """Paint a corridor hex: always passable; pilot layers inside the window
    (pilot-impassable hexes overridden to passable `hills`, the pilot's own
    convention for passable rugged ground); design values outside."""
    col, row = m.col_row(i)
    win = in_pilot_window(col, row) and col < TEMPLATE_WIDTH
    m.set_region(i, ridx)
    m.set_sealow(i, 0)
    m.set_passable(i, True)
    gname = None
    if win and pilot.get('ground'):
        gi = pilot['ground'][row * TEMPLATE_WIDTH + col] - 1
        if 0 <= gi < len(m.land_ground):
            gname = m.land_ground[gi]
            if pilot.get('impassable') and \
                    pilot['impassable'][row * TEMPLATE_WIDTH + col] == 0:
                gname = 'hills'      # widened pass through the mountains
    if gname is None:
        d = reg['ground_design']
        gname = 'desert' if d == 'oasis' else (d if d in ground_idx else 'grassland')
    m.set_ground(i, ground_idx[gname])
    clim = None
    if win and pilot.get('climate'):
        ci = pilot['climate'][row * TEMPLATE_WIDTH + col] - 1
        if 0 <= ci < len(m.climates):
            clim = ci
    if clim is None:
        cname = reg['climate_design'] or 'ROME_East_Desert'
        clim = climate_idx[cname]
    m.set_climate(i, clim)
    if win and pilot.get('attrition'):
        ai = pilot['attrition'][row * TEMPLATE_WIDTH + col] - 1
        if ai < 0:
            m.set_attrition(i, -1)
        elif ai < len(m.attritions):
            m.set_attrition(i, ai)


def spine_carve(m, hexes, cap_i, attach_i, pilot, ground_idx):
    """Guarantee a passable path inside the region from the capital to the
    corridor attach hex, converting pilot-mountain hexes to passable hills."""
    H = set(hexes)
    if attach_i not in H:
        return 0
    if not m.get_passable(attach_i):
        col, row = m.col_row(attach_i)
        m.set_passable(attach_i, True)
        if (in_pilot_window(col, row) and col < TEMPLATE_WIDTH
                and pilot.get('ground')):
            gi = pilot['ground'][row * TEMPLATE_WIDTH + col] - 1
            if 0 <= gi < len(m.land_ground) and m.land_ground[gi] == 'mountain':
                m.set_ground(attach_i, ground_idx['hills'])
    seen = {cap_i}
    dq = deque([cap_i])
    while dq:
        i = dq.popleft()
        col, row = m.col_row(i)
        for q, r in neighbours(col, row, m.width, m.height):
            j = m.idx(q, r)
            if j in H and j not in seen and m.get_passable(j):
                seen.add(j)
                dq.append(j)
    if attach_i in seen:
        return 0
    # BFS any-passability path cap -> attach, then convert it
    prev = {cap_i: None}
    dq = deque([cap_i])
    while dq:
        i = dq.popleft()
        if i == attach_i:
            break
        col, row = m.col_row(i)
        for q, r in neighbours(col, row, m.width, m.height):
            j = m.idx(q, r)
            if j in H and j not in prev:
                prev[j] = i
                dq.append(j)
    if attach_i not in prev:
        return 0
    changed = 0
    cur = attach_i
    while cur is not None:
        if not m.get_passable(cur):
            m.set_passable(cur, True)
            col, row = m.col_row(cur)
            if (in_pilot_window(col, row) and col < TEMPLATE_WIDTH
                    and pilot.get('ground')):
                gi = pilot['ground'][row * TEMPLATE_WIDTH + col] - 1
                if 0 <= gi < len(m.land_ground) and m.land_ground[gi] == 'mountain':
                    m.set_ground(cur, ground_idx['hills'])
            changed += 1
        cur = prev[cur]
    return changed


def cmd_connect(args):
    m = MapHex16.load(args.map)
    ref = MapHex16.load(args.resize)
    regions = load_regions_csv(args.csv)
    if len(regions) != 23:
        raise SystemExit('regions.csv: expected 23 new regions, found %d' % len(regions))
    pilot = load_pilot_layers(args.pilot) if args.pilot else {}
    base_land = 187
    shift = 23
    if len(m.land_regions) != base_land + shift:
        raise SystemExit('expected 210 land regions, found %d' % len(m.land_regions))

    flat = m.regions_flat()
    ti_idx = m.land_regions.index('att_reg_terra_incognita')
    lake_idx = flat.index('att_sea_lake')
    mi_idx = flat.index('att_sea_mare_indicum')
    paintable = {ti_idx, lake_idx, mi_idx}

    ridx_by_key = {r['key']: base_land + k for k, r in enumerate(regions)}
    reg_by_key = {r['key']: r for r in regions}
    ground_idx = {g: k for k, g in enumerate(m.land_ground)}
    climate_idx = {c: k for k, c in enumerate(m.climates)}

    # ordered design pairs (adjacency_check.csv; fallback: regions.csv order)
    if args.pairs and os.path.exists(args.pairs):
        raw_pairs = load_adjacency_check(args.pairs)
    else:
        raw_pairs = []
        seen = set()
        for r in regions:
            for other in r['design_adjacency']:
                p = frozenset((r['key'], other))
                if other in reg_by_key or other in m.land_regions:
                    if p not in seen:
                        seen.add(p)
                        raw_pairs.append((r['key'], other))
    design_keys = set()
    for a, b in raw_pairs:
        design_keys.add(a)
        design_keys.add(b)

    def rid_of(key):
        if key in ridx_by_key:
            return ridx_by_key[key], True
        return m.land_regions.index(key), False

    design_partners = {}
    for r in regions:
        design_partners[r['key']] = set(
            x for x in r['design_adjacency'] if x in design_keys)

    hexes = collect_new_region_hexes(m, base_land, shift)
    decisions = []
    unlocks = []          # (region_key, col, row)

    def restore(i):
        m.cells[i * 16:i * 16 + 16] = ref.cells[i * 16:i * 16 + 16]

    def vanilla_land_neighbours(i):
        col, row = m.col_row(i)
        out = set()
        for q, r in neighbours(col, row, m.width, m.height):
            j = m.idx(q, r)
            rg = m.get_region(j)
            if 0 <= rg < base_land and rg != ti_idx and not m.is_sea(j):
                out.add(rg)
        return out

    # ------------------------------------------------------------------
    # D1: sever bukhara<->dahistan -- regrow bukhara clear of all vanilla land
    buk_key = 'att_reg_sogdiana_bukhara'
    buk = reg_by_key[buk_key]
    buk_ridx = ridx_by_key[buk_key]
    old = list(hexes[buk_ridx])
    dah_idx = m.land_regions.index('att_reg_transcaspia_dahistan')
    for i in old:
        restore(i)
    cap_i = m.idx(buk['col'], buk['row'])
    blob = []
    seen = {(buk['col'], buk['row'])}
    dq = deque([(buk['col'], buk['row'])])
    while dq and len(blob) < target_area(buk['fert']):
        c, r = dq.popleft()
        i = m.idx(c, r)
        if (m.get_region(i) in paintable and c <= MAX_PAINT_COL
                and not vanilla_land_adjacent(m, i, base_land, ti_idx)):
            blob.append(i)
        for q, r2 in neighbours(c, r, m.width, m.height):
            if (q, r2) not in seen:
                seen.add((q, r2))
                dq.append((q, r2))
    st = {'passable': 0, 'impassable': 0, 'ground_mix': Counter(),
          'climate_mix': Counter(), 'src_passable': Counter(),
          'src_ground': Counter(), 'src_climate': Counter(),
          'src_attrition': Counter()}
    for i in blob:
        apply_policy_hex(m, i, buk_ridx, buk, pilot, ground_idx, climate_idx,
                         cap_i, st)
    m.set_slot(cap_i, 0)
    hexes[buk_ridx] = blob
    decisions.append(
        'D1 SEVER bukhara<->transcaspia_dahistan: v1 blob (%d hexes) touched '
        'dahistan along its NW edge (bukhara is not adjacent to dahistan in '
        'the design: the Karakum separates them and kath/merv mediate). '
        'Regrown %d hexes around the capital excluding any hex adjacent to '
        'vanilla land; dahistan contact now 0.' % (len(old), len(blob)))

    # ------------------------------------------------------------------
    # D3: reshape bamiyan -- weighted regrow along the pilot's passable valley
    bam_key = 'att_reg_bactria_bamiyan'
    bam = reg_by_key[bam_key]
    bam_ridx = ridx_by_key[bam_key]
    old_bam = list(hexes[bam_ridx])
    for i in old_bam:
        restore(i)
    cap_bam = m.idx(bam['col'], bam['row'])
    nonpartner_new = {base_land + k for k in range(shift)
                      if base_land + k != bam_ridx and
                      regions[k]['key'] not in design_partners[bam_key]}
    import heapq as _hq
    want = target_area(bam['fert'])
    accepted = set()
    heap = []
    seq = [0]

    def grow_cost(c, r):
        if (in_pilot_window(c, r) and c < TEMPLATE_WIDTH
                and pilot.get('impassable')):
            return 1.0 if pilot['impassable'][r * TEMPLATE_WIDTH + c] == 1 else 6.0
        return 1.0

    _hq.heappush(heap, (0.0, 0, bam['col'], bam['row']))
    seen = {(bam['col'], bam['row'])}
    while heap and len(accepted) < want:
        d, _, c, r = _hq.heappop(heap)
        i = m.idx(c, r)
        if (m.get_region(i) in paintable and c <= MAX_PAINT_COL
                and not vanilla_land_adjacent(m, i, base_land, ti_idx)
                and not new_region_adjacent(m, i, nonpartner_new)):
            accepted.add(i)
        for q, r2 in neighbours(c, r, m.width, m.height):
            if (q, r2) in seen:
                continue
            j = m.idx(q, r2)
            if m.get_region(j) in paintable and not new_region_adjacent(
                    m, j, nonpartner_new):
                seen.add((q, r2))
                seq[0] += 1
                _hq.heappush(heap, (d + grow_cost(q, r2), seq[0], q, r2))
    st_b = {'passable': 0, 'impassable': 0, 'ground_mix': Counter(),
            'climate_mix': Counter(), 'src_passable': Counter(),
            'src_ground': Counter(), 'src_climate': Counter(),
            'src_attrition': Counter()}
    for i in accepted:
        apply_policy_hex(m, i, bam_ridx, bam, pilot, ground_idx, climate_idx,
                         cap_bam, st_b)
    m.set_slot(cap_bam, 0)
    hexes[bam_ridx] = sorted(accepted)
    decisions.append(
        'D3 RESHAPE bamiyan: v1 blob was 79%% impassable (48/61 pilot-mountain '
        'hexes in a compact BFS). Regrown %d hexes with a weighted grow that '
        'follows the pilot passable valley (Hindu Kush passes: '
        'Balkh-Khulm-Aybak-Bamiyan and Bamiyan-Unai-Kabul); %d passable, '
        '%d impassable rim (design allows gaps).' %
        (len(accepted), st_b['passable'], st_b['impassable']))

    # ------------------------------------------------------------------
    # D4: absorb the residual khujand lake fragment (U3: 1956 Kayrakum
    # reservoir is an anachronism; the whole cluster becomes land)
    kh_key = 'att_reg_ferghana_khujand'
    kh_ridx = ridx_by_key[kh_key]
    kh_reg = reg_by_key[kh_key]
    frag = set()
    dq = deque()
    for i in hexes[kh_ridx]:
        col, row = m.col_row(i)
        for q, r in neighbours(col, row, m.width, m.height):
            j = m.idx(q, r)
            if m.get_region(j) == lake_idx and j not in frag:
                frag.add(j)
                dq.append(j)
    while dq:
        j = dq.popleft()
        col, row = m.col_row(j)
        for q, r in neighbours(col, row, m.width, m.height):
            k2 = m.idx(q, r)
            if m.get_region(k2) == lake_idx and k2 not in frag:
                frag.add(k2)
                dq.append(k2)
    kh_cap = m.idx(kh_reg['col'], kh_reg['row'])
    st_k = {'passable': 0, 'impassable': 0, 'ground_mix': Counter(),
            'climate_mix': Counter(), 'src_passable': Counter(),
            'src_ground': Counter(), 'src_climate': Counter(),
            'src_attrition': Counter()}
    for i in sorted(frag):
        apply_policy_hex(m, i, kh_ridx, kh_reg, pilot, ground_idx, climate_idx,
                         kh_cap, st_k)
    hexes[kh_ridx] = sorted(set(hexes[kh_ridx]) | frag)
    decisions.append(
        'D4 ABSORB khujand lake fragment: all %d residual att_sea_lake hexes '
        'adjacent to the khujand blob are repainted as khujand land (v1 had '
        'repainted 35 of the 72-hex cluster, leaving a 37-hex enclosed sea '
        'pocket). U3 rationale: the lake is the 1956 Kayrakum reservoir, an '
        'original-map anachronism; the pilot already excluded it. Khujand is '
        'now %d hexes.' % (len(frag), len(hexes[kh_ridx])))

    # ------------------------------------------------------------------
    # corridors for the 28 design pairs (+ vanilla gates where needed)
    corridor_log = []
    partner_idx = {}
    for key, pals in design_partners.items():
        partner_idx[ridx_by_key[key]] = set()
        for p in pals:
            pi, _ = rid_of(p)
            partner_idx[ridx_by_key[key]].add(pi)

    for ka, kb in raw_pairs:
        ra, a_new = rid_of(ka)
        rb, b_new = rid_of(kb)
        if not a_new:
            ra, rb = rb, ra
            a_new, b_new = True, False
        a_hexes = hexes[ra]
        reg_a = regions[ra - base_land]
        cap_a = m.idx(reg_a['col'], reg_a['row'])
        if b_new:
            b_hexes = hexes[rb]
        else:
            b_hexes = [i for i in range(m.width * m.height)
                       if m.get_region(i) == rb]

        edges = passable_edge_map(m, a_hexes).get(rb, 0)
        if b_new:
            width_ok = pair_width_ok(m, cap_a, a_hexes, b_hexes)
        else:
            width_ok = pair_width_ok(m, cap_a, a_hexes,
                                     gate_zone(m, a_hexes, set(b_hexes)))
        if edges >= 2 and width_ok:
            corridor_log.append((ka, kb, 'already realised (v2 regrow/fragment '
                                         'or earlier corridor): %d passable edges' % edges, 0, 0))
            continue

        depth_b = None if b_new else vanilla_depth(m, rb)
        transit = set(paintable) | {ra} | ({rb} if b_new else set())
        contact = {ti_idx, ra, rb} | partner_idx.get(ra, set())
        if b_new:
            contact |= partner_idx.get(rb, set())

        def is_allowed(j):
            col, row = m.col_row(j)
            if col > MAX_PAINT_COL:
                return False
            if m.get_region(j) not in transit:
                return False
            for q, r in neighbours(col, row, m.width, m.height):
                y = m.idx(q, r)
                ry = m.get_region(y)
                if ry == ti_idx or m.is_sea(y) or ry in contact:
                    continue
                return False
            return True

        path = corridor_path(m, a_hexes, paintable, ra, rb, transit, contact,
                             pilot, depth_b)
        if path is None:
            corridor_log.append((ka, kb, 'ERROR: no corridor path found', 0, 0))
            continue
        strip_items = widen_strip(m, path, is_allowed)
        strip = [j for j, _ in strip_items]
        # ownership: split at the PATH midpoint (laterals follow their anchor);
        # vanilla partner -> whole strip to A
        if b_new:
            half = len(path) // 2
        else:
            half = len(path)
        owner = {}
        for j, k2 in strip_items:
            owner[j] = ra if k2 < half else rb
        # owner-specific contact fixup (path search used the union rule)
        for j in list(owner):
            ow = owner[j]
            allowed_o = {ti_idx, ra if ow == rb else rb} | partner_idx.get(ow, set())
            col, row = m.col_row(j)
            bad = False
            for q, r in neighbours(col, row, m.width, m.height):
                y = m.idx(q, r)
                ry = m.get_region(y)
                if (not m.is_sea(y) and ry != ti_idx and ry not in allowed_o
                        and ry >= base_land and ry != ow):
                    bad = True
            if bad and b_new and owner[j] != ra:
                owner[j] = ra     # reassign to A if A tolerates the contact
        painted = 0
        for j in strip:
            ow = owner[j]
            if m.get_region(j) in paintable:
                ow_reg = regions[ow - base_land]
                apply_corridor_hex(m, j, ow, ow_reg, pilot, ground_idx,
                                   climate_idx)
                hexes[ow].append(j)
                painted += 1
        for rr in set(owner.values()):
            hexes[rr] = sorted(set(hexes[rr]))

        # vanilla gate: >=2 strip hexes adjacent to B, unlock chains into B
        gate_unlocks = 0
        if not b_new:
            def adj_b(j):
                col, row = m.col_row(j)
                return any(m.get_region(m.idx(q, r)) == rb
                           for q, r in neighbours(col, row, m.width, m.height))

            gate_hexes = [j for j in owner if adj_b(j)]
            if len(gate_hexes) < 2:
                extra = set()
                for j in list(owner):
                    col, row = m.col_row(j)
                    for q, r in neighbours(col, row, m.width, m.height):
                        y = m.idx(q, r)
                        if (m.get_region(y) in paintable and y not in owner
                                and adj_b(y) and is_allowed(y)):
                            extra.add(y)
                for y in sorted(extra)[:2]:
                    apply_corridor_hex(m, y, ra, reg_a, pilot, ground_idx,
                                       climate_idx)
                    hexes[ra].append(y)
                    owner[y] = ra
                    painted += 1
                gate_hexes = [j for j in owner if adj_b(j)]
            for j in sorted(set(gate_hexes))[:2]:
                col, row = m.col_row(j)
                best_v, best_d = None, None
                for q, r in neighbours(col, row, m.width, m.height):
                    y = m.idx(q, r)
                    if m.get_region(y) == rb:
                        d = depth_b.get(y)
                        if d is not None and (best_d is None or d < best_d):
                            best_v, best_d = y, d
                if best_v is not None:
                    for i2 in unlock_chain(m, rb, best_v, depth_b):
                        unlocks.append((flat[rb], i2 % m.width, i2 // m.width))
                        gate_unlocks += 1

        # spine: capital <-> attach for both new endpoints
        spine = 0
        attach_a = None
        for j in strip:
            if owner.get(j) == ra:
                col, row = m.col_row(j)
                for q, r in neighbours(col, row, m.width, m.height):
                    y = m.idx(q, r)
                    if m.get_region(y) == ra:
                        attach_a = y
                        break
            if attach_a is not None:
                break
        if attach_a is not None:
            spine += spine_carve(m, hexes[ra], cap_a, attach_a, pilot, ground_idx)
        if b_new:
            reg_b = regions[rb - base_land]
            cap_b = m.idx(reg_b['col'], reg_b['row'])
            attach_b = None
            for j in strip:
                if owner.get(j) == rb:
                    col, row = m.col_row(j)
                    for q, r in neighbours(col, row, m.width, m.height):
                        y = m.idx(q, r)
                        if m.get_region(y) == rb:
                            attach_b = y
                            break
                if attach_b is not None:
                    break
            if attach_b is not None:
                spine += spine_carve(m, hexes[rb], cap_b, attach_b, pilot,
                                     ground_idx)

        # width fix: eliminate one-hex pinches by widening locally
        width_fixes = 0
        for _ in range(30):
            if b_new:
                b_side = hexes[rb]
            else:
                b_side = gate_zone(m, hexes[ra], set(b_hexes))
            cut = find_cut(m, cap_a, hexes[ra], b_side)
            if cut is None:
                break
            col, row = m.col_row(cut)
            ow = m.get_region(cut)
            fixed = False
            # option 1: open an adjacent impassable hex of A or B as a bypass
            # lane (for a vanilla hex this is another gate unlock)
            for q, r in neighbours(col, row, m.width, m.height):
                j = m.idx(q, r)
                rj = m.get_region(j)
                if rj in (ra, rb) and not m.is_sea(j) and not m.get_passable(j):
                    m.set_passable(j, True)
                    jc, jr = m.col_row(j)
                    if (rj >= base_land and in_pilot_window(jc, jr)
                            and jc < TEMPLATE_WIDTH and pilot.get('ground')):
                        gi = pilot['ground'][jr * TEMPLATE_WIDTH + jc] - 1
                        if (0 <= gi < len(m.land_ground)
                                and m.land_ground[gi] == 'mountain'):
                            m.set_ground(j, ground_idx['hills'])
                    if rj < base_land:
                        unlocks.append((flat[rj], jc, jr))
                    width_fixes += 1
                    fixed = True
                    break
            if fixed:
                continue
            # option 2: add an adjacent paintable hex to the cut hex's region
            for q, r in neighbours(col, row, m.width, m.height):
                j = m.idx(q, r)
                if m.get_region(j) in paintable and is_allowed(j):
                    ow2 = ow if ow in (ra, rb) else ra
                    apply_corridor_hex(m, j, ow2, regions[ow2 - base_land],
                                       pilot, ground_idx, climate_idx)
                    hexes[ow2].append(j)
                    width_fixes += 1
                    fixed = True
                    break
            if not fixed:
                break

        edges2 = passable_edge_map(m, hexes[ra]).get(rb, 0)
        ka_s = ka.replace('att_reg_', '')
        kb_s = kb.replace('att_reg_', '')
        ra_s = regions[ra - base_land]['key'].replace('att_reg_', '')
        if b_new:
            own_txt = 'split %s/%s=%d/%d' % (ka_s, kb_s, min(half, painted),
                                             painted - min(half, painted))
        else:
            own_txt = '%s owns all (vanilla gate into %s)' % (ra_s, kb_s)
        corridor_log.append((ka, kb,
                             'corridor: %d strip hexes (%s), %d passable '
                             'edges, %d gate unlocks, %d spine, %d width fixes' %
                             (painted, own_txt, edges2, gate_unlocks, spine,
                              width_fixes), painted, edges2))

    # ------------------------------------------------------------------
    # cliff pass over all changed land (CAIME UpdateCliffs semantics)
    cliffs = 0
    for rr, hx in hexes.items():
        for i in hx:
            col, row = m.col_row(i)
            if any(m.is_sea(m.idx(q, r))
                   for q, r in neighbours(col, row, m.width, m.height)):
                m.set_sealow(i, 3)
                cliffs += 1

    van_unlocks = [u for u in unlocks if u[0] in ('att_reg_khwarasan_merv',
                                                  'att_reg_transcaspia_kath')]
    decisions.append(
        'D2 VANILLA GATES (merv/kath): neither region has any passable hex '
        'adjacent to paintable land (merv: exactly one, at (942,294); kath: '
        'none -- both are rimmed by impassable vanilla fringe facing TI). '
        'Each vanilla design adjacency therefore ends its corridor at a '
        '2-hex gate and unlocks the minimal chain of rim hexes (passability '
        'bit only, ground/climate/region untouched): %s.' %
        ', '.join('%s(%d,%d)' % u for u in van_unlocks))

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    crc = m.save(args.out)
    print('connect: %s -> %s (crc32 = 0x%08X)' % (args.map, args.out, crc))
    print('decisions:')
    for d in decisions:
        print('  - %s' % d)
    print('corridors (%d design pairs):' % len(raw_pairs))
    for ka, kb, note, painted, edges in corridor_log:
        print('  %-34s %-34s %s' % (ka.replace('att_reg_', ''), kb.replace('att_reg_', ''), note))
    if unlocks:
        print('vanilla passability unlocks (%d hexes): %s' %
              (len(unlocks), ', '.join('%s(%d,%d)' % u for u in unlocks)))

    # ------------------------------------------------------------------
    # region_stats.csv (v2)
    if args.stats:
        write_v2_stats(m, ref, regions, hexes, base_land, shift, args.stats,
                       raw_pairs)
        print('stats -> %s' % args.stats)
    return 0


def write_v2_stats(m, ref, regions, hexes, base_land, shift, path, raw_pairs):
    """v2 region stats: areas, provenance vs resize, passable edges to each
    design partner, corridor budget."""
    ground_names = m.land_ground
    climate_names = m.climates
    partners_of = {r['key']: set(r['design_adjacency']) for r in regions}
    edges_by_region = {}
    for ridx, hx in hexes.items():
        edges_by_region[ridx] = passable_edge_map(m, hx)
    ref_n_land = len(ref.land_regions)
    ref_lake = ref.regions_flat().index('att_sea_lake')
    rows = []
    for k, reg in enumerate(regions):
        ridx = base_land + k
        hx = hexes[ridx]
        prev = Counter()
        for i in hx:
            pr = ref.get_region(i)
            if pr == ref_lake:
                prev['lake'] += 1
            elif pr >= ref_n_land:
                prev['sea'] += 1
            else:
                prev['ti'] += 1
        gm, cm = Counter(), Counter()
        for i in hx:
            g = m.get_ground(i)
            gm[ground_names[g] if 0 <= g < len(ground_names) else '?'] += 1
            c = m.get_climate(i)
            cm[climate_names[c] if 0 <= c < len(climate_names) else '?'] += 1
        passable = sum(1 for i in hx if m.get_passable(i))
        edge_txt = ';'.join(
            '%s:%d' % (p.replace('att_reg_', ''), edges_by_region[ridx].get(
                m.land_regions.index(p) if p in m.land_regions else -1, 0))
            for p in sorted(partners_of[reg['key']]))
        base_hexes = target_area(reg['fert']) + (37 if reg['key'] == 'att_reg_ferghana_khujand' else 0)
        rows.append([
            ridx, reg['key'], reg['name'], reg['batch'], reg['province_key'],
            reg['is_prov_capital'], reg['col'], reg['row'], reg['fert'],
            target_area(reg['fert']), len(hx), len(hx) - base_hexes,
            passable, len(hx) - passable,
            prev['ti'], prev['lake'], prev['sea'],
            ';'.join('%s:%d' % kv for kv in sorted(gm.items())),
            ';'.join('%s:%d' % kv for kv in sorted(cm.items())),
            ';'.join(sorted(partners_of[reg['key']])),
            edge_txt,
        ])
    cols = ['index', 'key', 'name', 'batch', 'province', 'is_prov_capital',
            'capital_col', 'capital_row', 'fert', 'target_area', 'hexes',
            'corridor_added', 'passable', 'impassable', 'from_ti', 'from_lake',
            'from_sea', 'ground_mix', 'climate_mix', 'design_partners',
            'passable_edges_per_design_partner']
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in rows:
            w.writerow(r)


# ---------------------------------------------------------------------------
# validate

def region_ids(m):
    n = m.width * m.height
    out = [0] * n
    for i in range(n):
        out[i] = m.get_region(i)
    return out


def sea_adjacency_sets(m, region_ids_list):
    """CAIME RegionsValidator rule: for each region, the set of adjacent land
    regions that touch it through a beach hex or a port-slot hex."""
    n_land = len(m.land_regions)
    sets = {}
    n = m.width * m.height
    for i in range(n):
        ri = region_ids_list[i]
        col, row = i % m.width, i // m.width
        for q, r in neighbours(col, row, m.width, m.height):
            j = r * m.width + q
            rj = region_ids_list[j]
            if rj < 0 or rj == ri:
                continue
            if rj < n_land:
                # land hex neighbour: does it face this region as beach / port?
                low = m.get_sealow(j)
                slot = m.get_slot(j)
                if low == 2 or slot == 1:
                    sets.setdefault(ri, set()).add(rj)
    return sets


def contiguity(m, blob, width):
    if not blob:
        return False, 0
    start = blob[0]
    want = set(blob)
    seen = {start}
    dq = deque([start])
    while dq:
        i = dq.popleft()
        col, row = i % width, i // width
        for q, r in neighbours(col, row, width, m.height):
            j = r * width + q
            if j in want and j not in seen:
                seen.add(j)
                dq.append(j)
    return len(seen) == len(blob), len(seen)


def cmd_validate(args):
    results = []

    def rec(check, status, detail=''):
        results.append((check, status, detail))
        print('[%s] %s%s' % (status, check, (' — ' + detail) if detail else ''))

    tpl = MapHex16.load(args.template)
    res = MapHex16.load(args.resize)
    new = MapHex16.load(args.map)
    regions = load_regions_csv(args.csv)

    # -- template sanity
    ok = (tpl.width == TEMPLATE_WIDTH and tpl.height == TEMPLATE_HEIGHT
          and len(tpl.land_regions) == 187 and len(tpl.sea_regions) == 37
          and len(tpl.land_colours) == LAND_COLOURS_COUNT
          and len(tpl.sea_colours) == SEA_COLOURS_COUNT
          and tpl.minor == V15)
    rec('template v15 1016x720, 187+37 regions, 290/289 colours',
        'PASS' if ok else 'FAIL')

    # -- resize checks
    ok = res.width == NEW_WIDTH and res.height == TEMPLATE_HEIGHT
    rec('resize dimensions %dx%d' % (res.width, res.height), 'PASS' if ok else 'FAIL')
    same = (res.land_regions == tpl.land_regions and res.sea_regions == tpl.sea_regions
            and res.land_ground == tpl.land_ground and res.sea_ground == tpl.sea_ground
            and res.climates == tpl.climates and res.attritions == tpl.attritions
            and res.land_colours == tpl.land_colours and res.sea_colours == tpl.sea_colours
            and res.game == tpl.game and res.campaign == tpl.campaign
            and res.major == tpl.major and res.minor == tpl.minor)
    rec('resize header/string/colour arrays identical to template',
        'PASS' if same else 'FAIL')
    # cell byte identity for original columns
    mism = 0
    tpl_row = tpl.width * 16
    res_row = res.width * 16
    for r in range(tpl.height):
        base_t = r * tpl_row
        base_r = r * res_row
        if res.cells[base_r:base_r + tpl_row] != tpl.cells[base_t:base_t + tpl_row]:
            mism += 1
    rec('resize: columns 0..1015 byte-identical to template (all 720 rows)',
        'PASS' if mism == 0 else 'FAIL', '%d rows differ' % mism)
    bad_copy = 0
    comp = {'land_ti': 0, 'sea_mi': 0, 'other': 0}
    ti_idx = tpl.land_regions.index('att_reg_terra_incognita')
    mi_idx = tpl.regions_flat().index('att_sea_mare_indicum')
    for r in range(tpl.height):
        src = tpl.cells[r * tpl.width * 16 + (tpl.width - 1) * 16: r * tpl.width * 16 + tpl.width * 16]
        for c in range(tpl.width, res.width):
            o = r * res.width * 16 + c * 16
            if res.cells[o:o + 16] != src:
                bad_copy += 1
    for r in range(tpl.height):
        for c in range(tpl.width, res.width):
            ri = res.get_region(res.idx(c, r))
            if ri == mi_idx:
                comp['sea_mi'] += 1
            elif ri == ti_idx and not res.get_passable(res.idx(c, r)):
                comp['land_ti'] += 1
            else:
                comp['other'] += 1
    rec('resize: every new column = copy of column 1015',
        'PASS' if bad_copy == 0 else 'FAIL', '%d cells differ' % bad_copy)
    exp = {'TI': 90592, 'MI': 18848}
    got = {'land_ti': comp['land_ti'], 'sea_mi': comp['sea_mi']}
    rec('resize: +109,440 added hexes = 90,592 impassable TI + 18,848 mare indicum '
        '(S0 T5)', 'PASS' if got == {'land_ti': exp['TI'], 'sea_mi': exp['MI']} else 'FAIL',
        'got %s' % got)
    rec('resize CRC32 (zlib.crc32 of body, little-endian trailer)', 'PASS',
        'verified at load')

    # -- painted file: arrays
    ok = (len(new.land_regions) == 210 and len(new.sea_regions) == 37)
    rec('painted: region counts 210 land / 37 sea', 'PASS' if ok else 'FAIL',
         'got %d/%d' % (len(new.land_regions), len(new.sea_regions)))
    appended = new.land_regions[187:]
    ok = appended == [r['key'] for r in regions]
    rec('painted: 23 new keys appended in regions.csv order',
        'PASS' if ok else 'FAIL', ';'.join(appended[:3]) + '...')
    rec('painted: sea array untouched',
        'PASS' if new.sea_regions == tpl.sea_regions else 'FAIL')

    # -- byte audit painted vs resize
    base_land = 187
    shift = 23
    n = new.width * new.height
    cat = {'sea-remap': 0, 'painted': 0, 'identical': 0, 'ILLEGAL': 0,
           'vanilla-unlock': 0}
    painted_by_region = {base_land + k: [] for k in range(shift)}
    illegal_examples = []
    unlocked_hexes = []
    ti_idx_res = res.land_regions.index('att_reg_terra_incognita')
    for i in range(n):
        a = res.cells[i * 16:i * 16 + 16]
        b = new.cells[i * 16:i * 16 + 16]
        if a == b:
            cat['identical'] += 1
            continue
        ri_new = new.get_region(i)
        ri_old = res.get_region(i)
        if ri_new == ri_old + shift and ri_old >= base_land:
            # region-only change; ensure only region bits differ
            t = bytearray(a)
            vv = ri_new + 1
            t[0] = (t[0] & 0b111) | ((vv << 3) & 0xFF)
            t[1] = (vv >> 5) & 0xFF
            if bytes(t) == b:
                cat['sea-remap'] += 1
            else:
                cat['ILLEGAL'] += 1
                if len(illegal_examples) < 5:
                    illegal_examples.append((i, 'sea-remap+extra'))
        elif (ri_new == ri_old and 0 <= ri_old < base_land
              and ri_old != ti_idx_res):
            # vanilla-unlock: passability bit cleared and nothing else changed
            t = bytearray(a)
            t[2] = b[2]
            if bytes(t) == b and (a[2] ^ b[2]) == 0x08 and (b[2] & 0x08) == 0:
                cat['vanilla-unlock'] += 1
                unlocked_hexes.append(i)
            else:
                cat['ILLEGAL'] += 1
                if len(illegal_examples) < 5:
                    illegal_examples.append((i, 'vanilla+extra'))
        elif ri_new in painted_by_region:
            cat['painted'] += 1
            painted_by_region[ri_new].append(i)
        else:
            cat['ILLEGAL'] += 1
            if len(illegal_examples) < 5:
                illegal_examples.append((i, 'old=%s new=%s' % (ri_old, ri_new)))
    rec('byte audit: only allowed changes vs resize (sea remap / painted hexes '
        '/ vanilla passability unlocks)',
        'PASS' if cat['ILLEGAL'] == 0 and cat['vanilla-unlock'] <= VANILLA_UNLOCK_LIMIT else 'FAIL',
        'identical=%d sea-remap=%d painted=%d vanilla-unlock=%d ILLEGAL=%d %s' %
        (cat['identical'], cat['sea-remap'], cat['painted'], cat['vanilla-unlock'],
         cat['ILLEGAL'], illegal_examples))

    # -- per new region checks
    bad = []
    over = []
    for k, reg in enumerate(regions):
        ridx = base_land + k
        blob = painted_by_region.get(ridx, [])
        if not blob:
            bad.append('%s empty' % reg['key'])
            continue
        contig, comp_size = contiguity(new, blob, new.width)
        if not contig:
            bad.append('%s not contiguous (%d/%d)' % (reg['key'], comp_size, len(blob)))
        tgt = target_area(reg['fert'])
        if len(blob) < 40:
            bad.append('%s area %d below 40' % (reg['key'], len(blob)))
        elif len(blob) > tgt + 200:
            bad.append('%s area %d exceeds target %d + 200 corridor budget'
                       % (reg['key'], len(blob), tgt))
        elif len(blob) > 120:
            over.append('%s=%d (target %d + corridors)' % (reg['key'], len(blob), tgt))
        cap_i = new.idx(reg['col'], reg['row'])
        if new.get_slot(cap_i) != 0 or not new.get_passable(cap_i) or new.is_sea(cap_i):
            bad.append('%s capital hex bad (slot=%s passable=%s sea=%s)' %
                       (reg['key'], new.get_slot(cap_i), new.get_passable(cap_i),
                        new.is_sea(cap_i)))
        if new.get_region(cap_i) != ridx:
            bad.append('%s capital not in own region' % reg['key'])
    rec('painted: all 23 regions non-empty, contiguous, >=40 hexes, capital '
        'slot 0 / passable / land (corridor budget: target+200)', 'PASS' if not bad else 'FAIL',
        '; '.join(bad) if bad else '')
    if over:
        rec('regions above the v1 compact-blob cap of 120 hexes (corridor '
            'additions, within budget)', 'INFO', '; '.join(over))

    # -- no unassigned / invalid region hexes
    ids = region_ids(new)
    inv = sum(1 for x in ids if x < 0)
    rec('painted: no hex with invalid (unassigned) region', 'PASS' if inv == 0 else 'FAIL',
        '%d invalid' % inv)
    # no hex left in TI inside any blob, blobs disjoint
    overlap = Counter()
    for k in range(shift):
        for i in painted_by_region[base_land + k]:
            overlap[i] += 1
    ov = sum(1 for v in overlap.values() if v > 1)
    rec('painted: region hex sets disjoint (no hex painted twice)', 'PASS' if ov == 0 else 'FAIL')

    # -- town slots total
    slots = 0
    for i in range(n):
        if new.get_slot(i) >= 0:
            slots += 1
    rec('painted: town-slot hexes 13,725 (= 13,702 vanilla + 23 capitals)',
        'PASS' if slots == 13725 else 'FAIL', 'got %d' % slots)

    # -- sea region adjacency regression (CAIME rule).
    # Regression = (a) any SEA region's adjacent-land count grows, or
    # (b) any region crosses the >9 warning threshold (baseline <= 9 -> new > 9).
    # Pre-existing >9 counts in the vanilla map are reported as INFO, not FAIL.
    sets_tpl = sea_adjacency_sets(tpl, region_ids(tpl))
    sets_new = sea_adjacency_sets(new, ids)
    n_sea_tpl = len(tpl.sea_regions)
    regress = []
    crossed = []
    preexisting = []
    land_growth = []
    names = new.regions_flat()
    for ri, s in sets_new.items():
        if ri >= base_land + shift:
            base_ri = ri - shift          # vanilla sea region, shifted by insert
        elif ri >= base_land:
            base_ri = None                # brand-new region: no baseline
        else:
            base_ri = ri
        t = sets_tpl.get(base_ri, set()) if base_ri is not None else set()
        if len(s) > len(t):
            if ri >= base_land + shift:
                regress.append('%s %d->%d' % (names[ri], len(t), len(s)))
            else:
                land_growth.append('%s %d->%d' % (names[ri], len(t), len(s)))
        if len(s) > 9:
            if len(t) <= 9:
                crossed.append('%s %d->%d' % (names[ri], len(t), len(s)))
            else:
                preexisting.append('%s %d (vanilla)' % (names[ri], len(s)))
    rec('sea-region adjacent-land-regression rule: no sea region grew',
        'PASS' if not regress else 'FAIL', '; '.join(regress[:5]))
    rec('no region newly crosses the >9 land-neighbours warning threshold',
        'PASS' if not crossed else 'FAIL',
        ('; '.join(crossed[:5]) if crossed else
         ('pre-existing vanilla >9 (INFO): ' + '; '.join(preexisting[:6]))))
    if land_growth:
        rec('land-region beach/port adjacency growth (benign, <=9)', 'INFO',
            '; '.join(land_growth[:5]))

    # -- residual khujand lake cluster (INFO)
    flat = new.regions_flat()
    lake_idx = flat.index('att_sea_lake')
    kh = next(r for r in regions if r['key'] == 'att_reg_ferghana_khujand')
    cap_i = new.idx(kh['col'], kh['row'])
    col, row = new.col_row(cap_i)
    remaining = 0
    lake_seen = set()
    dq = deque([(col, row)])
    vis = {(col, row)}
    while dq:
        c, r = dq.popleft()
        for q, rr in neighbours(c, r, new.width, new.height):
            if (q, rr) in vis:
                continue
            vis.add((q, rr))
            j = new.idx(q, rr)
            if new.get_region(j) == lake_idx:
                lake_seen.add((q, rr))
                dq.append((q, rr))
            elif abs(q - col) < 30 and abs(rr - row) < 30:
                dq.append((q, rr))
    # count connected lake hexes adjacent to the search area
    all_lake = [i for i in range(n) if ids[i] == lake_idx]
    rec('residual att_sea_lake hexes near khujand (blob-scoped U3 repaint)',
        'INFO', 'lake hexes adjacent to khujand blob: %d; total att_sea_lake '
        'map-wide: %d (was 2,232)' % (len(lake_seen), len(all_lake)))

    # -- v2: design pair set derivation (province co-membership + geography)
    design_pairs = set()
    for reg in regions:
        for other in reg['design_adjacency']:
            if other in [r2['key'] for r2 in regions] or other in new.land_regions:
                design_pairs.add(frozenset((reg['key'], other)))
    if args.pairs and os.path.exists(args.pairs):
        pairs = load_adjacency_check(args.pairs)
    else:
        pairs, seen_p = [], set()
        for reg in regions:
            for other in reg['design_adjacency']:
                p = frozenset((reg['key'], other))
                if other in [r2['key'] for r2 in regions] or other in new.land_regions:
                    if p not in seen_p:
                        seen_p.add(p)
                        pairs.append((reg['key'], other))
    if args.provinces and os.path.exists(args.provinces):
        van_keys = set(new.land_regions) - set(r2['key'] for r2 in regions)
        derived, brk = derive_design_pairs(regions,
                                           load_provinces_csv(args.provinces),
                                           van_keys)
        rec('design pair derivation: province co-membership (minus linear '
            'chains) + cross-province adjacency == regions.csv set',
            'PASS' if derived == design_pairs and len(pairs) == len(design_pairs)
            else 'FAIL',
            'intra-province kept=%d, chained-out=%d, cross-province=%d, total=%d'
            % (len(brk['intra_kept']), len(brk['intra_chained_out']),
               len(brk['cross']), len(derived)))

    # -- v2: every design pair realised with >=1 passable edge and width >= 2
    ridx_by_key = {r['key']: base_land + k for k, r in enumerate(regions)}
    pair_fail, pair_rows = [], []
    for ka, kb in pairs:
        ra = ridx_by_key.get(ka)
        rb = ridx_by_key.get(kb)
        if ra is None and rb is None:
            pair_fail.append('%s=%s: neither side is a new region' % (ka, kb))
            continue
        if ra is None:
            ka, kb = kb, ka
            ra, rb = rb, ra
        a_hexes = painted_by_region.get(ra, [])
        rb_idx = rb if rb is not None else new.land_regions.index(kb)
        reg_a = regions[ra - base_land]
        cap_a = new.idx(reg_a['col'], reg_a['row'])
        edges = passable_edge_map(new, a_hexes).get(rb_idx, 0)
        if rb is not None:
            b_hexes = painted_by_region.get(rb_idx, [])
        else:
            b_all = [i for i in range(n) if new.get_region(i) == rb_idx]
            b_hexes = gate_zone(new, a_hexes, set(b_all))
        w_ok = pair_width_ok(new, cap_a, a_hexes, b_hexes)
        pair_rows.append('%s=%s edges=%d width=%s' %
                         (ka.replace('att_reg_', ''), kb.replace('att_reg_', ''),
                          edges, 'ok' if w_ok else 'PINCH'))
        if edges < 1:
            pair_fail.append('%s=%s: 0 passable edges' % (ka, kb))
        if not w_ok:
            pair_fail.append('%s=%s: one-hex pinch on the connection' % (ka, kb))
    rec('all %d design adjacencies realised with passable edges' % len(pairs),
        'PASS' if not pair_fail else 'FAIL',
        '; '.join(r for r in pair_rows if not r.endswith('width=ok')) or
        'all pairs >=1 passable edge')
    rec('corridor width >= 2 for every design pair (no single-hex pinch '
        'between capitals)', 'PASS' if not any('PINCH' in f for f in pair_fail)
        else 'FAIL', '; '.join(pair_fail) or '')
    if args.out:
        with open(args.out + '.pairs', 'w', encoding='utf-8') as f:
            for row in pair_rows:
                f.write(row + '\n')

    # -- v2: no unintended adjacency (new-new subset of design; vanilla only
    #    the three designed vanilla contacts)
    adj_new, adj_van = realised_adjacency(new,
                                          {base_land + k: painted_by_region[base_land + k]
                                           for k in range(shift)}, base_land)
    realised_new, realised_van = set(), set()
    for ridx, s in adj_new.items():
        for p in s:
            realised_new.add(frozenset((flat[ridx], flat[p])))
    for ridx, s in adj_van.items():
        for p in s:
            if flat[p] != 'att_reg_terra_incognita':
                realised_van.add(frozenset((flat[ridx], flat[p])))
    extra_new = sorted('~'.join(sorted(p)) for p in realised_new - design_pairs)
    allowed_van = set(frozenset(p) for p in (
        ('att_reg_bactria_balkh', 'att_reg_khwarasan_merv'),
        ('att_reg_sogdiana_bukhara', 'att_reg_khwarasan_merv'),
        ('att_reg_sogdiana_bukhara', 'att_reg_transcaspia_kath')))
    extra_van = sorted('~'.join(sorted(p)) for p in realised_van - allowed_van)
    rec('no unintended new-new adjacency beyond the 28 design pairs',
        'PASS' if not extra_new else 'FAIL', ', '.join(extra_new[:8]) or 'none')
    rec('new-vanilla land adjacency limited to balkh-merv / bukhara-merv / '
        'bukhara-kath', 'PASS' if not extra_van else 'FAIL',
        ', '.join(extra_van[:8]) or 'none')

    # -- v2: no enclosed region (one passable network; no enclosed sea pocket)
    caps = [new.idx(r['col'], r['row']) for r in regions]
    pass_land = set(i for i in range(n)
                    if not new.is_sea(i) and new.get_passable(i))
    seen_g = {caps[0]}
    dq = deque([caps[0]])
    while dq:
        i = dq.popleft()
        col, row = i % new.width, i // new.width
        for q, r in neighbours(col, row, new.width, new.height):
            j = r * new.width + q
            if j in pass_land and j not in seen_g:
                seen_g.add(j)
                dq.append(j)
    enclosed = [regions[k]['key'] for k in range(shift) if caps[k] not in seen_g]
    rec('no enclosed region: all 23 capitals in one passable land network',
        'PASS' if not enclosed else 'FAIL', ', '.join(enclosed) or
        'network covers %d passable hexes' % len(seen_g))
    # enclosed sea pockets: sea clusters touching a new region must also touch
    # something that is not a new region (TI / vanilla / map edge)
    new_ridx = set(painted_by_region)
    pocket = []
    vis_sea = set()
    for i in range(n):
        if not new.is_sea(i) or i in vis_sea:
            continue
        col, row = i % new.width, i // new.width
        if not any(new.get_region(r * new.width + q) in new_ridx
                   for q, r in neighbours(col, row, new.width, new.height)):
            continue
        cl = [i]
        vis_sea.add(i)
        dq = deque([i])
        touches_other = False
        while dq:
            j = dq.popleft()
            jc, jr = j % new.width, j // new.width
            for q, r in neighbours(jc, jr, new.width, new.height):
                k2 = r * new.width + q
                if new.is_sea(k2):
                    if k2 not in vis_sea:
                        vis_sea.add(k2)
                        cl.append(k2)
                        dq.append(k2)
                elif new.get_region(k2) not in new_ridx:
                    touches_other = True
        if not touches_other:
            pocket.append('%d hexes at (%d,%d)' % (len(cl), col, row))
    rec('no enclosed sea pocket fully surrounded by new regions',
        'PASS' if not pocket else 'FAIL', '; '.join(pocket) or 'none')

    # -- v2: land budget
    def land_counts(mm):
        c = {'ti': 0, 'lake': 0, 'mi': 0, 'pass_land': 0, 'new': 0}
        f = mm.regions_flat()
        tii = mm.land_regions.index('att_reg_terra_incognita')
        lki = f.index('att_sea_lake')
        mii = f.index('att_sea_mare_indicum')
        for i2 in range(mm.width * mm.height):
            r2 = mm.get_region(i2)
            if r2 == tii:
                c['ti'] += 1
            elif r2 == lki:
                c['lake'] += 1
            elif r2 == mii:
                c['mi'] += 1
            if base_land <= r2 < base_land + shift:
                c['new'] += 1
            if not mm.is_sea(i2) and mm.get_passable(i2):
                c['pass_land'] += 1
        return c
    cres, cnew = land_counts(res), land_counts(new)
    rec('land budget vs resize', 'INFO',
        'new-region hexes=%d (v1 1,763); TI %d->%d (%+d); lake %d->%d (%+d); '
        'MI %d->%d; passable land %d->%d (%+d); vanilla unlocks=%d' %
        (cnew['new'], cres['ti'], cnew['ti'], cnew['ti'] - cres['ti'],
         cres['lake'], cnew['lake'], cnew['lake'] - cres['lake'],
         cres['mi'], cnew['mi'], cres['pass_land'], cnew['pass_land'],
         cnew['pass_land'] - cres['pass_land'], cat['vanilla-unlock']))

    # -- CRC + sizes
    body = open(args.map, 'rb').read()
    crc_ok = (zlib.crc32(body[:-4]) & 0xFFFFFFFF) == struct.unpack('<I', body[-4:])[0]
    rec('painted CRC32 valid', 'PASS' if crc_ok else 'FAIL',
        'size %d bytes (= header %d + %d cells + 4)' %
        (len(body), len(body) - 4 - len(new.cells), len(new.cells)))

    # -- optional maphex.py cross-parse
    if args.maphex:
        sys.path.insert(0, os.path.dirname(os.path.abspath(args.maphex)))
        from maphex import MapHex  # noqa
        mm = MapHex(args.map)
        ok = (mm.width == new.width and mm.height == new.height
              and mm.land_regions == new.land_regions and mm.sea_regions == new.sea_regions)
        # full decode cross-check on a deterministic sample + all painted hexes
        import random
        rng = random.Random(20261028)
        sample = rng.sample(range(n), 5000) + [i for k in range(shift)
                                               for i in painted_by_region[base_land + k]]
        diff = 0
        for i in set(sample):
            a = mm.decode(i)
            b0 = new.cells
            if (a['region'] != new.get_region(i) or a['sea'] != new.is_sea(i)
                    or a['passable'] != new.get_passable(i)
                    or a['slot'] != new.get_slot(i)
                    or a['ground'] != new.get_ground(i)
                    or a['climate'] != new.get_climate(i)
                    or a['attrition'] != new.get_attrition(i)):
                diff += 1
        rec('maphex.py cross-parse (arrays + %d hex decode samples)' % len(set(sample)),
            'PASS' if ok and diff == 0 else 'FAIL', '%d decode diffs' % diff)

    # -- results file
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, 'w', encoding='utf-8') as f:
            for check, status, detail in results:
                f.write('[%s] %s%s\n' % (status, check, (' — ' + detail) if detail else ''))
        print('validation results -> %s' % args.out)

    failed = [r for r in results if r[1] == 'FAIL']
    print('---\n%d checks, %d PASS, %d FAIL, %d INFO' %
          (len(results), sum(1 for r in results if r[1] == 'PASS'), len(failed),
           sum(1 for r in results if r[1] == 'INFO')))
    return 1 if failed else 0


# ---------------------------------------------------------------------------
# preview (PIL)

def cmd_preview(args):
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        raise SystemExit('PIL required for preview; run under the venv python')
    m = MapHex16.load(args.map)
    regions = load_regions_csv(args.csv)
    n_land = len(m.land_regions)
    ids = region_ids(m)

    img = Image.new('RGB', (m.width, m.height))
    px = img.load()
    for i, ri in enumerate(ids):
        col, row = i % m.width, i // m.width
        if ri < 0:
            c = (0, 0, 0)
        elif ri < n_land:
            if m.land_regions[ri] == 'att_reg_terra_incognita':
                c = (24, 24, 24) if not m.get_passable(i) else (40, 40, 40)
            else:
                v = m.land_colours[ri] if ri < len(m.land_colours) else 0
                c = ((v >> 16) & 255, (v >> 8) & 255, v & 255)
                if ri >= 187:
                    # brighten new regions so they stand out
                    c = (min(255, 60 + c[0]), min(255, 60 + c[1]), min(255, 60 + c[2]))
                    if not m.get_passable(i):
                        c = (c[0] // 2, c[1] // 2, c[2] // 2)
                else:
                    c = (c[0] * 60 // 100, c[1] * 60 // 100, c[2] * 60 // 100)
        else:
            v = m.sea_colours[ri - n_land] if ri - n_land < len(m.sea_colours) else 0
            c = ((v >> 16) & 255, (v >> 8) & 255, v & 255)
            c = (c[0] * 45 // 100 + 8, c[1] * 45 // 100 + 12, c[2] * 45 // 100 + 30)
        px[col, row] = c

    # capitals of new regions: white cross
    draw = ImageDraw.Draw(img)
    for reg in regions:
        col, row = reg['col'], reg['row']
        draw.line((col - 2, row, col + 2, row), fill=(255, 255, 255))
        draw.line((col, row - 2, col, row + 2), fill=(255, 255, 255))

    scale = 1
    full = img.resize((m.width * scale, m.height * scale), Image.NEAREST)
    zoom = img.crop((880, 230, m.width, 460)).resize(
        ((m.width - 880) * 3, (460 - 230) * 3), Image.NEAREST)
    out = Image.new('RGB', (full.width, full.height + zoom.height + 10), (16, 16, 16))
    out.paste(full, (0, 0))
    out.paste(zoom, (0, full.height + 10))
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    out.save(args.out)
    print('preview -> %s (top: full map; bottom: 3x zoom cols 880+ rows 230-460)' % args.out)


# ---------------------------------------------------------------------------

def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    repo = os.path.dirname(here)  # .../attila-map
    d_out = os.path.join(repo, 'out', 'gate1', 'hexbuild')

    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)

    p = sub.add_parser('resize', help='template -> 1168 columns (T5 semantics)')
    p.add_argument('--template', default=os.path.join(repo, 's0', 'template_map.hex'))
    p.add_argument('--width', type=int, default=NEW_WIDTH)
    p.add_argument('--out', default=os.path.join(d_out, 'main_attila_map_1168_resize.hex'))
    p.set_defaults(func=cmd_resize)

    p = sub.add_parser('paint-regions', help='paint the 23 new land regions')
    p.add_argument('--map', default=os.path.join(d_out, 'main_attila_map_1168_resize.hex'))
    p.add_argument('--csv', default=os.path.join(os.path.dirname(repo),
                                                 'attila_ca_design', '30_regions', 'regions.csv'))
    p.add_argument('--pilot', default=os.path.join(os.path.dirname(repo),
                                                   'attila_ca_design', '90_map_pilot'))
    p.add_argument('--out', default=os.path.join(d_out, 'main_attila_map_1168.hex'))
    p.add_argument('--stats', default=os.path.join(d_out, 'region_stats.csv'))
    p.set_defaults(func=cmd_paint)

    p = sub.add_parser('connect',
                       help='v2: corridors for the 28 design adjacencies, '
                            'bukhara/dahistan sever, bamiyan valley reshape, '
                            'khujand fragment, vanilla gates')
    p.add_argument('--map', default=os.path.join(d_out, 'main_attila_map_1168.hex'))
    p.add_argument('--resize', default=os.path.join(d_out, 'main_attila_map_1168_resize.hex'))
    p.add_argument('--csv', default=os.path.join(os.path.dirname(repo),
                                                 'attila_ca_design', '30_regions', 'regions.csv'))
    p.add_argument('--pairs', default=os.path.join(os.path.dirname(repo),
                                                   'attila_ca_design', '30_regions', 'adjacency_check.csv'))
    p.add_argument('--pilot', default=os.path.join(os.path.dirname(repo),
                                                   'attila_ca_design', '90_map_pilot'))
    p.add_argument('--out', default=os.path.join(d_out, 'main_attila_map_1168_v2.hex'))
    p.add_argument('--stats', default=os.path.join(d_out, 'region_stats.csv'))
    p.set_defaults(func=cmd_connect)

    p = sub.add_parser('validate', help='S0-style validation of resize + painted maps')
    p.add_argument('--template', default=os.path.join(repo, 's0', 'template_map.hex'))
    p.add_argument('--resize', default=os.path.join(d_out, 'main_attila_map_1168_resize.hex'))
    p.add_argument('--map', default=os.path.join(d_out, 'main_attila_map_1168.hex'))
    p.add_argument('--csv', default=os.path.join(os.path.dirname(repo),
                                                 'attila_ca_design', '30_regions', 'regions.csv'))
    p.add_argument('--pairs', default=os.path.join(os.path.dirname(repo),
                                                   'attila_ca_design', '30_regions', 'adjacency_check.csv'))
    p.add_argument('--provinces', default=os.path.join(os.path.dirname(repo),
                                                       'attila_ca_design', '30_regions', 'provinces.csv'))
    p.add_argument('--maphex', default=os.path.join(repo, 's0', 'tools', 'maphex.py'))
    p.add_argument('--out', default=os.path.join(d_out, 'validation_results.txt'))
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser('preview', help='PIL regions-layer preview PNG')
    p.add_argument('--map', default=os.path.join(d_out, 'main_attila_map_1168.hex'))
    p.add_argument('--csv', default=os.path.join(os.path.dirname(repo),
                                                 'attila_ca_design', '30_regions', 'regions.csv'))
    p.add_argument('--out', default=os.path.join(d_out, 'regions_preview.png'))
    p.set_defaults(func=cmd_preview)

    args = ap.parse_args(argv)
    return args.func(args) or 0


if __name__ == '__main__':
    sys.exit(main())
