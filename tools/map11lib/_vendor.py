"""Rebuild tools/map11lib (11-25). Copies the map11 helper chain out of out/codex_tasks so the coast,
island, plateau and b1 builders no longer import through task folders that may be deleted.
water_grid, coast_and_pilot and verify_pack came from f17_water_steps (deleted 11-25) and were recovered
from the Codex session logs (~/.codex/sessions 2026-11-19 16:53 run: cat heredoc + apply_patch replay).
Their recovered copies are kept in tools/map11lib/recovered/. Usage: python3 tools/map11lib/_vendor.py"""
from pathlib import Path
L = Path(__file__).resolve().parent
R = L.parents[1]
C = R / 'out/codex_tasks'
W = L / 'recovered'
F17 = C / 'f17_water_steps/out'
src = {'assemble_34u': C/'f23_huanghe_banks/out', 'render_34u': C/'f23_huanghe_banks/out', 'terrain_34u': C/'f23_huanghe_banks/out',
       'finish_pack': C/'f21_shallow_water/out', 'measure': C/'f21_shallow_water/out', 'preview': C/'f21_shallow_water/out',
       'probe': C/'f21_shallow_water/out', 'shelf': C/'f21_shallow_water/out', 'curve_tiles': C/'f24_lake_curve/out',
       'diagnose': C/'f24_shore_aa/out', 'shoreline': C/'f24_shore_aa/out', 'build_alpha_lakes': C/'m3_lake_alpha_decal/out',
       'water_grid': W, 'coast_and_pilot': W, 'verify_pack': W}
LIBL = 'LIB = Path(__file__).resolve().parent\n'


def rep(s, a, b):
    assert s.count(a) == 1, (a, s.count(a))
    return s.replace(a, b)


for n, d in src.items():
    s = (d / (n + '.py')).read_text()
    orig = F17 if d == W else d
    # HERE/OUT keep pointing at the original task folder (outputs land where they did); imports go to LIB
    if n == 'terrain_34u':
        s = rep(s, "HERE = Path(__file__).resolve().parent\n", f"HERE = Path({str(orig)!r})\n" + LIBL)
        s = rep(s, "sys.path[:0] = [str(F21), str(F17)]\n", "sys.path[:0] = [str(LIB)]\n")
    if n == 'assemble_34u':
        s = rep(s, "sys.path.insert(0,str(F21))\n", "sys.path.insert(0,str(Path(__file__).resolve().parent))\n")
    if n == 'probe':
        s = rep(s, "HERE = Path(__file__).resolve().parent\n", f"HERE = Path({str(orig)!r})\n" + LIBL)
        s = rep(s, "sys.path.insert(0, str(HERE.parents[1] / 'f17_water_steps/out'))\n", "sys.path.insert(0, str(LIB))\n")
    if n == 'curve_tiles':
        s = rep(s, "HERE=Path(__file__).resolve().parent\n", f"HERE=Path({str(orig)!r})\n" + LIBL)
        s = rep(s, 'sys.path[:0]=[str(F24),str(M3),str(ROOT/"out/build/east_geo_r6/normals")]\n',
                'sys.path[:0]=[str(LIB),str(ROOT/"out/build/east_geo_r6/normals")]\n')
    if n == 'diagnose':
        s = rep(s, "HERE = Path(__file__).resolve().parent\n", f"HERE = Path({str(orig)!r})\n" + LIBL)
        s = rep(s, 'sys.path.insert(0, str(TASKS / "f23_huanghe_banks/out"))\n', 'sys.path.insert(0, str(LIB))\n')
    if n == 'build_alpha_lakes':
        s = rep(s, "OUT = Path(__file__).resolve().parent\n", f"OUT = Path({str(orig)!r})\n")
    if n == 'water_grid':
        s = rep(s, "TASK = Path(__file__).resolve().parent\nROOT = TASK.parents[3]\n",
                "TASK = Path(__file__).resolve().parent\nROOT = TASK.parents[1]\n")
        s = rep(s, "tempfile.NamedTemporaryFile(dir=TASK)", "tempfile.NamedTemporaryFile()")
    tag = " (recovered from Codex session logs; folder deleted 11-25)" if d == W else ""
    hdr = f"# Vendored 11-25 into tools/map11lib from {orig.relative_to(R)}/{n}.py{tag}\n"
    if s.startswith('#!'):
        a, b = s.split('\n', 1)
        s = a + '\n' + hdr + b
    else:
        s = hdr + s
    (L / (n + '.py')).write_text(s)
print('VENDORED', len(src))
