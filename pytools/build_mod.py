#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_mod.py — 西域纪元 one-button assembly orchestrator.

Chains the completed format tools into a staged pipeline with per-stage
validation.  Every stage: run -> validate -> record in manifest.  Any FAIL
aborts with a clear error (unless --keep-going); PENDING stages are
implemented but held back and never abort the run.

Stages
------
  S0  inputs check        v2 map.hex sha, db drafts presence, loc inputs,
                          startpos source, vanilla corpus integrity, tools
  S1  map_data            T1 widen vanilla map_data.esf to 1168 (T1.5),
                          then computed add-region x23 from the v2 hex
                          (`--hex-map` adjacency/painting source)
                          -> held PENDING by default (--pending); also
                          self-marks PENDING-SKIP under --full when the
                          `widen` subcommand is missing from t1_mapdata.py
  S2  regenerate          from the v2 hex: hexbuild validate,
                          pathfinding.ppd (T2 generate), borders.pbd +
                          trade_routes.ptd (T3), lookup TGAs (T4 export),
                          dynamic_resources.esf extend, hlp_data.esf
                          renumber --sea-shift 23 --new-land 23
  S3  pack assembly       via tools/rpfm_mcp.py driver (subprocess):
                          map bundle + db tables (whole-table semantics:
                          vanilla skeleton copied from game files + draft
                          rows appended, drafts authored in vanilla column
                          order) + loc (loc_build units output) + startpos
                          (m1 flow pack)
                          -> held PENDING by default; under --full it
                          preflights rpfm_server (raw tools/list), resolves
                          pack tool names, and self-marks PENDING when the
                          server is down or S1 output is missing
  S4  manifest            manifest.json + sha256 of every artifact under
                          the build dir

Usage
-----
  python3 pytools/build_mod.py                            # S0,S2,S4 real; S1/S3 PENDING
  python3 pytools/build_mod.py --out out/build/dryrun_s2  # named build dir
  python3 pytools/build_mod.py --stages s0,s2,s4          # subset
  python3 pytools/build_mod.py --full                     # attempt S1/S3 for real
                                                          # (auto-PENDING still applies
                                                          #  if prereqs are missing)

Config: optional JSON at out/build/build_config.json overrides any path (see
DEFAULT_CONFIG).  Default campaign_map_dir=main_attila_map per DRAFT_REPORT
B-2 ruling (the att_ca_map standalone map key was reversed; the mod overrides
the vanilla map bundle in place).
"""
import argparse
import csv
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))          # .../attila-map/pytools
ROOT = os.path.dirname(HERE)                               # .../attila-map
WS = os.path.dirname(ROOT)                                 # .../default-workspace
PY = sys.executable or "python3"

# ------------------------------------------------------------------ config
DEFAULT_CONFIG = {
    # B-2 ruling (40_db_drafts/DRAFT_REPORT.md): reuse vanilla map key.
    # "att_ca_map" was the pre-B-2 standalone key — reversed.  Flip here (or
    # in out/build/build_config.json) if that decision is ever re-made.
    "campaign_map_dir": "main_attila_map",
    "mod_name": "xiyu_jiyuan",

    # map
    "v2_hex": os.path.join(ROOT, "out", "gate1", "hexbuild",
                           "main_attila_map_1168_v2.hex"),
    "v1_hex": os.path.join(ROOT, "out", "gate1", "hexbuild",
                           "main_attila_map_1168.hex"),
    "resize_hex": os.path.join(ROOT, "out", "gate1", "hexbuild",
                               "main_attila_map_1168_resize.hex"),
    "template_hex": os.path.join(ROOT, "s0", "template_map.hex"),
    "v2_hex_sha256": "90f248bf755d9718791319cba0d2f3d52e897bbffd01dba6466156f14eda447d",
    # gate1/hexbuild/hexbuild_v2_report.md §一 (full digest re-verified on disk)
    "target_width": 1168,       # v2 hex measured: 1168 x 720
    "map_height": 720,
    "vanilla_hex_width": 1016,  # s0/template_map.hex measured

    # design inputs
    "regions_csv": os.path.join(WS, "attila_ca_design", "30_regions", "regions.csv"),
    "provinces_csv": os.path.join(WS, "attila_ca_design", "30_regions", "provinces.csv"),
    "adjacency_csv": os.path.join(WS, "attila_ca_design", "30_regions",
                                  "adjacency_check.csv"),
    "map_pilot_dir": os.path.join(WS, "attila_ca_design", "90_map_pilot"),
    "db_drafts_dir": os.path.join(WS, "attila_ca_design", "40_db_drafts"),

    # loc (60_text) — loc_build units inputs
    "loc_tsv": os.path.join(WS, "attila_ca_design", "60_text", "兵牌文案_v1.tsv"),
    "loc_keymap_tsv": os.path.join(WS, "attila_ca_design", "60_text",
                                   "loc_key_mapping.tsv"),
    "loc_s2t_override": os.path.join(ROOT, "out", "gate1", "locbuild",
                                     "s2t_overrides.tsv"),
    "loc_reference": os.path.join(ROOT, "out", "gate1", "locbuild", "text",
                                  "db", "att_ca_units.loc"),   # gate1 acceptance build

    # vanilla corpus + fixtures
    "corpus_dir": os.path.join(ROOT, "out", "staging", "vanilla_corpus"),
    "corpus_manifest": os.path.join(ROOT, "out", "staging", "vanilla_corpus",
                                    "MANIFEST.tsv"),
    "testdb_dir": os.path.expanduser(
        "~/dev/caime-toolkit/TestData/db/attila"),
    "caime_template_hex": os.path.expanduser(
        "~/dev/caime-toolkit/Templates/main_attila_map/map.hex"),
    "testdb_ppd": os.path.expanduser(
        "~/dev/caime-toolkit/TestData/campaign_maps/main_attila_map/pathfinding.ppd"),

    # startpos (m1 flow)
    "m1_pack": os.path.join(ROOT, "out", "staging", "m1_native.pack"),
    "m1_startpos_path": "campaigns/main_attila/startpos.esf",
    "vanilla_startpos_bak": os.path.join(
        ROOT, "out", "staging", "vanilla_startpos_pre_swap.bak"),

    # tools (all inside the repo; rpfm driver invoked by subprocess)
    "t1": os.path.join(HERE, "t1_mapdata.py"),
    "t2": os.path.join(HERE, "t2_ppd.py"),
    "t3": os.path.join(HERE, "t3_borders_trade.py"),
    "t4": os.path.join(HERE, "t4_lookup.py"),
    "dynres": os.path.join(HERE, "dynres.py"),
    "hlp": os.path.join(HERE, "hlp.py"),
    "hexbuild": os.path.join(HERE, "hexbuild.py"),
    "loc_build": os.path.join(HERE, "loc_build.py"),
    "save_probe": os.path.join(HERE, "save_probe.py"),
    "maphex": os.path.join(ROOT, "s0", "tools", "maphex.py"),
    "rpfm_driver": os.path.join(ROOT, "tools", "rpfm_mcp.py"),

    # counts (v2 hex measured: 187 vanilla land + 23 new + 37 sea = 247)
    "new_land_regions": 23,
    "sea_shift": 23,
    "land_prefix_vanilla": 187,   # vanilla land-region count / hlp sea base
}

DB_DRAFT_TSVS = [  # 40_db_drafts authoritative set (DRAFT_REPORT §1)
    "regions.tsv", "provinces.tsv", "region_to_province_junctions.tsv",
    "factions.tsv", "faction_political_parties_junctions.tsv",
    "faction_civil_war_setups.tsv", "technology_node_sets.tsv",
    "technology_nodes.tsv", "start_pos_regions.tsv",
    "start_pos_settlements.tsv", "start_pos_region_religions.tsv",
    "start_pos_region_slot_templates.tsv", "campaigns_b2.tsv",
    "numeric_ids.tsv",
]
# tsv -> db table file inside the pack (whole-table semantics: vanilla
# skeleton copied from game files, then draft rows appended — drafts are
# authored in vanilla column order).  numeric_ids.tsv is an internal id
# allocation sheet, not a db table.
DB_TABLE_MAP = {
    "regions.tsv": "db/regions_tables/regions",
    "provinces.tsv": "db/provinces_tables/provinces",
    "region_to_province_junctions.tsv":
        "db/region_to_province_junctions_tables/region_to_province_junctions",
    "factions.tsv": "db/factions_tables/factions",
    "faction_political_parties_junctions.tsv":
        "db/faction_political_parties_junctions_tables/"
        "faction_political_parties_junctions",
    "faction_civil_war_setups.tsv":
        "db/faction_civil_war_setups_tables/faction_civil_war_setups",
    "technology_node_sets.tsv":
        "db/technology_node_sets_tables/technology_node_sets",
    "technology_nodes.tsv": "db/technology_nodes_tables/technology_nodes",
    "start_pos_regions.tsv": "db/start_pos_regions_tables/start_pos_regions",
    "start_pos_settlements.tsv":
        "db/start_pos_settlements_tables/start_pos_settlements",
    "start_pos_region_religions.tsv":
        "db/start_pos_region_religions_tables/start_pos_region_religions",
    "start_pos_region_slot_templates.tsv":
        "db/start_pos_region_slot_templates_tables/"
        "start_pos_region_slot_templates",
    "campaigns_b2.tsv": "db/campaigns_tables/campaigns",
}
# rpfm_server tool-name candidates resolved against tools/list at runtime
RPFM_TOOLS_NEEDED = ("new_pack", "copy_files", "add_files_from_disk",
                     "edit_table", "save_pack")

STAGE_NAMES = ("s0", "s1", "s2", "s3", "s4")


# ------------------------------------------------------------------ helpers
def load_config(path):
    cfg = dict(DEFAULT_CONFIG)
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cfg.update(json.load(f))
        print("[cfg] merged overrides from %s" % path)
    return cfg


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def draft_colour_map(cfg):
    """region_key -> RRGGBB from the regions draft.  The draft header merges
    the trailing vanilla column names into one cell ("unnamed colour
    group_1") while data rows carry 4 columns — the 4th/last data column is
    the colour (DRAFT_REPORT: 23-colour palette).  Prefer a distinct
    `colour` header when present, else take the last column validated as
    RRGGBB."""
    colours = {}
    p = os.path.join(cfg["db_drafts_dir"], "regions.tsv")
    with open(p, encoding="utf-8-sig", newline="") as f:
        rdr = csv.reader(f, delimiter="\t")
        header = next(rdr)
        col_idx = header.index("colour") if "colour" in header else None
        for row in rdr:
            if not row or not row[0].strip():
                continue
            k = row[0].strip()
            cands = [row[col_idx]] if col_idx is not None and col_idx < len(row) \
                else row[1:]
            for c in cands:
                c = (c or "").strip()
                if re.fullmatch(r"[0-9A-Fa-f]{6}", c):
                    colours[k] = c.upper()
                    break
    return colours


def tsv_data_rows(path):
    """Data rows (non-empty) of a draft TSV."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f, delimiter="\t"))
    return [r for r in rows[1:] if any((c or "").strip() for c in r)]


class Build:
    """Stage runner: run -> validate -> record; FAIL aborts, PENDING holds."""

    def __init__(self, cfg, out_dir, keep_going=False):
        self.cfg = cfg
        self.out = out_dir
        self.logs = os.path.join(out_dir, "logs")
        os.makedirs(self.logs, exist_ok=True)
        self.keep_going = keep_going
        self.manifest = {
            "mod": cfg["mod_name"],
            "campaign_map_dir": cfg["campaign_map_dir"],
            "started": _dt.datetime.now().isoformat(timespec="seconds"),
            "tool": "pytools/build_mod.py",
            "workspace": ROOT,
            "stages": [],
        }
        self.stage_status = {}

    # -- stage plumbing ------------------------------------------------
    def stage(self, name):
        return Stage(self, name)

    def record(self, stage):
        self.manifest["stages"].append(stage.record)
        status = stage.record["status"]
        self.stage_status[stage.name] = status
        print("[stage %s] %s" % (stage.name, status))
        if status == "FAIL" and not self.keep_going:
            self.finish()
            raise SystemExit(
                "\nBUILD ABORTED: stage %s failed.\n  reason: %s\n  logs: %s\n"
                "  manifest: %s"
                % (stage.name, stage.record.get("reason", "?"), self.logs,
                   os.path.join(self.out, "manifest.json")))

    def finish(self):
        self.manifest["finished"] = _dt.datetime.now().isoformat(timespec="seconds")
        # S4 behaviour: sha256 of every artifact under the build dir
        artifacts = []
        for dirpath, _dirs, files in os.walk(self.out):
            for fn in sorted(files):
                p = os.path.join(dirpath, fn)
                rel = os.path.relpath(p, self.out)
                if rel == "manifest.json":
                    continue
                artifacts.append({"path": rel, "bytes": os.path.getsize(p),
                                  "sha256": sha256_file(p)})
        artifacts.sort(key=lambda a: a["path"])
        self.manifest["artifacts"] = artifacts
        self.manifest["artifact_count"] = len(artifacts)
        self.manifest["stage_status"] = dict(self.stage_status)
        mp = os.path.join(self.out, "manifest.json")
        with open(mp, "w", encoding="utf-8") as f:
            json.dump(self.manifest, f, ensure_ascii=False, indent=2)
        # human summary
        lines = ["xiyu_jiyuan build summary — %s" % self.manifest["started"],
                 "build dir: %s" % self.out,
                 "campaign map dir: %s" % self.cfg["campaign_map_dir"], ""]
        for st in self.manifest["stages"]:
            lines.append("  %-3s %-8s %s" % (st["name"], st["status"],
                                             st.get("reason", "")))
        lines += ["", "artifacts hashed: %d (see manifest.json)" % len(artifacts)]
        with open(os.path.join(self.out, "build_summary.txt"), "w",
                  encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        print("\n".join(lines))
        print("manifest: %s" % mp)
        return mp

    # -- subprocess ----------------------------------------------------
    def cmd(self, stage, title, argv, log_name, cwd=ROOT, timeout=3600,
            ok_codes=(0,)):
        """Run argv, tee output to logs/<log_name>, return (code, output)."""
        logp = os.path.join(self.logs, log_name)
        print("  [%s] %s" % (stage.name, title))
        print("    $ %s" % " ".join(argv))
        t0 = time.time()
        try:
            p = subprocess.run(argv, cwd=cwd, timeout=timeout,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            code, out = p.returncode, p.stdout.decode("utf-8", "replace")
        except subprocess.TimeoutExpired:
            code, out = 124, "TIMEOUT after %ss" % timeout
        except FileNotFoundError as e:
            code, out = 127, "missing executable: %s" % e
        dt = round(time.time() - t0, 1)
        with open(logp, "a", encoding="utf-8") as f:
            f.write("$ %s\n%s\n[exit %s, %.1fs]\n\n" % (" ".join(argv), out, code, dt))
        print("    exit %s (%ss) -> log %s" % (code, dt, log_name))
        return code, out

    def check(self, stage, label, cond, detail=""):
        status = "PASS" if cond else "FAIL"
        print("    %-4s %s%s" % (status, label, (" — " + detail) if detail else ""))
        return stage.step(label, status, detail)


class Stage:
    def __init__(self, build, name):
        self.build = build
        self.name = name
        self.record = {"name": name, "status": None, "steps": [],
                       "artifacts": [], "reason": "", "started":
                       _dt.datetime.now().isoformat(timespec="seconds")}

    def step(self, label, status, detail=""):
        self.record["steps"].append({"step": label, "status": status,
                                     "detail": detail})
        return status == "PASS"

    def artifact(self, *paths):
        for p in paths:
            if os.path.exists(p):
                self.record["artifacts"].append(
                    os.path.relpath(p, self.build.out))

    def finish(self, status, reason=""):
        self.record["status"] = status
        self.record["reason"] = reason
        self.record["finished"] = _dt.datetime.now().isoformat(timespec="seconds")
        self.build.record(self)


def hold_pending(st, why):
    """Mark the stage PENDING (implemented, held back) and finish it."""
    st.step("stage held", "SKIPPED", why)
    st.finish("PENDING", why)
    return None


# ------------------------------------------------------------------ S0
def stage_s0(b, cfg):
    st = b.stage("s0")
    ok = True

    # -- v2 map.hex sha -------------------------------------------------
    v2 = cfg["v2_hex"]
    if not os.path.exists(v2):
        ok &= b.check(st, "v2 map.hex present", False, v2)
    else:
        digest = sha256_file(v2)
        match = digest == cfg["v2_hex_sha256"]
        ok &= b.check(st, "v2 map.hex sha256 == pinned (hexbuild_v2_report §一)",
                      match, "%s… (expect %s…)"
                      % (digest[:16], cfg["v2_hex_sha256"][:16]))
    for k in ("v1_hex", "resize_hex", "template_hex"):
        ok &= b.check(st, "%s present" % k, os.path.exists(cfg[k]), cfg[k])

    # -- db drafts ------------------------------------------------------
    missing = [t for t in DB_DRAFT_TSVS
               if not os.path.exists(os.path.join(cfg["db_drafts_dir"], t))]
    ok &= b.check(st, "db drafts (%d TSVs, 40_db_drafts)" % len(DB_DRAFT_TSVS),
                  not missing, "missing: %s" % ",".join(missing) if missing
                  else cfg["db_drafts_dir"])
    # drafts must map onto pack db tables (numeric_ids is internal-only)
    unmapped = [t for t in DB_DRAFT_TSVS if t not in DB_TABLE_MAP
                and t != "numeric_ids.tsv"]
    ok &= b.check(st, "db draft -> pack table mapping complete", not unmapped,
                  ",".join(unmapped) if unmapped else
                  "%d tables mapped" % len(DB_TABLE_MAP))
    # regions draft: every row needs a colour (S1/T4 consume it)
    n_rows = len(tsv_data_rows(os.path.join(cfg["db_drafts_dir"], "regions.tsv")))
    n_col = len(draft_colour_map(cfg))
    ok &= b.check(st, "regions draft: every row carries a colour (col 'colour')",
                  n_rows > 0 and n_rows == n_col,
                  "%d rows / %d colours" % (n_rows, n_col))

    # -- design inputs --------------------------------------------------
    design_ok = all(os.path.exists(cfg[k]) for k in
                    ("regions_csv", "provinces_csv", "adjacency_csv",
                     "map_pilot_dir"))
    ok &= b.check(st, "30_regions design inputs", design_ok, cfg["regions_csv"])

    # -- loc (loc_build units inputs + gate1 reference build) ------------
    loc_ok = (os.path.exists(cfg["loc_tsv"])
              and os.path.exists(cfg["loc_keymap_tsv"]))
    ok &= b.check(st, "loc inputs (60_text/兵牌文案_v1.tsv + loc_key_mapping.tsv)",
                  loc_ok, cfg["loc_tsv"])
    ok &= b.check(st, "loc reference build (gate1, for roundtrip checks)",
                  os.path.exists(cfg["loc_reference"]), cfg["loc_reference"])

    # -- startpos source (m1 flow) ---------------------------------------
    sp_ok = os.path.exists(cfg["m1_pack"]) and os.path.exists(cfg["vanilla_startpos_bak"])
    ok &= b.check(st, "startpos source (m1_native.pack + vanilla bak)",
                  sp_ok, cfg["m1_pack"])

    # -- fixtures ---------------------------------------------------------
    fx = {"testdb regions.xml": os.path.join(cfg["testdb_dir"], "regions.xml"),
          "testdb campaign_ground_types.xml": os.path.join(
              cfg["testdb_dir"], "campaign_ground_types.xml"),
          "testdb campaign_map_roads.xml": os.path.join(
              cfg["testdb_dir"], "campaign_map_roads.xml"),
          "caime template map.hex": cfg["caime_template_hex"],
          "testdb pathfinding.ppd": cfg["testdb_ppd"]}
    for label, p in fx.items():
        ok &= b.check(st, "fixture: %s" % label, os.path.exists(p), p)

    # -- vanilla corpus integrity (files we consume vs MANIFEST.tsv) ------
    cmdir = "campaign_maps/%s" % cfg["campaign_map_dir"]
    consume = [
        "%s/map_data.esf" % cmdir,
        "%s/pathfinding.ppd" % cmdir,
        "%s/trade_routes.ptd" % cmdir,
        "%s/hlp_data.esf" % cmdir,
        "%s/dynamic_resources.esf" % cmdir,
        "%s/display/borders/borders.pbd" % cmdir,
        "%s/main_attila_lookup.tga" % cmdir,
        "%s/main_attila_lookup_minimap.tga" % cmdir,
    ]
    pinned = {}
    if os.path.exists(cfg["corpus_manifest"]):
        with open(cfg["corpus_manifest"], encoding="utf-8-sig") as f:
            for row in csv.DictReader(f, delimiter="\t"):
                pinned[row["in_pack_path"].replace("\\", "/")] = row["sha256"]
    for rel in consume:
        p = os.path.join(cfg["corpus_dir"], rel)
        if not os.path.exists(p):
            ok &= b.check(st, "corpus: %s" % rel, False, "missing")
            continue
        want = pinned.get(rel)
        got = sha256_file(p)
        if want is None:
            ok &= b.check(st, "corpus: %s" % rel, False, "not in MANIFEST.tsv")
        else:
            ok &= b.check(st, "corpus sha256: %s" % os.path.basename(rel),
                          got == want, got[:16])

    # -- tool CLIs present --------------------------------------------------
    for k in ("t1", "t2", "t3", "t4", "dynres", "hlp", "hexbuild",
              "loc_build", "save_probe", "rpfm_driver", "maphex"):
        ok &= b.check(st, "tool file: %s" % k, os.path.exists(cfg[k]), cfg[k])

    st.finish("PASS" if ok else "FAIL",
              "inputs verified" if ok else "see failing steps above")
    return ok


# ------------------------------------------------------------------ S1
SEED_SCRIPT = """
import json, sys
sys.path.insert(0, {maphex_dir!r})
from maphex import MapHex
m = MapHex({hex_path!r})
keys = m.land_regions[-{n}:]
idx = {{k: i for i, k in enumerate(m.land_regions)}}
lookup = {{idx[k]: k for k in keys}}
out = {{}}
for i in range(m.capacity):
    h = m.decode(i)
    k = lookup.get(h['region'])
    if k is None:
        continue
    o = out.setdefault(k, {{'count': 0, 'slot0': None, 'first': None}})
    o['count'] += 1
    t = [i % m.width, i // m.width]
    if o['slot0'] is None and h['slot'] == 0 and not h['sea']:
        o['slot0'] = t
    if o['first'] is None:
        o['first'] = t
res = {{k: {{'index': idx[k], 'count': v['count'],
            'seed': v['slot0'] or v['first']}} for k, v in out.items()}}
print(json.dumps(res))
"""


def extract_new_region_seeds(cfg, b, st, log_name="s1_maphex_seeds.log"):
    """Seed (col,row) + tile count per new land region, straight from the v2
    hex via s0/tools/maphex.py (run as a subprocess import so the orchestrator
    stays stdlib-only and never mutates sys.path state)."""
    script = SEED_SCRIPT.format(maphex_dir=os.path.dirname(cfg["maphex"]),
                                hex_path=cfg["v2_hex"],
                                n=cfg["new_land_regions"])
    code, out = b.cmd(st, "extract %d new-region seeds from v2 hex (maphex.py)"
                      % cfg["new_land_regions"],
                      [PY, "-c", script], log_name)
    line = out.strip().splitlines()[-1] if out.strip() else ""
    if code != 0 or not line.startswith("{"):
        st.step("seed extraction", "FAIL", out[-400:])
        return None
    data = json.loads(line)
    st.step("seed extraction", "PASS", "%d regions" % len(data))
    return data


def t1_subcommands(cfg, b, st):
    code, out = b.cmd(st, "probe t1 CLI surface", [PY, cfg["t1"], "--help"],
                      "s1_t1_help.log")
    return set(re.findall(r"\{([^}]+)\}", out)), code == 0


def stage_s1(b, cfg):
    """S1 map_data: widen vanilla map_data.esf to 1168 (T1.5 `widen`), then
    computed add-region x23 (t1 `add-region --hex-map <v2 hex>`: painted
    cells / traversable adjacency / TownSlots / TownSprawl all derived from
    the hex).  Held PENDING by --pending (default); under --full it still
    self-marks PENDING when the T1.5 subcommands are missing."""
    st = b.stage("s1")
    subs, cli_ok = t1_subcommands(cfg, b, st)
    if not cli_ok:
        st.finish("FAIL", "t1_mapdata.py CLI not runnable")
        return False

    has_widen = "widen" in subs
    has_hex_map = "hex-map" in subs or "hex_map" in subs
    if not (has_widen and has_hex_map):
        st.step("t1 widen + computed add-region", "SKIPPED",
                "T1.5 surface incomplete (t1 has: %s)" % ",".join(sorted(subs)))
        st.finish("PENDING",
                  "waiting on T1.5: `widen --to %d` + computed-adjacency "
                  "add-region (--hex-map) in pytools/t1_mapdata.py"
                  % cfg["target_width"])
        return None  # pending, not a failure

    # -- widen vanilla map_data.esf to 1168 -------------------------------
    # t1 CLI: widen <file> <out> --to N   (positional in/out)
    vanilla_md = os.path.join(cfg["corpus_dir"], "campaign_maps",
                              cfg["campaign_map_dir"], "map_data.esf")
    work = os.path.join(b.out, "s1_work")
    os.makedirs(work, exist_ok=True)
    widened = os.path.join(work, "map_data_1168.esf")
    code, out = b.cmd(st, "t1 widen vanilla map_data.esf -> %d cols"
                      % cfg["target_width"],
                      [PY, cfg["t1"], "widen", vanilla_md, widened,
                       "--to", str(cfg["target_width"])],
                      "s1_widen.log")
    if code != 0:
        st.finish("FAIL", "t1 widen exit %s" % code)
        return False
    st.artifact(widened)

    # -- seeds (tile counts) + computed add-region x23 (chained IN->OUT) ---
    seeds = extract_new_region_seeds(cfg, b, st)
    if seeds is None:
        st.finish("FAIL", "seed extraction failed")
        return False
    colours = draft_colour_map(cfg)

    cur = widened
    for i, (key, info) in enumerate(sorted(seeds.items(),
                                           key=lambda kv: kv[1]["index"]), 1):
        nxt = os.path.join(work, "map_data_%02d.esf" % i)
        # t1 CLI: add-region <file> <out> --key K --hex-map V2.HEX
        #         [--seed c,r] [--count N] [--color RRGGBB]
        argv = [PY, cfg["t1"], "add-region", cur, nxt, "--key", key,
                "--hex-map", cfg["v2_hex"],
                "--count", str(max(40, info["count"]))]
        if info.get("seed"):
            argv += ["--seed", "%d,%d" % tuple(info["seed"])]
        if key in colours:
            argv += ["--color", colours[key]]
        code, out = b.cmd(st, "add-region %2d/%d %s"
                          % (i, cfg["new_land_regions"], key), argv,
                          "s1_add_region.log")
        if code != 0:
            st.finish("FAIL", "add-region %s exit %s" % (key, code))
            return False
        cur = nxt
    final_md = os.path.join(b.out, "campaign", cfg["campaign_map_dir"],
                            "map_data.esf")
    os.makedirs(os.path.dirname(final_md), exist_ok=True)
    shutil.copy2(cur, final_md)

    # -- verify ------------------------------------------------------------
    expect = cfg["land_prefix_vanilla"] + cfg["new_land_regions"] + 37  # 247
    code, out = b.cmd(st, "t1 verify (expect %d regions)" % expect,
                      [PY, cfg["t1"], "verify", final_md,
                       "--expect-regions", str(expect), "--json",
                       os.path.join(b.logs, "s1_verify.json")],
                      "s1_verify.log")
    if code != 0:
        st.finish("FAIL", "t1 verify exit %s" % code)
        return False
    st.artifact(final_md)
    st.finish("PASS", "map_data.esf: %d cols, +23 regions" % cfg["target_width"])
    return True


# ------------------------------------------------------------------ S2
def synth_regions_xml(cfg, b, st, dst):
    """TestData regions.xml + 23 drafted <regions> rows (design palette
    colours) so the T4 exporter's colour cache covers all 247 map regions.
    Colour comes from the regions draft's `colour` column (by header name)."""
    src = os.path.join(cfg["testdb_dir"], "regions.xml")
    colours = draft_colour_map(cfg)
    tree = ET.parse(src)
    root = tree.getroot()
    existing = {r.findtext("key") for r in root.findall("regions")}
    added = 0
    for key in colours:  # draft order
        if key in existing:
            continue
        c = colours[key]
        r_, g_, b_ = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
        el = ET.SubElement(root, "regions")
        ET.SubElement(el, "b").text = str(b_)
        ET.SubElement(el, "battle_name").text = key
        ET.SubElement(el, "g").text = str(g_)
        ET.SubElement(el, "in_encyclopedia").text = "1"
        ET.SubElement(el, "is_sea").text = "0"
        ET.SubElement(el, "key").text = key
        ET.SubElement(el, "onscreen").text = key
        ET.SubElement(el, "owner_bundle").text = ""
        ET.SubElement(el, "palette_entry").text = "0"
        ET.SubElement(el, "r").text = str(r_)
        added += 1
    tree.write(dst, encoding="UTF-8", xml_declaration=True)
    b.check(st, "regions_extended.xml covers all drafted regions",
            added == cfg["new_land_regions"],
            "%d vanilla rows + %d new rows" % (len(existing), added))
    st.artifact(dst)
    return dst


def write_dynres_regions_csv(cfg, dst, keys):
    """dynres extend CSV: region_key — in --map-hex mode the key MUST be a
    member of the hex's land_regions (index = its position), so the keys are
    the v2 hex's last-23 land regions, NOT a design-CSV filter (that also
    drags in vanilla reference regions + terra_incognita -> index collisions)."""
    with open(dst, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["region_key"])
        for k in keys:
            w.writerow([k])
    return dst


def tga_dims(path):
    with open(path, "rb") as f:
        h = f.read(18)
    if len(h) < 18 or h[1] != 1 or h[2] != 1:
        return None
    return int.from_bytes(h[12:14], "little"), int.from_bytes(h[14:16], "little")


def expected_tga_dims(cfg, retail_name):
    """Calibrate the LookupImageExporter ratio from the retail TGA against
    the vanilla hex width, then apply it to the 1168 canvas:
    (ushort)(RATIO * W).  Retail: 2400x1702 / 524x372 at 1016x720."""
    retail = os.path.join(cfg["corpus_dir"], "campaign_maps",
                          cfg["campaign_map_dir"], retail_name)
    rw, rh = tga_dims(retail)
    return (int(rw * cfg["target_width"] / cfg["vanilla_hex_width"]), rh)


def stage_s2(b, cfg):
    """S2 regenerate the whole derived-map bundle from the v2 hex.  This is
    the stage that fully runs today (T2 proved a 1168 generate)."""
    st = b.stage("s2")
    v2 = cfg["v2_hex"]
    camp = os.path.join(b.out, "campaign", cfg["campaign_map_dir"])
    os.makedirs(os.path.join(camp, "display", "borders"), exist_ok=True)
    ok = True

    # 2.0 validate the input map first (hexbuild validate, S0-style) --------
    val = os.path.join(b.out, "validation_results_v2.txt")
    code, out = b.cmd(st, "hexbuild validate v2 map",
                      [PY, cfg["hexbuild"], "validate",
                       "--template", cfg["template_hex"],
                       "--resize", cfg["resize_hex"],
                       "--map", v2, "--csv", cfg["regions_csv"],
                       "--pairs", cfg["adjacency_csv"],
                       "--provinces", cfg["provinces_csv"],
                       "--maphex", cfg["maphex"], "--out", val],
                      "s2_hexbuild_validate.log")
    fails = [ln for ln in out.splitlines() if "[FAIL]" in ln]
    ok &= b.check(st, "hexbuild validate: 0 FAIL lines", code == 0 and not fails,
                  "%d FAIL lines" % len(fails))
    st.artifact(val, val + ".pairs")

    # 2.1 pathfinding.ppd (T2) ----------------------------------------------
    # t2 CLI: generate --map V2.HEX --db campaign_ground_types.xml --out PPD
    ppd = os.path.join(camp, "pathfinding.ppd")
    code, out = b.cmd(st, "t2 generate pathfinding.ppd (1168 v2 hex)",
                      [PY, cfg["t2"], "generate", "--map", v2,
                       "--db", os.path.join(cfg["testdb_dir"],
                                            "campaign_ground_types.xml"),
                       "--out", ppd],
                      "s2_t2_generate.log", timeout=5400)
    if code != 0:
        st.finish("FAIL", "t2 generate exit %s" % code)
        return False
    code2, _ = b.cmd(st, "t2 parse --stats (CRC re-check of generated ppd)",
                     [PY, cfg["t2"], "parse", "--ppd", ppd, "--stats"],
                     "s2_t2_parse.log")
    ok &= b.check(st, "ppd parse/CRC self-consistent", code2 == 0)
    st.artifact(ppd)

    # 2.2 borders.pbd (T3) ----------------------------------------------------
    # t3 CLI: generate-pbd --map V2.HEX -o PBD --matrix attila
    pbd = os.path.join(camp, "display", "borders", "borders.pbd")
    code, _ = b.cmd(st, "t3 generate-pbd (matrix attila)",
                    [PY, cfg["t3"], "generate-pbd", "--map", v2, "-o", pbd,
                     "--matrix", "attila"], "s2_t3_pbd.log")
    if code != 0:
        st.finish("FAIL", "t3 generate-pbd exit %s" % code)
        return False
    code2, out = b.cmd(st, "t3 roundtrip-pbd byte-compare",
                       [PY, cfg["t3"], "roundtrip-pbd", pbd,
                        "-o", os.path.join(b.logs, "s2_pbd_roundtrip.bin")],
                       "s2_t3_pbd_roundtrip.log")
    ok &= b.check(st, "pbd roundtrip BYTE-IDENTICAL",
                  code2 == 0 and "BYTE-IDENTICAL" in out)
    st.artifact(pbd)

    # 2.3 trade_routes.ptd (T3) ------------------------------------------------
    ptd = os.path.join(camp, "trade_routes.ptd")
    code, _ = b.cmd(st, "t3 generate-ptd",
                    [PY, cfg["t3"], "generate-ptd", "--map", v2, "-o", ptd],
                    "s2_t3_ptd.log", timeout=5400)
    if code != 0:
        st.finish("FAIL", "t3 generate-ptd exit %s" % code)
        return False
    code2, out = b.cmd(st, "t3 roundtrip-ptd byte-compare",
                       [PY, cfg["t3"], "roundtrip-ptd", ptd,
                        "-o", os.path.join(b.logs, "s2_ptd_roundtrip.bin")],
                       "s2_t3_ptd_roundtrip.log")
    ok &= b.check(st, "ptd roundtrip BYTE-IDENTICAL",
                  code2 == 0 and "BYTE-IDENTICAL" in out)
    st.artifact(ptd)

    # 2.4 lookup TGAs (T4) — needs an extended regions.xml first ---------------
    regions_xml = synth_regions_xml(cfg, b, st,
                                    os.path.join(b.out, "regions_extended.xml"))
    # t4 CLI: export --map V2.HEX --regions-xml XML --out DIR
    code, _ = b.cmd(st, "t4 export lookup + lookup_minimap TGAs",
                    [PY, cfg["t4"], "export", "--map", v2,
                     "--regions-xml", regions_xml, "--out", camp],
                    "s2_t4_export.log", timeout=5400)
    if code != 0:
        st.finish("FAIL", "t4 export exit %s" % code)
        return False
    for name in ("main_attila_lookup.tga", "main_attila_lookup_minimap.tga"):
        p = os.path.join(camp, name)
        exp = expected_tga_dims(cfg, name)
        good = False
        detail = "missing"
        if os.path.exists(p):
            dims = tga_dims(p)
            # LookupImageExporter: (ushort)(RATIO * W/H) of the hex canvas
            foot = open(p, "rb").read()[-26:]
            good = (dims == exp and
                    foot == b"\x00" * 8 + b"TRUEVISION-XFILE." + b"\x00")
            detail = "%s (expect %s)" % (dims, exp)
        ok &= b.check(st, "%s dims+footer" % name, good, detail)
        st.artifact(p)

    # 2.5 dynamic_resources.esf (dynres extend) ---------------------------------
    # dynres CLI: extend <in.esf> --regions CSV --map-hex V2.HEX -o OUT
    # keys = the hex's own new regions (seed extraction doubles as key source)
    seeds = extract_new_region_seeds(cfg, b, st, log_name="s2_maphex_seeds.log")
    if seeds is None:
        st.finish("FAIL", "new-region extraction from v2 hex failed")
        return False
    ok &= b.check(st, "v2 hex carries exactly %d new land regions"
                  % cfg["new_land_regions"],
                  len(seeds) == cfg["new_land_regions"],
                  "%d found" % len(seeds))
    dr_in = os.path.join(cfg["corpus_dir"], "campaign_maps",
                         cfg["campaign_map_dir"], "dynamic_resources.esf")
    dr_out = os.path.join(camp, "dynamic_resources.esf")
    regions_csv = write_dynres_regions_csv(
        cfg, os.path.join(b.out, "dynres_regions.csv"),
        [k for k, _ in sorted(seeds.items(), key=lambda kv: kv[1]["index"])])
    code, _ = b.cmd(st, "dynres extend (+%d regions from v2 hex)"
                    % cfg["new_land_regions"],
                    [PY, cfg["dynres"], "extend", dr_in,
                     "--regions", regions_csv, "--map-hex", v2,
                     "-o", dr_out], "s2_dynres_extend.log", timeout=5400)
    if code != 0:
        st.finish("FAIL", "dynres extend exit %s" % code)
        return False
    code2, _ = b.cmd(st, "dynres parse (invariant re-validation)",
                     [PY, cfg["dynres"], "parse", dr_out, "--map-hex", v2],
                     "s2_dynres_parse.log")
    ok &= b.check(st, "dynres parse re-validates", code2 == 0)
    st.artifact(dr_out, regions_csv)

    # 2.6 hlp_data.esf (renumber) ------------------------------------------------
    # hlp CLI: renumber <in.esf> --sea-base 187 --sea-shift 23 --new-land 23
    #          -o OUT --report R --stats-out S
    hlp_in = os.path.join(cfg["corpus_dir"], "campaign_maps",
                          cfg["campaign_map_dir"], "hlp_data.esf")
    hlp_out = os.path.join(camp, "hlp_data.esf")
    rep = os.path.join(b.out, "hlp_renumber_report.txt")
    code, _ = b.cmd(st, "hlp renumber --sea-shift %d --new-land %d"
                    % (cfg["sea_shift"], cfg["new_land_regions"]),
                    [PY, cfg["hlp"], "renumber", hlp_in,
                     "--sea-base", str(cfg["land_prefix_vanilla"]),
                     "--sea-shift", str(cfg["sea_shift"]),
                     "--new-land", str(cfg["new_land_regions"]),
                     "-o", hlp_out, "--report", rep,
                     "--stats-out", os.path.join(b.out,
                                                 "hlp_renumbered_stats.txt")],
                    "s2_hlp_renumber.log", timeout=5400)
    if code != 0:
        st.finish("FAIL", "hlp renumber exit %s" % code)
        return False
    land_prefix_new = cfg["land_prefix_vanilla"] + cfg["new_land_regions"]
    total = cfg["land_prefix_vanilla"] + cfg["new_land_regions"] + 37
    parse_txt = os.path.join(b.out, "hlp_renumbered_parse.txt")
    code2, _ = b.cmd(st, "hlp parse --stats (land prefix %d)"
                     % land_prefix_new,
                     [PY, cfg["hlp"], "parse", hlp_out, "--stats",
                      "--land-prefix", str(land_prefix_new),
                      "--out", parse_txt],
                     "s2_hlp_parse.log")
    parsed = ""
    if os.path.exists(parse_txt):  # parse --out writes stats to the file
        with open(parse_txt, encoding="utf-8") as f:
            parsed = f.read()
    ok &= b.check(st, "hlp parse re-validates (%d regions)" % total,
                  code2 == 0
                  and re.search(r"region_count\s+%d\b" % total, parsed)
                  and re.search(r"land \(0\.\.%d\)\s+%d entries"
                                % (land_prefix_new - 1, land_prefix_new),
                                parsed)
                  and re.search(r"validate\s+OK", parsed),
                  "region_count/land-prefix/validate in %s"
                  % os.path.basename(parse_txt))
    st.artifact(hlp_out, rep)

    st.finish("PASS" if ok else "FAIL",
              "regenerated ppd/pbd/ptd/tga/dynres/hlp from v2 hex")
    return ok


# ------------------------------------------------------------------ S3
def rpfm_call(b, st, cfg, tool, params, log, timeout=900):
    """Invoke the rpfm MCP driver: subprocess `python3 tools/rpfm_mcp.py
    <tool> '<json>'`, parse stdout (JSON or plain text result)."""
    code, out = b.cmd(st, "rpfm %s" % tool,
                      [PY, cfg["rpfm_driver"], tool, json.dumps(params)],
                      log, timeout=timeout)
    txt = out.strip()
    data = None
    try:
        data = json.loads(txt.splitlines()[-1]) if txt else None
    except (ValueError, IndexError):
        pass
    return code, data if data is not None else txt


def rpfm_resolve_tools(b, st, cfg):
    """Preflight the rpfm_server and resolve the pack tool names we need
    from its live tools/list surface (names matched by substring, so an
    rpfm rename degrades to PENDING instead of a hard failure)."""
    code, out = b.cmd(st, "rpfm preflight (raw tools/list)",
                      [PY, cfg["rpfm_driver"], "raw", "tools/list"],
                      "s3_rpfm_preflight.log", timeout=30)
    if code != 0:
        return None, "rpfm_server not reachable at 127.0.0.1:45127 (driver " \
                     "exit %s). Revive: rm -f ~/.cache/rpfm_mcp_session + " \
                     "restart ~/dev/rpfm/target/release/rpfm_server + " \
                     "set_game attila (机制控制表地图.md §8)" % code
    try:
        listed = [t.get("name", "") for t in
                  json.loads(out.splitlines()[-1])["result"]["tools"]]
    except (ValueError, KeyError, IndexError, TypeError):
        listed = re.findall(r'"name"\s*:\s*"([\w\-]+)"', out)
    resolved = {}
    missing = []
    for want in RPFM_TOOLS_NEEDED:
        hits = [n for n in listed if want in n]
        if hits:
            resolved[want] = hits[0]
        else:
            missing.append(want)
    if missing:
        return None, ("rpfm_server up but pack tools unresolved (missing: "
                      "%s; server exposes e.g. %s)"
                      % (",".join(missing), ",".join(listed[:8])))
    return resolved, ""


def stage_s3(b, cfg, s1_status):
    """S3 pack assembly via rpfm.  Implemented end-to-end but held PENDING by
    --pending (default).  Under --full it self-marks PENDING until (a) S1
    map_data.esf exists and (b) rpfm_server answers with the pack tools."""
    st = b.stage("s3")
    blockers = []
    if s1_status is not True:
        blockers.append("S1 map_data.esf not built (T1.5 widen pending)")
    if not os.path.exists(cfg["m1_pack"]):
        blockers.append("m1 startpos source pack missing")

    tools, why = rpfm_resolve_tools(b, st, cfg)
    if tools is None:
        blockers.append(why)
    else:
        st.step("rpfm_server reachable + pack tools resolved", "PASS",
                ",".join("%s=%s" % kv for kv in sorted(tools.items())))

    if blockers:
        st.step("pack assembly", "SKIPPED", "; ".join(blockers))
        st.finish("PENDING", " | ".join(blockers))
        return None

    T = tools  # resolved rpfm tool names
    pack_key = "xiyu_jiyuan_dev"
    pack_path = os.path.join(b.out, "%s.pack" % cfg["mod_name"])
    cmdir = "campaign_maps/%s" % cfg["campaign_map_dir"]
    camp = os.path.join(b.out, "campaign", cfg["campaign_map_dir"])
    ok = True

    # 3.1 new_pack
    code, res = rpfm_call(b, st, cfg, T["new_pack"],
                          {"name": pack_key, "game": "attila",
                           "pack_type": "mod"}, "s3_new_pack.log")
    ok &= b.check(st, "new_pack", code == 0, str(res)[:120])

    # 3.2 map bundle: clone vanilla files we did not regenerate (art etc.),
    #      then add our regenerated files from disk over the same paths
    keep_vanilla = ["%s/main_attila_map.png" % cmdir,
                    "%s/main_attila_map_minimap.tga" % cmdir,
                    "%s/geographic_map.png" % cmdir,
                    "%s/clickgen_map.jpg" % cmdir,
                    "%s/camera_heightmap.png" % cmdir,
                    "%s/metadata.dat" % cmdir]
    code, res = rpfm_call(b, st, cfg, T["copy_files"],
                          {"source": "game_files", "pack": pack_key,
                           "paths": keep_vanilla}, "s3_copy_map.log")
    ok &= b.check(st, "copy_files vanilla map art", code == 0, str(res)[:120])

    ours = ["pathfinding.ppd", "trade_routes.ptd", "hlp_data.esf",
            "dynamic_resources.esf", "display/borders/borders.pbd",
            "main_attila_lookup.tga", "main_attila_lookup_minimap.tga"]
    if os.path.exists(os.path.join(camp, "map_data.esf")):
        ours.insert(0, "map_data.esf")
    code, res = rpfm_call(b, st, cfg, T["add_files_from_disk"],
                          {"pack": pack_key,
                           "paths": [os.path.join(camp, rel) for rel in ours],
                           "pack_paths": ["%s/%s" % (cmdir, rel)
                                          for rel in ours]}, "s3_add_map.log")
    ok &= b.check(st, "add_files_from_disk regenerated map bundle", code == 0,
                  str(res)[:120])

    # 3.3 db tables from 40_db_drafts TSVs — whole-table semantics: copy the
    #      vanilla table from game files (skeleton + vanilla rows), then
    #      append the draft rows (drafts are authored in vanilla column
    #      order, so appends are mechanical).  Header-only drafts are skipped.
    n_tables = 0
    for tsv, table in DB_TABLE_MAP.items():
        src = os.path.join(cfg["db_drafts_dir"], tsv)
        rows = tsv_data_rows(src)
        if not rows:
            st.step("db %s (0 rows)" % table, "SKIPPED", "header-only draft")
            continue
        code, res = rpfm_call(b, st, cfg, T["copy_files"],
                              {"source": "game_files", "pack": pack_key,
                               "paths": [table]},
                              "s3_db_%s.log" % table.replace("/", "_"))
        ok &= b.check(st, "copy table skeleton %s" % table, code == 0,
                      str(res)[:120])
        code, res = rpfm_call(b, st, cfg, T["edit_table"],
                              {"pack": pack_key, "file": table,
                               "op": "append_rows",
                               "tsv": os.path.abspath(src)},
                              "s3_db_%s_rows.log" % table.replace("/", "_"))
        ok &= b.check(st, "edit_table append %d rows -> %s"
                      % (len(rows), table), code == 0, str(res)[:160])
        n_tables += 1
    st.step("db tables imported", "PASS" if n_tables else "FAIL",
            "%d tables" % n_tables)

    # 3.4 loc: loc_build units -> text/db/att_ca_units.loc (gate1-proven CLI)
    loc_out = os.path.join(b.out, "loc", "text", "db", "att_ca_units.loc")
    os.makedirs(os.path.dirname(loc_out), exist_ok=True)
    loc_argv = [PY, cfg["loc_build"], "units",
                "--tsv", cfg["loc_tsv"], "--map", cfg["loc_keymap_tsv"],
                "--out", loc_out,
                "--preview", os.path.join(b.out, "loc", "units_preview.tsv")]
    if os.path.exists(cfg["loc_s2t_override"]):
        loc_argv += ["--s2t-override", cfg["loc_s2t_override"]]
    code, _ = b.cmd(st, "loc_build units (兵牌文案 -> binary .loc)", loc_argv,
                    "s3_loc_units.log")
    if code != 0:
        st.finish("FAIL", "loc_build units exit %s" % code)
        return False
    code, _ = b.cmd(st, "loc_build roundtrip (byte re-encode check)",
                    [PY, cfg["loc_build"], "roundtrip", "--loc", loc_out],
                    "s3_loc_roundtrip.log")
    ok &= b.check(st, "loc roundtrip BYTE-IDENTICAL", code == 0)
    code, res = rpfm_call(b, st, cfg, T["add_files_from_disk"],
                          {"pack": pack_key, "paths": [loc_out],
                           "pack_paths": ["text/db/att_ca_units.loc"]},
                          "s3_add_loc.log")
    ok &= b.check(st, "add loc file to pack", code == 0, str(res)[:120])
    st.artifact(loc_out)

    # 3.5 startpos: m1 flow pack (Mac-native generation, gate1-accepted) —
    #      extended start_pos_* rows ride in via the db tables in 3.3 and a
    #      later game-side regeneration pass
    code, res = rpfm_call(b, st, cfg, T["copy_files"],
                          {"source": "pack", "from_pack": cfg["m1_pack"],
                           "pack": pack_key,
                           "paths": [cfg["m1_startpos_path"]]},
                          "s3_copy_startpos.log")
    ok &= b.check(st, "startpos copied from m1 pack", code == 0, str(res)[:160])

    # 3.6 save
    code, res = rpfm_call(b, st, cfg, T["save_pack"],
                          {"pack": pack_key, "path": pack_path},
                          "s3_save_pack.log", timeout=1800)
    ok &= b.check(st, "save_pack", code == 0 and os.path.exists(pack_path),
                  str(res)[:120])
    if os.path.exists(pack_path):
        st.artifact(pack_path)

    st.finish("PASS" if ok else "FAIL", "pack assembled via rpfm driver")
    return ok


# ------------------------------------------------------------------ S4
def stage_s4(b, cfg):
    st = b.stage("s4")
    # finish() in Build does the hashing for every artifact under b.out
    st.step("hash sweep", "PASS", "sha256 every file under %s" % b.out)
    st.finish("PASS", "see manifest.json artifacts[]")
    return True


STAGE_FN = {"s0": stage_s0, "s1": stage_s1, "s2": stage_s2, "s4": stage_s4}


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", nargs="?", default="all", choices=["all"],
                    help="pipeline mode (only 'all' for now)")
    ap.add_argument("--stages", default="s0,s1,s2,s3,s4",
                    help="comma list: s0,s1,s2,s3,s4 (default all)")
    ap.add_argument("--pending", default="s1,s3",
                    help="stages held PENDING even though implemented "
                         "(default 's1,s3': S1 waits on the parallel T1.5 "
                         "agent, S3 on S1 + rpfm_server; use --full to "
                         "attempt them)")
    ap.add_argument("--full", action="store_true",
                    help="attempt every selected stage (clears --pending)")
    ap.add_argument("--out", default=None,
                    help="build dir (default out/build/<timestamp>; "
                         "pass out/build/dryrun_s2 for the S2 dry-run)")
    ap.add_argument("--config", default=os.path.join(
        ROOT, "out", "build", "build_config.json"),
        help="optional JSON config overrides")
    ap.add_argument("--keep-going", action="store_true",
                    help="record FAIL but continue to later stages")
    args = ap.parse_args(argv)
    if args.full:
        args.pending = ""

    cfg = load_config(args.config)
    out_dir = args.out or os.path.join(
        ROOT, "out", "build",
        _dt.datetime.now().strftime("%Y%m%d_%H%M%S"))
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    pending = {s.strip().lower() for s in args.pending.split(",") if s.strip()}

    print("== xiyu_jiyuan build ==\n  out : %s\n  map : campaign_maps/%s"
          % (out_dir, cfg["campaign_map_dir"]))

    b = Build(cfg, out_dir, keep_going=args.keep_going)
    wanted = [s.strip().lower() for s in args.stages.split(",") if s.strip()]
    for s in wanted:
        if s not in STAGE_NAMES:
            ap.error("unknown stage %r (want %s)" % (s, ",".join(STAGE_NAMES)))

    statuses = {}
    for s in STAGE_NAMES:  # always evaluate in order; skip unselected
        if s not in wanted:
            continue
        if any(v == "FAIL" for v in statuses.values()) and not args.keep_going:
            break
        print("\n== stage %s ==" % s)
        if s in pending:
            why = {"s1": "held for parallel T1.5 agent (widen + computed "
                         "add-region); implemented — rerun with --full to "
                         "attempt",
                   "s3": "held: needs S1 map_data + rpfm_server pack tools; "
                         "implemented — rerun with --full to attempt"}.get(
                             s, "held via --pending")
            hold_pending(b.stage(s), why)
            continue
        if s == "s3":
            res = stage_s3(b, cfg, statuses.get("s1"))
        else:
            res = STAGE_FN[s](b, cfg)
        statuses[s] = b.stage_status.get(s)

    mp = b.finish()
    bad = [k for k, v in b.stage_status.items() if v == "FAIL"]
    if bad:
        print("\nFAILED stages: %s — see %s" % (",".join(bad), mp))
        return 1
    print("\nOK. stage statuses: %s" % b.stage_status)
    return 0


if __name__ == "__main__":
    sys.exit(main())
