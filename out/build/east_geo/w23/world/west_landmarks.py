"""Check retail campaign placements in the expanded Attila map."""

from collections import Counter
from contextlib import contextmanager
import math
from pathlib import Path
import sys

import numpy as np

EAST = Path(__file__).resolve().parents[2]
ROOT = EAST.parents[2]
sys.path[:0] = [str(p) for p in (
    EAST / 'w23', EAST / 'w21/detail', ROOT / 'tools', ROOT / 'pytools',
)]
from dims import DY, H, H0, KX, N, W
import markers
from pack import Pack
from shift_db import T_AQU, aqu_offsets, shift_aqu
from t1_mapdata import MapDataModel, RNode, parse_esf

GAME_DATA = Path.home() / (
    'Library/Application Support/Steam/steamapps/common/Total War Attila/'
    'TotalWarAttilaData/data'
)
RETAIL_MAP = 'main_attila_map'
MOD_MAP = 'xiyu_attila_map'
MARKER_KX = 2.99487
MARKER_KZ = 2.99511
MARKERS = {
    'prop_marker.markers': (markers.HEAD, markers.RT),
    'particle_emitter_marker.markers': (markers.HEAD_E, markers.RT_E),
}
DISPLAY = ('campaign_display_emitter_marker.markers',
           'campaign_display_model_marker.markers',
           'campaign_display_overlay_marker.markers',
           'campaign_prop_marker.markers')
MAP_DATA = r'campaign_maps\{}\map_data.esf'
STARTPOS = r'campaigns\main_attila\startpos.esf'
FIELDS = ('file', 'kind', 'key', 'record', 'status', 'frame',
          'retail', 'expected', 'actual')


def terrain_marker(map_name, leaf):
    return f'terrain\\campaigns\\{map_name}\\{leaf}'


def read(pack, path):
    entry = pack.get(path)
    if entry is None:
        raise ValueError(f'{pack.path}: missing {path}')
    return pack.read(entry)


@contextmanager
def open_pack(path):
    pack = Pack(path)
    try:
        if not pack.coherent:
            raise ValueError(f'{path}: invalid pack length')
        yield pack
    finally:
        pack.fh.close()


def marker_data(data, leaf):
    header, records, models = markers.decode(data, *MARKERS[leaf])
    names = [None] * len(records)
    for flag, name, indices in models:
        for index in indices:
            if index >= len(records) or names[index] is not None:
                raise ValueError(f'{leaf}: invalid model reference {index}')
            names[index] = flag, name.replace('\\', '/').lower()
    if any(name is None for name in names):
        raise ValueError(f'{leaf}: missing model reference')
    if not np.isfinite(records['m']).all():
        raise ValueError(f'{leaf}: non-finite matrix')
    return header, records, names


def project_markers(records, added_rows):
    expected = records.copy()
    expected['m'][:, 3, 2] += np.float32(2 * added_rows / MARKER_KZ)
    return expected


def marker_build_rows(map_data):
    """The props layer and the final map must use the same hex geometry."""
    world = MapDataModel(parse_esf(map_data))
    if (world.w, world.h) != (W, H):
        raise ValueError(f'props map_data geometry {world.w}x{world.h} != {W}x{H}')
    return world.h - H0


def check_marker_prefix(leaf, retail, payload, added_rows):
    """Verify the written retail records, including their model associations."""
    head, source, names = marker_data(retail, leaf)
    actual_head, actual, actual_names = marker_data(payload, leaf)
    count = len(source)
    if head != actual_head or actual_names[:count] != names:
        raise ValueError(f'{leaf}: written retail header or model references changed')
    if actual[:count].tobytes() != project_markers(source, added_rows).tobytes():
        raise ValueError(f'{leaf}: written retail matrices do not match the {added_rows}-row projection')
    return count


def restore_legacy_markers(leaf, retail, payload):
    """Replace the old probe projection with the current map projection."""
    head, source, names = marker_data(retail, leaf)
    actual_head, actual, actual_names = marker_data(payload, leaf)
    count = len(source)
    if head != actual_head or actual_names[:count] != names:
        raise ValueError(f'{leaf}: unrecognized retail prefix or model references')
    prefix = actual[:count].tobytes()
    projected = project_markers(source, N).tobytes()
    if prefix == projected:
        return payload
    if prefix != project_markers(source, 192).tobytes():
        raise ValueError(f'{leaf}: retail prefix does not match the legacy 192-row projection')
    offset = len(head) + 4
    return payload[:offset] + projected + payload[offset + len(projected):]


def xyz(record):
    return tuple(float(v) for v in record['m'][3, :3])


def marker_kind(leaf, name):
    if leaf == 'particle_emitter_marker.markers':
        return 'emitter'
    if '/wonders/' in name:
        return 'wonder'
    if '/settlements/' in name:
        return 'settlement_prop'
    return 'scenery'


def compare_markers(leaf, retail, target, seam, add):
    head, source, source_names = marker_data(retail, leaf)
    actual_head, actual, actual_names = marker_data(target, leaf)
    if head != actual_head:
        add(leaf, 'marker', '', '', 'header_changed', '', '', '', '')
    expected = project_markers(source, N)
    west = 2 * seam / MARKER_KX
    left = {i: (source_names[i], row.tobytes()) for i, row in enumerate(expected)
            if row['m'][3, 0] < west}
    right = {i: (actual_names[i], row.tobytes()) for i, row in enumerate(actual)
             if row['m'][3, 0] < west}
    if Counter(left.values()) == Counter(right.values()):
        return len(left), len(right)

    # Cancel exact matches first, even if the marker repository reordered them.
    for index in left.keys() & right.keys():
        if left[index] == right[index]:
            del left[index], right[index]
    matches = Counter(left.values()) & Counter(right.values())
    for values in (left, right):
        common = matches.copy()
        for index, key in list(values.items()):
            if common[key]:
                del values[index]
                common[key] -= 1
    for index, (model, _) in left.items():
        paired = index in right and right[index][0] == model
        name = model[1]
        add(leaf, marker_kind(leaf, name), name, index,
            'changed' if paired else 'missing', 'marker_xyz',
            xyz(source[index]), xyz(expected[index]), xyz(actual[index]) if paired else '')
        if paired:
            del right[index]
    for index, (model, _) in right.items():
        name = model[1]
        add(leaf, marker_kind(leaf, name), name, index, 'extra', 'marker_xyz',
            '', '', xyz(actual[index]))
    return (int(np.count_nonzero(source['m'][:, 3, 0] < west)),
            int(np.count_nonzero(actual['m'][:, 3, 0] < west)))


def settlement_cells(node, delta=0, path=''):
    """Read the slot and port anchors, footprints, and the sprawl bitmap."""
    for index, (_, kids) in enumerate(node.groups):
        key = f'{path}/{node.name}[{index}]'
        if kids and isinstance(kids[0], RNode):
            for kid in kids:
                yield from settlement_cells(kid, delta, key)
        else:
            values = tuple(kid.value for kid in kids)
            if node.name == 'LOGICAL_POSITION_BIT_ARRAY':
                x0, y0, x1, y1, stride, bitmap = values
                yield key, (x0, y0 + delta, x1, y1 + delta, stride, bitmap.hex())
            else:
                x, y = values
                yield key, (x, y + delta)


def settlement_data(payload, shape):
    model = MapDataModel(parse_esf(payload))
    if (model.w, model.h) != shape:
        raise ValueError(f'map_data geometry {(model.w, model.h)} != {shape}')
    regions = {}
    for region in model.region_records():
        fields = region.kids()
        if fields[15].value:
            regions[fields[0].value] = fields[16]
    towns = {key.value: coord.value for _, (key, coord) in model.region_keys.groups}
    if regions.keys() != towns.keys():
        raise ValueError('map_data REGION_KEYS and SETTLEMENT_INFO disagree')
    return regions, towns


def compare_settlements(retail, target, seam, add):
    base, base_towns = settlement_data(retail, (1016, H0))
    current, current_towns = settlement_data(target, (W, H))
    west = [key for key, (x, _) in base_towns.items() if x < seam * KX]
    points = 0
    for key in west:
        x, y = base_towns[key]
        expected_world = x, y + DY
        actual_world = current_towns.get(key)
        if (actual_world is None or actual_world[0] != x
                or not math.isclose(actual_world[1], expected_world[1], rel_tol=0, abs_tol=1e-4)):
            add('map_data.esf', 'town_anchor', key, 'REGION_KEYS',
                'changed' if actual_world else 'missing', 'map_world_xy',
                (x, y), expected_world, actual_world or '')
        old = dict(settlement_cells(base[key]))
        expected = dict(settlement_cells(base[key], N))
        actual = dict(settlement_cells(current[key])) if key in current else {}
        points += len(expected)
        for name in sorted(expected.keys() | actual.keys()):
            if expected.get(name) != actual.get(name):
                status = 'changed' if name in expected and name in actual else (
                    'missing' if name in expected else 'extra')
                add('map_data.esf', 'settlement_slot', key, name, status, 'hex_xy',
                    old.get(name, ''), expected.get(name, ''), actual.get(name, ''))
    return len(west), points


def compare_aqueducts(retail, actual, add):
    expected, _ = shift_aqu(retail, DY)
    source_rows = aqu_offsets(retail)
    if expected == actual:
        return len(source_rows)
    expected_rows = aqu_offsets(expected)
    actual_rows = aqu_offsets(actual)
    for i in range(max(len(source_rows), len(actual_rows))):
        source = source_rows[i][1:] if i < len(source_rows) else ()
        want = expected_rows[i][1:] if i < len(expected_rows) else ()
        got = actual_rows[i][1:] if i < len(actual_rows) else ()
        if want != got:
            add(T_AQU, 'aqueduct', (want or got)[2], i,
                'changed' if want and got else ('missing' if want else 'extra'),
                'map_world_xy', source[:2], want[:2], got[:2])
    return len(source_rows)


def compare(folder, seam=940, game_data=GAME_DATA):
    """Return per-placement differences and the number of records checked."""
    differences = []
    def add(*row):
        differences.append(dict(zip(FIELDS, row)))

    draws = {terrain_marker(MOD_MAP, name) for name in MARKERS}
    slots = MAP_DATA.format(MOD_MAP)
    display = {f'campaign_maps\\{MOD_MAP}\\display\\{name}': name for name in DISPLAY}
    wanted = draws | {slots, T_AQU} | set(display)
    payloads = {}
    for path in sorted(folder.glob('*.pack')):
        with open_pack(path) as pack:
            for entry in pack.entries:
                key = entry['name'].lower()
                if key in wanted:
                    if key in payloads:
                        raise ValueError(f'duplicate placement entry {key}')
                    payloads[key] = pack.read(entry)
    if wanted != payloads.keys():
        raise ValueError(f'missing placement entries {sorted(wanted - payloads.keys())}')

    counts = {}
    with open_pack(game_data / 'terrain.pack') as retail:
        for leaf in MARKERS:
            counts[leaf] = compare_markers(leaf, read(retail, terrain_marker(RETAIL_MAP, leaf)),
                                           payloads[terrain_marker(MOD_MAP, leaf)], seam, add)
    with open_pack(game_data / 'data.pack') as retail:
        for path, leaf in display.items():
            if read(retail, path.replace(MOD_MAP, RETAIL_MAP)) != payloads[path]:
                add(leaf, 'campaign_display', '', '', 'changed', 'retail_bytes', '', '', '')
        counts['campaign_display_files'] = len(display)
        counts['towns_and_slot_rows'] = compare_settlements(
            read(retail, MAP_DATA.format(RETAIL_MAP)), payloads[slots], seam, add)
        counts['aqueduct_rows'] = compare_aqueducts(read(retail, T_AQU), payloads[T_AQU], add)
    return differences, counts
