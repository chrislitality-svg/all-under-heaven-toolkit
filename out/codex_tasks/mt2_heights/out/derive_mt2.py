#!/usr/bin/env python3
"""Derive the MT2 candidate from its edited high-resolution height map."""
from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import struct
import subprocess
import sys

sys.dont_write_bytecode = True
from gate_misleading import BASE, OUT, ROOT, Campaign, Packs, base_paths, stock_paths, file_sha256, write_json
from mt_lib import encode_markers, encode_trees, norm
from terrain_mt2 import PIN, Terrain

import numpy as np
from PIL import Image
from scipy import ndimage as ndi
from pack import Pack

R6 = ROOT / "out/build/east_geo_r6"
sys.path[:0] = [str(R6 / "normals"), str(R6 / "tiles"),
                str(ROOT/"out/build/east_geo/w23/saveload/hlpfix")]
import chmf
import hlpesf
import normals as NM
import tiles as T

X_NAME = "zz_xiyu_x_east_v8.pack"
WEST_COLS = 940
TERRAIN = "terrain/campaigns/xiyu_attila_map/"
MAP = "campaign_maps/xiyu_attila_map/"
STARTPOS = "campaigns/main_attila/startpos.esf"
PACK_BASE = BASE / X_NAME
COPY_SIZE = 8 * 1024 * 1024


def pack_writer(original, output, replacements):
    """Replace selected members with files or bytes. Copy every other member verbatim."""
    entries = original.entries
    keys = {norm(e["name"]) for e in entries}
    if not set(replacements) <= keys or original.bitmask & 15 != 4:
        raise ValueError("Replacement name or pack type differs from the release map")
    index = bytearray()
    for entry in entries:
        value = replacements.get(norm(entry["name"]))
        length = entry["size"] if value is None else value.stat().st_size if isinstance(value, Path) else len(value)
        index.extend(struct.pack("<I", length))
        if original.have_ts:
            index.extend(struct.pack("<I", entry["ts"]))
        index.extend(entry["name"].encode("latin1") + b"\0")
    if len(index) != original.index_size:
        raise ValueError("Pack index layout differs from the release map")
    tmp = output.with_suffix(".pack.tmp")
    with tmp.open("wb") as dest:
        original.fh.seek(0)
        dest.write(original.fh.read(28))
        dest.write(index)
        for entry in entries:
            value = replacements.get(norm(entry["name"]))
            if value is not None and not isinstance(value, Path):
                dest.write(value)
                continue
            remaining = entry["size"]
            if isinstance(value, Path):
                remaining = value.stat().st_size
                source = value.open("rb")
            else:
                source = original.fh
                source.seek(entry["offset"])
            try:
                while remaining:
                    data = source.read(min(COPY_SIZE, remaining))
                    if not data:
                        raise EOFError(entry["name"])
                    dest.write(data)
                    remaining -= len(data)
            finally:
                if source is not original.fh:
                    source.close()
    tmp.replace(output)


def digest_member(pack, name):
    entry = pack.get(name)
    pack.fh.seek(entry["offset"])
    remaining = entry["size"]
    digest = sha256()
    while remaining:
        data = pack.fh.read(min(COPY_SIZE, remaining))
        if not data:
            raise EOFError(name)
        digest.update(data)
        remaining -= len(data)
    return digest.hexdigest()


def dds_header(packs, name):
    pack, entry = packs.entry(TERRAIN+name)
    pack.fh.seek(entry["offset"])
    return pack.fh.read(128)


def height_layers(campaign, new, changed, work):
    packs = campaign.packs
    values = np.asarray(new)
    h, w = new.shape
    high = work/"height.dds"
    with high.open("wb") as output:
        output.write(dds_header(packs, "lf_height_map.dds"))
        values.tofile(output)
    name = "lf_height_map_lq.dds"
    lq = packs.dds(TERRAIN+name)[1][0].copy()
    mask = changed.reshape(h//2, 2, w//2, 2).any((1, 3))
    r, c = np.nonzero(mask)
    summed = new[2*r, 2*c].astype("u4")
    for dy, dx in ((1, 0), (0, 1), (1, 1)):
        summed += new[2*r+dy, 2*c+dx]
    lq[r, c] = np.rint(summed/4).astype("u2")
    low = work/"height_lq.dds"
    with low.open("wb") as output:
        output.write(dds_header(packs, name))
        lq.tofile(output)
    data = work/"base.data"
    data.write_bytes(packs.read(TERRAIN+"lf_height_map.data"))
    header, _, plane, _ = chmf.read(str(data))
    values = new[::4, ::4]
    hh, ww = min(values.shape[0], header[3]), min(values.shape[1], header[2])
    down = changed[:hh*4:4, :ww*4:4]
    plane[:hh, :ww][down] = values[:hh,:ww][down]
    rederived = work/"new.data"
    chmf.write(str(rederived), plane, header[2], header[3])
    assert np.array_equal(chmf.read(str(rederived))[2][:hh, :ww][down], values[:hh, :ww][down])
    return {TERRAIN+"lf_height_map.dds": high, TERRAIN+name: low,
            TERRAIN+"lf_height_map.data": rederived}, {"lq_samples": int(r.size), "chmf_samples": int(down.sum())}


def touched_normals(mask, width, height, step):
    h, w = mask.shape
    bh, bw = (height+3)//4, (width+3)//4
    group = 4*step
    per_column = np.logical_or.reduceat(mask, np.arange(0, w, group), axis=1)
    per_block = np.logical_or.reduceat(per_column, np.arange(0, h, group), axis=0)
    return ndi.binary_dilation(per_block[:bh, :bw], iterations=1)


def normal_layer(campaign, new, changed, work):
    """Apply derive_any's old/new slope delta and keep untouched BC3 blocks byte-exact."""
    name = TERRAIN+"lf_normal.dds"
    base = campaign.packs.read(name)
    high = campaign.height()
    h, w = high.shape
    mips, = struct.unpack_from("<I", base, 28)
    dims = NM.level_sizes(w, h, mips)
    offsets = np.cumsum([128]+[NM.level_bytes(*size) for size in dims])
    assert offsets[-1] == len(base) and base[84:88] == b"DXT5"
    out = bytearray(base)
    modified = ndi.binary_dilation(changed, iterations=2)
    columns = np.flatnonzero(modified.any(0))
    start = max(0, (int(columns[0])-96)//8*8)
    stop = min(w, (int(columns[-1])+104)//8*8)
    blocks0 = np.frombuffer(base, "u1", offsets[1]-128, 128).reshape((h+3)//4, (w+3)//4, 16)
    vec = NM.decode_normals(blocks0[:, start//4:stop//4], stop-start, h)
    local_dirty = modified[:, start:stop]
    # Padded strips keep the gradient stencil continuous at work boundaries.
    for y in range(0, h, 256):
        select = local_dirty[y:y+256]
        if not select.any():
            continue
        taken = np.flatnonzero(select.any(0))
        inner = np.s_[y:min(y+256,h), int(taken[0]):int(taken[-1])+1]
        y0, y1 = max(0, y-12), min(h, y+256+12)
        x0, x1 = max(0, start+int(taken[0])-12), min(w, start+int(taken[-1])+13)
        ds = NM.height_slopes(new[y0:y1, x0:x1]) - NM.height_slopes(high[y0:y1, x0:x1])
        sl = np.s_[y-y0:y-y0+select.shape[0], start+taken[0]-x0:start+taken[-1]+1-x0]
        normal = vec[inner]
        old_slope = normal[:, :, :2]/np.maximum(normal[:, :, 2:3], 1e-3)
        normal[local_dirty[inner]] = NM.slopes_to_normals((old_slope+ds[sl]).astype("f4"))[local_dirty[inner]]

    counts = []
    buf = np.arange(4)
    for mip, (lw, lh) in enumerate(dims):
        by, bx = (lh+3)//4, (lw+3)//4
        lv = np.frombuffer(out, "u1", by*bx*16, offsets[mip]).reshape(by, bx, 16)
        if mip == 1:
            # Both axes halve exactly from mip 0. Inherit the untouched
            # western mip as context before deriving the smaller full mips.
            crop = NM.downsample_normals(vec, (stop-start)//2, lh)
            vec = NM.decode_normals(lv, lw, lh)
            vec[:, start//2:stop//2] = crop
            del crop
            start = 0
        elif mip > 1:
            vec = NM.downsample_normals(vec, lw, lh)
        touch = touched_normals(modified, lw, lh, 1 << mip)
        if touch.shape != (by, bx):
            raise ValueError(f"Missing normal blocks at mip {mip}")
        west = (WEST_COLS*8) >> mip
        touch[:, :max(start, west)//4] = False
        ry, cx = np.nonzero(touch)
        counts.append(int(ry.size))
        for i in range(0, ry.size, 16384):
            y = np.minimum(4*ry[i:i+16384, None, None]+buf[None, :, None], lh-1)
            x = np.minimum(4*cx[i:i+16384, None, None]-start+buf[None, None, :], vec.shape[1]-1)
            blocks = vec[y, x].transpose(1, 0, 2, 3).reshape(4, -1, 3)
            encoded = NM.bc3.encode_image(NM.normals_to_rgba(blocks))[0]
            lv[ry[i:i+16384], cx[i:i+16384]] = encoded
    target = work/"normal.dds"
    target.write_bytes(out)
    return target, counts


def camera_layer(campaign, work):
    name = MAP+"camera_heightmap.png"
    release_bytes = campaign.packs.read(name)
    with Packs(stock_paths()) as stock:
        original = stock.read("campaign_maps/main_attila_map/camera_heightmap.png")
    reference = work/"retail_camera.png"
    reference.write_bytes(original)
    command = R6/"w23/world/build_camera_heightmap_w22.py"
    old = work/"old_height.npy"
    np.save(old, campaign.height())
    for source, dest in ((old, work/"cam_old.png"), (work/"height.npy", work/"cam_new.png")):
        subprocess.run([sys.executable, command, reference, source, dest], check=True)
    # Use the established fit only where an edited height changes the camera
    # band, keeping the release's palette and any other manual edits.
    orig = Image.open(io.BytesIO(release_bytes))
    old = np.asarray(Image.open(work/"cam_old.png"))
    new = np.asarray(Image.open(work/"cam_new.png"))
    current = np.array(orig)
    assert current.shape == old.shape == new.shape
    changed = old != new
    output = work/"camera.png"
    if orig.mode == "P" and len(orig.getpalette()) <= 3:
        # The formal campaign uses a single black palette entry. Introducing
        # a multi-height camera constraint changes the installed zoom policy.
        output.write_bytes(release_bytes)
        print(f"CAMERA_RELEASE_FLAT retained; terrain fit changed {int(changed.sum())} samples", flush=True)
        return output, 0
    current[changed] = new[changed]
    result = Image.fromarray(current, mode=orig.mode)
    if orig.mode == "P":
        result.putpalette(orig.getpalette())
    result.save(output)
    return output, int(changed.sum())


def tile_layer(terrain, hq, changed, work):
    z = np.load(work/"peaks.npz")
    rec = terrain.records.copy()
    r, c = T.rc(rec)
    cells = changed.reshape(hq.shape[0]//4, 4, hq.shape[1]//4, 4).any(axis=(1, 3))
    cells = ndi.binary_dilation(cells, iterations=3)
    area = np.pad(cells.astype("i4"), ((1, 0), (1, 0))).cumsum(0, dtype="i4").cumsum(1, dtype="i4")
    rr, cc = np.minimum(r+terrain.k, cells.shape[0]), np.minimum(c+terrain.k, cells.shape[1])
    r = np.minimum(r, cells.shape[0])
    c = np.minimum(c, cells.shape[1])
    touched = area[rr,cc] - area[r,cc] - area[rr,c] + area[r,c] > 0
    touched[z["remove"]] = False
    i = np.flatnonzero(touched)
    sizes = terrain.k[i]
    p, q = T.record_heights(hq, r[i], c[i], sizes)
    rec["hmin"][i] = np.minimum(rec["hmin"][i], p)
    rec["hmax"][i] = np.maximum(rec["hmax"][i], q)
    add = z["add"].copy()
    ra, ca = T.rc(add)
    ka = [mt0_size(terrain.names[index]) for index in add["s"]]
    if add.size:
        add["hmin"], add["hmax"] = T.record_heights(hq, ra, ca, np.asarray(ka))
    kept = np.ones(rec.size, dtype=bool)
    kept[z["remove"]] = False
    combined = np.concatenate((rec[kept], add))
    old = terrain.campaign.packs.read(TERRAIN+"terrain.tile_list")
    header = bytearray(old[:len(old)-terrain.records.nbytes])
    struct.pack_into("<I", header, 4, len(combined))
    report = {"affected_existing_records": int(i.size), "rock_added": int(add.size), "rock_removed": int((~kept).sum())}
    return bytes(header) + combined.tobytes(), report


def mt0_size(name):
    from terrain_mt2 import mt0, tile_shape
    return mt0.FITTED.get(name) or max(tile_shape(name))


def tree_layer(campaign, old, new):
    header, models = campaign.trees()
    _, x0, z0, x1, z1 = struct.unpack("<I4f", header)
    h, w = old.shape
    sampled = []
    fit_h, fit_y = [], []
    for name, records in models:
        px = np.clip(((records["x"]-x0)/(x1-x0)*w).astype(int), 0, w-1)
        py = np.clip(((1-(records["z"]-z0)/(z1-z0))*h).astype(int), 0, h-1)
        before, after = old[py, px], new[py, px]
        west = px < 1016*8
        fit_h.append(before[west])
        fit_y.append(records["y"][west])
        sampled.append((name, records, before, after))
    a, b = np.polyfit(np.concatenate(fit_h), np.concatenate(fit_y), 1)
    raised = 0
    result = []
    for name, records, before, after in sampled:
        adjust = before != after
        frozen = records.copy()
        frozen["y"][adjust] = a*after[adjust] + b
        assert np.allclose(frozen["y"][adjust], a*after[adjust]+b, atol=2e-6)
        raised += int(adjust.sum())
        result.append((name, frozen))
    return encode_trees(header, result), {"fitted_slope": float(a), "offset": float(b), "regrounded": raised}


def marker_layer(campaign, old, new, *, particle):
    header, records, models = campaign.markers(particle=particle)
    adjusted = records.copy()
    mats = adjusted["m"]
    x, z = mats[:, 3, 0].astype("f8"), mats[:, 3, 2].astype("f8")
    iy = np.clip(((1760.94-z*2.99511)*4).astype(int), 0, new.shape[0]-1)
    ix = np.clip((x*2.99487*4).astype(int), 0, new.shape[1]-1)
    a = .00014161
    old_ground = old[iy, ix]*a - .4987
    new_ground = new[iy, ix]*a - .4987
    moved = old_ground != new_ground
    name_at = np.empty(len(mats), dtype=object)
    for _, name, idx in models:
        name_at[idx] = name.lower()
    walls = np.array(["xiyu_gw" in n for n in name_at])
    if (walls & moved).any():
        raise ValueError("Protected Great Wall sampling changed")
    before = mats[:, 3, 1].copy()
    mats[moved, 3, 1] += (new_ground-old_ground)[moved]
    snap = Counter()
    if not particle:
        plain = ("prop/fallen_leaves", "fauna/campaign_deer", "fauna/campaign_fox", "fauna/campaign_boar",
                 "fauna/campaign_elephant", "dirt_rubble/", "grouped rocks")
        west = ix < 1016*8
        for pattern in plain:
            family = np.array([pattern in n for n in name_at])
            offsets = before[family & west] - old_ground[family & west]
            centre = float(np.median(offsets)) if offsets.size else 0.
            changed = family & moved & (np.abs(mats[:, 3, 1]-new_ground-centre) > .25)
            mats[changed, 3, 1] = new_ground[changed]+centre
            snap[pattern] = int(changed.sum())
    assert adjusted[~moved].tobytes() == records[~moved].tobytes()
    return encode_markers(header, adjusted, models), {"moved": int(moved.sum()), "snap_by_family": snap,
                                                       "wall_unchanged": int(walls.sum())}


def hlp_layer(campaign, work):
    # The project HLP has graph nodes and costs based on the fixed movement
    # grid. Re-serialize its region records from the identical startpos graph,
    # retaining the map's own inter-region distance tail.
    name = MAP+"hlp_data.esf"
    raw = campaign.packs.read(name)
    sp = campaign.packs.read(STARTPOS)
    temporary = work/"hlp"
    temporary.mkdir(exist_ok=True)
    _, _, inner, _, _, _ = hlpesf.startpos_inner(sp, str(temporary))
    _, _, sb, _, sl = hlpesf.hlp_body(inner, str(temporary))
    mb, _, ml = hlpesf.map_hlp_body(raw, str(temporary))
    i = hlpesf.regions_end([leaf.value for leaf in sl])
    j = hlpesf.regions_end([leaf.value for leaf in ml])
    if hlpesf.regions_view([leaf.value for leaf in sl]) != hlpesf.regions_view([leaf.value for leaf in ml]):
        raise ValueError("Release HLP graph differs from startpos")
    serial = inner[sb:sl[i].offset]
    if serial != raw[mb:ml[j].offset]:
        # Each ESF chooses its own leaf encodings. Reuse the map's encodings
        # when both decoded graphs are identical, keeping startpos fixed.
        serial = b"".join(raw[a.offset:b.offset] for a,b in zip(ml[:j], ml[1:j+1]))
    rebuilt = raw[:mb]+serial+raw[ml[j].offset:]
    assert rebuilt == raw
    return name, rebuilt


def derive(work, destination):
    if file_sha256(PACK_BASE) != PIN:
        raise ValueError("The release map does not match the pinned input")
    with Packs(base_paths()) as ps:
        ca = Campaign(ps, "xiyu_attila_map")
        old = ca.height()
        new = np.load(work/"height.npy", mmap_mode="r")
        assert new.dtype == old.dtype and new.shape == old.shape
        changed = new != old
        assert changed.any() and not changed[:, :WEST_COLS*8].any()
        parts, result = height_layers(ca, new, changed, work)
        result["height_pixels"] = int(changed.sum())
        print("HEIGHT_LAYERS", result, flush=True)
        path, counts = normal_layer(ca, new, changed, work)
        parts[TERRAIN+"lf_normal.dds"] = path
        result["normal_bc3_blocks"] = counts
        print("NORMAL_LAYERS", counts, flush=True)
        camera, result["camera_pixels"] = camera_layer(ca, work)
        parts[MAP+"camera_heightmap.png"] = camera
        parts[TERRAIN+"terrain.tile_list"], result["tiles"] = tile_layer(Terrain(ca), new, changed, work)
        print("TILE_RANGES", result["tiles"], flush=True)
        parts[MAP+"display/trees/trees.campaign_tree_list"], result["trees"] = tree_layer(ca, old, new)
        for particle in (False, True):
            name = "particle_emitter_marker" if particle else "prop_marker"
            parts[TERRAIN+name+".markers"], result[name] = marker_layer(ca, old, new, particle=particle)
        hlp_name, parts_hlp = hlp_layer(ca, work)
        parts[hlp_name] = parts_hlp
        result["hlp"] = "reconstructed_byte_identical"
        destination.parent.mkdir(parents=True, exist_ok=True)
        xpack, _ = ps.entry(TERRAIN+"lf_height_map.dds")
        pack_writer(xpack, destination, {norm(k): v for k, v in parts.items()})
        check = Pack(destination)
        with check.fh:
            assert check.coherent and [e["name"] for e in xpack.entries] == [e["name"] for e in check.entries]
            diff = [e["name"] for e in xpack.entries if digest_member(xpack, e["name"]) != digest_member(check, e["name"])]
        assert {norm(k) for k in diff} <= {norm(k) for k in parts}
        for filename in ("map_data.esf", "pathfinding.ppd"):
            assert norm(MAP+filename) not in {norm(k) for k in diff}
        assert norm(STARTPOS) not in {norm(k) for k in diff}
        result["changed_members"] = diff
        result["candidate_sha256"] = file_sha256(destination)
        write_json(work/"derive_report.json", result)
        print("DERIVE_MT2_OK", json.dumps(result), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not args.work.resolve().is_relative_to(OUT) or not args.output.resolve().is_relative_to(OUT):
        parser.error("Use task-owned working and output paths")
    derive(args.work, args.output)
