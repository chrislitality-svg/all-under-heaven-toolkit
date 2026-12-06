"""Identify visible line pixels from guided transects, retaining uncertainty flags."""
import csv
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage as ndi

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
CAPS = ROOT / "out/build/east_geo_r6/w21/caps"
FIELDS = ("width_px", "road_luminance", "road_saturation", "ground_luminance",
          "ground_saturation", "road_ground_ratio")
LUMA = np.array([.2126, .7152, .0722])
WORST = {"bailan", "guzang", "tianshan_cut", "ford_changan", "yalong", "tangmao"}


def traces():
    result = {}
    for line in (HERE / "traces.txt").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        key, points = line.split(":")
        result[tuple(key.split())] = [
            np.array([[int(v) for v in pair.split(",")] for pair in path.split()]) * 2.5
            for path in points.split(";") if path.strip()]
    return result


def frame(spot, view, side):
    return CAPS / f"m8d_roadart1_{spot}_{view}_h0_{side}.png"


def color_fields(im):
    rgb = np.asarray(im, dtype=np.float32) / 255
    lin = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)
    return lin @ LUMA, (rgb.max(axis=-1)-rgb.min(axis=-1)) / np.maximum(.001, rgb.max(axis=-1))


def detect(lum, sat, paths, label):
    silhouette = np.zeros(lum.shape, bool)
    widths = []
    accepted = 0
    offset = np.arange(-23, 23.01, .25)
    search = 10 if label == "broad" else 8
    for path in paths:
        delta = np.diff(path, axis=0)
        lengths = np.linalg.norm(delta, axis=1)
        cumulative = np.r_[0, lengths.cumsum()]
        for t in np.arange(1, cumulative[-1], 1.5):
            xy = np.array([np.interp(t, cumulative, path[:, k]) for k in (0, 1)])
            tangent = np.array([np.interp(t+2, cumulative, path[:, k]) -
                                np.interp(t-2, cumulative, path[:, k]) for k in (0, 1)])
            normal = np.array([-tangent[1], tangent[0]]) / np.linalg.norm(tangent)
            pixel = xy[:, None] + normal[:, None] * offset
            if (pixel < 0).any() or (pixel[0] >= lum.shape[1]-1).any() or (pixel[1] >= lum.shape[0]-1).any():
                continue
            profile = ndi.map_coordinates(lum, pixel[::-1], order=1)
            colors = ndi.map_coordinates(sat, pixel[::-1], order=1)
            # Compare each trial center with local shoulders and penalize distant finds.
            bg = np.minimum(ndi.uniform_filter1d(profile, 13, origin=6),
                            ndi.uniform_filter1d(profile, 13, origin=-6))
            crest = profile - bg - np.abs(offset)*.003
            crest[np.abs(offset) > search] = -np.inf
            peak = int(crest.argmax())
            if label != "highlight" and colors[peak] > (.49 if label == "broad" else .74):
                continue
            shoulder = np.median(np.r_[profile[max(0, peak-68):max(0, peak-39)],
                                      profile[min(len(profile), peak+40):min(len(profile), peak+69)]])
            if profile[peak] - shoulder < (.063 if label == "broad" else .018):
                continue
            cutoff = shoulder + .5*(profile[peak]-shoulder)
            lo = hi = peak
            while lo > 0 and profile[lo-1] >= cutoff:
                lo -= 1
            while hi < len(offset)-1 and profile[hi+1] >= cutoff:
                hi += 1
            width = offset[hi] - offset[lo] + .25
            if not (.5 <= width <= (22 if label in {"broad", "highlight"} else 8)):
                continue
            widths.append(width)
            accepted += 1
            xp, yp = pixel[:, lo:hi+1].round().astype(int)
            silhouette[yp, xp] = True
    return silhouette, widths, accepted


def mark_crop(path, im, masks):
    combined = np.any([m for m, _, _ in masks.values()], axis=0) if masks else np.zeros((720, 1280), bool)
    ys, xs = np.nonzero(combined)
    box = (max(0, xs.min()-43), max(0, ys.min()-43),
           min(im.width, xs.max()+44), min(im.height, ys.max()+44)) if len(xs) else (0, 0, *im.size)
    show = np.array(im, dtype=np.float32)
    colors = {"road": (26, 240, 183), "broad": (255, 100, 211), "highlight": (255, 151, 55)}
    for label, (mask, ring, _) in masks.items():
        show[ring] = .73*show[ring] + .27*np.array([72, 135, 255])
        show[mask] = .29*show[mask] + .71*np.array(colors[label])
    a, b = im.crop(box), Image.fromarray(show.astype("u1")).crop(box)
    card = Image.new("RGB", (2*a.width+8, a.height+36), (25, 26, 28))
    card.paste(a, (0, 36))
    card.paste(b, (a.width+8, 36))
    ink = ImageDraw.Draw(card)
    ink.text((6, 9), f"{path.stem} | source at {box[0]},{box[1]}", font=ImageFont.load_default(size=13))
    ink.text((a.width+14, 9), "Mint: track   Pink: broad line   Orange: highlight   Blue: 6-12 px ring",
             font=ImageFont.load_default(size=12))
    card.save(path)


def run():
    all_traces = traces()
    expected = {
        (spot, view, side)
        for line in (CAPS.parents[1] / "w23/map11/roads/pairs_roads.txt").read_text().splitlines()
        if line and not line.startswith("#")
        for spot, view, *_ in [line.split()]
        for side in ("ours", "van")
    }
    assert {k[:3] for k in all_traces} == expected, "A capture is missing a trace or an unresolved marker"
    rows = []
    crops = HERE / "crops"
    crops.mkdir(exist_ok=True)
    for spot, view, side in sorted({k[:3] for k in all_traces}):
        im = Image.open(frame(spot, view, side)).convert("RGB")
        assert im.size == (1280, 720)
        lum, sat = color_fields(im)
        results = {}
        for (*key, label), paths in all_traces.items():
            if key == [spot, view, side] and paths:
                results[label] = detect(lum, sat, paths, label)
        any_line = np.any([q[0] for q in results.values()], axis=0) if results else np.zeros(lum.shape, bool)
        masks = {}
        for label, (mask, widths, n) in results.items():
            dist = ndi.distance_transform_edt(~mask)
            ring = (dist >= 6) & (dist <= 12)
            ring &= ~any_line
            masks[label] = mask, ring, widths
            if not n:
                continue
            values = [np.median(widths), lum[mask].mean(), sat[mask].mean(), lum[ring].mean(), sat[ring].mean(),
                      lum[mask].mean()/lum[ring].mean()]
            rows.append(dict(spot=spot, view=view, side=side, feature=label, profiles=n,
                             line_pixels=int(mask.sum()), ring_pixels=int(ring.sum()),
                             center_y_px=float(np.median(np.nonzero(mask)[0])),
                             **{k: round(float(v), 6) for k, v in zip(FIELDS, values)}))
        if not any(r['spot']==spot and r['view']==view and r['side']==side and r['feature']=='road' for r in rows):
            rows.append(dict(spot=spot, view=view, side=side, feature="road_unresolved", profiles=0,
                             line_pixels=0, ring_pixels=0))
        mark_crop(crops / f"{spot}_{view}_{side}.png", im, masks)
    vanilla = [r for r in rows if (r["side"], r["view"], r["feature"]) == ("van", "c", "road")]
    # Several rows share the same vanilla site at the same camera and identical traces.
    lookup = {}
    for r in vanilla:
        key = tuple(tuple(p.flatten()) for p in all_traces[r["spot"], r["view"], r["side"], "road"])
        lookup.setdefault(key, r)
    for label, selection in (("all_close_vanilla", list(lookup.values())),
                             ("worst_pair_vanilla", [r for r in vanilla if r["spot"] in WORST])):
        for quantile in (50, 90):
            rows.append(dict(spot=label, view="c", side="van", feature=f"p{quantile}", profiles=len(selection),
                             **{k: round(float(np.percentile([r[k] for r in selection], quantile)), 6)
                                for k in FIELDS}))
    with (HERE / "measure.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["spot", "view", "side", "feature", "profiles", "line_pixels", "ring_pixels",
                                             "center_y_px", *FIELDS])
        w.writeheader()
        w.writerows(rows)


    control = []
    for row in rows:
        if row["view"] != "c" or row["side"] != "ours" or row["spot"] not in WORST:
            continue
        if row["feature"] not in {"road", "road_unresolved", "broad"}:
            continue
        # The installed payload is byte-identical, so every coverage and color term
        # cancels in the paired forecast. Preserve missing observations.
        control.append({k: row.get(k, "") for k in ("spot", "feature", *FIELDS)} |
                       {"model": "byte-identical control", "delta_width_px": 0, "delta_luminance": 0})
    with (HERE / "prediction.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(control[0]))
        w.writeheader()
        w.writerows(control)


if __name__ == "__main__":
    run()
