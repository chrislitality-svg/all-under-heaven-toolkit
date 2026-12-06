#!/usr/bin/env python3
"""T4: Python port of CAIME's LookupImageExporter (Attila path).

Regenerates a campaign map's lookup TGA pair:

    <name>_lookup.tga           8bpp indexed, size = (2.36220472441*W, 2.36388888889*H)
    <name>_lookup_minimap.tga   8bpp indexed, size = (0.5157480314961*W, 0.5166666666667*H)

Ported 1:1 from CAIME/Classes/Exporters/LookupImageExporter.cs (CampaignMapToolkit,
main branch) plus the TGASharpLib byte layout the C# tool emits for an 8bpp indexed
bitmap (3rdParty/Libs/TGASharpLib/TGASharpLib.cs, TGA.LoadFunc(Bitmap) -> SaveFunc):

  * sizes: (ushort)(RATIO * MapWidth/Height) - float64 multiply then truncate,
  * resampling: NearestNeighbour() - projX = floor(x * sx), projY = floor(y * sy),
  * vertical flip applied twice (CacheColours once, CreateTgaImage once) = identity,
    implemented here as two literal flips for fidelity with the C#,
  * pixel value = RegionId cast to byte ((byte)int, -1 -> 255),
  * palette entry i (BGR): region colour for i < region count, opaque black beyond,
    region order = regions.xml document order, land rows first then sea rows
    (DatabaseViewModel.CacheColours -> CacheRegions land-then-sea passes),
  * TGA header: id=0, cmapType=1, imageType=1 (uncompressed colour-mapped),
    cmapSpec first=0/len=256/entrySize=24 (all palette alphas are 255, so
    TGASharpLib's ColorMapUseAlpha test picks 24bpp), xOrigin=yOrigin=0,
    pixelDepth=8, descriptor=0x08 (BottomLeft origin + 8 attribute bits - the
    "TW workaround" forced by TGASharpLib).
  * footer: 26 bytes, both offsets 0, "TRUEVISION-XFILE.\\0".

DEVIATION from literal CAIME (documented in out/gate1/t4_report.md): TGASharpLib's
SaveFunc with NewFormat=true (the default CAIME uses) additionally writes a
495-byte extension area whose first fields include DateTime.UtcNow - a
non-deterministic blob, and one the retail files do not contain (retail footers
carry extAreaOffset=0). This port writes the retail layout: header + palette +
pixels + footer, nothing else, so output is deterministic and byte-comparable
with the vanilla corpus.

Usage:
    t4_lookup.py export --map MAP.hex --regions-xml regions.xml --out DIR [--name NAME]
    t4_lookup.py compare --candidate A.tga --reference B.tga [--json OUT.json]

Standard library only.
"""

import argparse
import hashlib
import json
import os
import struct
import sys
import xml.etree.ElementTree as ET

# CAIME LookupImageExporter.cs constants (float64, same as C# double)
LOOKUP_RATIO_WIDTH = 2.36220472441
LOOKUP_RATIO_HEIGHT = 2.36388888889
MINIMAP_RATIO_WIDTH = 0.5157480314961
MINIMAP_RATIO_HEIGHT = 0.5166666666667

TGA_FOOTER = struct.pack('<II', 0, 0) + b'TRUEVISION-XFILE.' + b'\x00'  # 26 bytes


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------

def load_map(path):
    """Load a CAIME map.hex via the project's read-only reader (s0/tools/maphex.py)."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, os.path.join(root, 's0', 'tools'))
    from maphex import MapHex  # noqa: E402  (local project reader)
    return MapHex(path)


def load_region_colours(regions_xml_path, land_regions, sea_regions):
    """Port of CacheColours' colour cache (DatabaseViewModel.CacheRegions order).

    regions.xml rows in document order, filtered to the campaign map's regions:
    land rows first, then sea rows. Returns [(key, (r, g, b))].
    """
    root = ET.parse(regions_xml_path).getroot()
    rows = []
    for reg in root.findall('regions'):
        d = {child.tag: child.text for child in reg}
        rows.append((d['key'], int(d['r']), int(d['g']), int(d['b']), d['is_sea'] == '1'))

    land_set, sea_set = set(land_regions), set(sea_regions)
    known = land_set | sea_set
    missing = [k for k in land_regions + sea_regions if k not in {r[0] for r in rows}]
    if missing:
        raise SystemExit('Lookup Image Exporter - %s is missing in the database. Aborting...'
                         % missing[0])

    land = [(k, (r, g, b)) for k, r, g, b, is_sea in rows if not is_sea and k in land_set]
    sea = [(k, (r, g, b)) for k, r, g, b, is_sea in rows if is_sea and k in sea_set]
    # sanity: every campaign region must be covered exactly once
    if len(land) != len(land_regions) or len(sea) != len(sea_regions):
        raise SystemExit('regions.xml join mismatch: land %d/%d, sea %d/%d'
                         % (len(land), len(land_regions), len(sea), len(sea_regions)))
    return land + sea


# ---------------------------------------------------------------------------
# CAIME algorithm ports
# ---------------------------------------------------------------------------

def flip_raw_data_vert(data, width):
    """Utility.FlipRawDataVert - reverse row order."""
    out = list(data)
    for i in range(0, len(data), width):
        out[i:i + width] = data[len(data) - width - i:len(data) - i]
    return out


def nearest_neighbour_bytes(indices, old_width, old_height, new_width, new_height):
    """CreateTgaImage resampling: NearestNeighbour() + (byte)int cast.

    projX = floor(x * sx), projY = floor(y * sy); pixel = input[projX + projY*oldWidth].
    The (byte) cast truncates mod 256, so RegionId -1 becomes 255.
    The x projection is identical for every output row, so it is computed once.
    """
    sx = old_width / new_width
    sy = old_height / new_height
    proj_x = [int((x * sx) // 1) for x in range(new_width)]  # Math.Floor for x >= 0

    row_cache = {}
    out = bytearray(new_width * new_height)
    pos = 0
    for y in range(new_height):
        proj_y = int((y * sy) // 1)
        if proj_y >= old_height:  # float spill guard (never hit with the Attila ratios)
            proj_y = old_height - 1
        row = row_cache.get(proj_y)
        if row is None:
            base = proj_y * old_width
            row = bytes((indices[base + px] if 0 <= px < old_width else 0) & 0xFF
                        for px in proj_x)
            row_cache[proj_y] = row
        out[pos:pos + new_width] = row
        pos += new_width
    return bytes(out)


def build_palette_bytes(colours):
    """256 BGR entries: region colour for i < count, opaque black (0,0,0) beyond."""
    pal = bytearray(768)
    for i, (_key, (r, g, b)) in enumerate(colours):
        if i >= 256:
            break
        pal[3 * i] = b
        pal[3 * i + 1] = g
        pal[3 * i + 2] = r
    return bytes(pal)  # entries beyond count stay 0,0,0


def write_tga(path, width, height, palette, pixels):
    """TGASharpLib byte layout for an 8bpp indexed image (retail layout, no ExtArea)."""
    header = struct.pack('<BBBHHBHHHHBB',
                         0,      # ID length
                         1,      # colour map type = present
                         1,      # image type = uncompressed colour-mapped
                         0,      # colour map first entry index
                         256,    # colour map length
                         24,     # colour map entry size (bits)
                         0, 0,   # x/y origin
                         width, height,
                         8,      # pixel depth
                         0x08)   # descriptor: BottomLeft origin + 8 attribute bits
    assert len(pixels) == width * height, (len(pixels), width, height)
    with open(path, 'wb') as fh:
        fh.write(header)
        fh.write(palette)
        fh.write(pixels)
        fh.write(TGA_FOOTER)


def export_lookup(map_hex_path, regions_xml_path, out_dir, name=None):
    """Port of LookupImageExporter.Export for the Attila (non-WH/3K) branch."""
    m = load_map(map_hex_path)
    if name is None:
        campaign_map = m.campaign  # e.g. 'main_attila_map'
        name = campaign_map[:-4] if campaign_map.endswith('_map') else campaign_map

    # CacheColours: RegionId per hex, then Utility.FlipRawDataVert
    region_indices = [m.decode(i)['region'] for i in range(m.capacity)]
    region_indices = [r if r < 256 else 255 for r in region_indices]   # the lookup image is 8 bit: regions above 255 share the last colour
    region_indices = flip_raw_data_vert(region_indices, m.width)

    colours = load_region_colours(regions_xml_path, m.land_regions, m.sea_regions)

    # (ushort)(RATIO * MapWidth) - float64 multiply, truncate
    lookup_w = int(LOOKUP_RATIO_WIDTH * m.width)
    lookup_h = int(LOOKUP_RATIO_HEIGHT * m.height)
    minimap_w = int(MINIMAP_RATIO_WIDTH * m.width)
    minimap_h = int(MINIMAP_RATIO_HEIGHT * m.height)

    os.makedirs(out_dir, exist_ok=True)
    results = []
    for fname, w, h in ((name + '_lookup.tga', lookup_w, lookup_h),
                        (name + '_lookup_minimap.tga', minimap_w, minimap_h)):
        # CreateTgaImage flips the (already flipped) data again: identity.
        indices = flip_raw_data_vert(region_indices, m.width)
        pixels = nearest_neighbour_bytes(indices, m.width, m.height, w, h)
        palette = build_palette_bytes(colours)
        path = os.path.join(out_dir, fname)
        write_tga(path, w, h, palette, pixels)
        results.append(path)
        print('wrote %s (%d x %d, %d bytes)' % (path, w, h, 18 + 768 + len(pixels) + 26))
    return results


# ---------------------------------------------------------------------------
# Comparison (gate 1)
# ---------------------------------------------------------------------------

def parse_tga(path):
    d = open(path, 'rb').read()
    if len(d) < 18:
        raise SystemExit('%s: too short' % path)
    (id_len, cmap_type, img_type, cmap_first, cmap_len, cmap_entry_bits,
     x0, y0, w, h, depth, desc) = struct.unpack_from('<BBBHHBHHHHBB', d, 0)
    off = 18 + id_len
    cmap = None
    if cmap_type == 1:
        esz = (cmap_entry_bits + 7) // 8
        cmap = d[off:off + cmap_len * esz]
        off += cmap_len * esz
    if img_type in (1, 2, 3):
        nbytes = (depth + 7) // 8
        pixels = d[off:off + w * h * nbytes]
    else:
        pixels = None  # RLE etc. not needed for corpus work
    footer = d[-26:] if d[-18:] == b'TRUEVISION-XFILE.' else None
    return {
        'size_bytes': len(d), 'sha256': hashlib.sha256(d).hexdigest(),
        'id_len': id_len, 'cmap_type': cmap_type, 'img_type': img_type,
        'cmap_first': cmap_first, 'cmap_len': cmap_len, 'cmap_entry_bits': cmap_entry_bits,
        'x0': x0, 'y0': y0, 'width': w, 'height': h, 'depth': depth, 'descriptor': desc,
        'cmap': cmap, 'pixels': pixels, 'footer': footer,
    }


def compare_tgas(candidate_path, reference_path):
    a = parse_tga(candidate_path)
    b = parse_tga(reference_path)
    report = {'candidate': candidate_path, 'reference': reference_path}

    report['bytes_equal'] = a['size_bytes'] == b['size_bytes'] and a['sha256'] == b['sha256']
    report['candidate_sha256'] = a['sha256']
    report['reference_sha256'] = b['sha256']
    report['candidate_size'] = a['size_bytes']
    report['reference_size'] = b['size_bytes']

    # first differing byte over the common prefix
    da, db = open(candidate_path, 'rb').read(), open(reference_path, 'rb').read()
    first = None
    for i in range(min(len(da), len(db))):
        if da[i] != db[i]:
            first = i
            break
    report['first_diff_offset'] = first

    # header field-by-field
    hdr_fields = ['id_len', 'cmap_type', 'img_type', 'cmap_first', 'cmap_len',
                  'cmap_entry_bits', 'x0', 'y0', 'width', 'height', 'depth', 'descriptor']
    report['header'] = {f: {'candidate': a[f], 'reference': b[f],
                            'equal': a[f] == b[f]} for f in hdr_fields}
    report['header_equal'] = all(v['equal'] for v in report['header'].values())
    report['footer_equal'] = a['footer'] == b['footer']

    # palette
    if a['cmap'] is not None and b['cmap'] is not None and a['cmap_entry_bits'] == b['cmap_entry_bits'] == 24:
        n = min(len(a['cmap']), len(b['cmap'])) // 3
        mismatches = [i for i in range(n)
                      if a['cmap'][3 * i:3 * i + 3] != b['cmap'][3 * i:3 * i + 3]]
        acols = {a['cmap'][3 * i:3 * i + 3] for i in range(n)}
        bcols = {b['cmap'][3 * i:3 * i + 3] for i in range(n)}
        report['palette'] = {
            'entries_compared': n,
            'entries_equal': n - len(mismatches),
            'entries_differing': len(mismatches),
            'first_mismatch_index': mismatches[0] if mismatches else None,
            'colour_multisets_equal': len(acols - bcols) == 0 and len(bcols - acols) == 0,
        }

    # pixels
    if a['pixels'] is not None and b['pixels'] is not None:
        pa, pb = a['pixels'], b['pixels']
        w, h = a['width'], a['height']
        assert (w, h) == (b['width'], b['height']), 'dimension mismatch'
        diffs = [i for i in range(w * h) if pa[i] != pb[i]]
        px = {'pixel_count': w * h, 'pixels_equal': w * h - len(diffs),
              'pixels_differing': len(diffs)}
        if diffs:
            i0 = diffs[0]
            px['first_diff_index'] = i0
            px['first_diff_xy'] = (i0 % w, i0 // w)
            px['first_diff_values'] = {'candidate': pa[i0], 'reference': pb[i0]}
        report['pixels'] = px

        # semantic RGB comparison: same *colour* per pixel through each own palette
        if a['cmap'] is not None and b['cmap'] is not None:
            def rgb(buf, i):
                return buf[3 * i:3 * i + 3]
            colour_diff = 0
            first_colour = None
            for i in range(w * h):
                ca, cb = rgb(a['cmap'], pa[i]), rgb(b['cmap'], pb[i])
                if ca != cb:
                    colour_diff += 1
                    if first_colour is None:
                        first_colour = (i % w, i // w, ca.hex(), cb.hex())
            report['semantic_rgb'] = {
                'pixels_equal_colour': w * h - colour_diff,
                'pixels_differing_colour': colour_diff,
                'colour_match_rate': '%.4f%%' % (100.0 * (w * h - colour_diff) / (w * h)),
                'first_diff': first_colour,
            }
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)

    ex = sub.add_parser('export', help='export lookup + lookup_minimap TGAs from map.hex')
    ex.add_argument('--map', required=True, help='path to map.hex (region layer source)')
    ex.add_argument('--regions-xml', required=True, help='path to db regions.xml (colours)')
    ex.add_argument('--out', required=True, help='output directory for the two .tga files')
    ex.add_argument('--name', default=None,
                    help='campaign name prefix (default: map campaign field minus trailing "_map")')

    cmp_ = sub.add_parser('compare', help='byte/field comparison of two TGA files')
    cmp_.add_argument('--candidate', required=True)
    cmp_.add_argument('--reference', required=True)
    cmp_.add_argument('--json', default=None, help='optional JSON output path')

    args = ap.parse_args()
    if args.cmd == 'export':
        export_lookup(args.map, args.regions_xml, args.out, args.name)
    else:
        rep = compare_tgas(args.candidate, args.reference)
        text = json.dumps(rep, indent=2, default=str)
        if args.json:
            os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
            with open(args.json, 'w') as fh:
                fh.write(text + '\n')
            print('wrote %s' % args.json)
        print(text)


if __name__ == '__main__':
    main()
