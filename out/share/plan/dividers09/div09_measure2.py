"""dividers09 v2 measurement (after the 11-16 Opus review). ONE function for vanilla and ours:
- region / passability / sea from the hex (vanilla: v1_14/resize_1016.hex, checked cell-by-cell against vanilla map_data regions;
  ours: w23/loop2/ref_08e/painted.hex = 0.8f logic);
- ground (marsh, desert, dense_forest, ...) from the FINAL map_data byte 2 (vanilla map_data.esf; ours: the 0.8f x_east pack);
- trees from the shipped tree list (vanilla; ours: the 0.8f x_east pack);
- massifs = 6-neighbour hex components of impassable land, >= 20 cells, both sides;
- borders split into inter-province (州际) and intra-province (州内) region borders.
run from attila-map/:  out/build/east_geo_r6/.pyenv/bin/python out/share/plan/dividers09/div09_measure2.py"""
import sys, csv, collections, numpy as np
from scipy import ndimage as ndi
sys.path[:0] = ['tools', 'pytools', 'out/build/v1_14', 'out/build/east_geo_r6/w21/trees']
import hexbuild_1016 as hb, parse as P, t1_mapdata as t
from pack import Pack
SX, SZ = 678.5/2032, 556.1439208984375/1441
GN = ['dense_forest', 'desert', 'grassland', 'hills', 'hilly_light_forest', 'jungle', 'light_forest', 'marsh', 'mountain', 'plains', 'river', 'swamp', 'tundra']
NBR_EVEN = ((0, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0)); NBR_ODD = ((0, 1), (1, 1), (1, 0), (0, -1), (-1, 0), (-1, 1))

def load_hex(path):
    m = hb.MapHex16.load(path); W, H = m.width, m.height
    c = np.frombuffer(bytes(m.cells), np.uint8).reshape(-1, 16)
    reg = (((c[:, 1].astype(np.int32) << 5) | (c[:, 0] >> 3)) - 1).reshape(H, W)
    return m, reg, (c[:, 0] & 3).reshape(H, W), ((c[:, 2] & 8) == 0).reshape(H, W)

def load_md(raw):
    md = t.MapDataModel(t.parse_esf(raw)); G = np.frombuffer(bytes(md.grid), np.uint8).reshape(md.h, md.w, 7)
    R = G[:, :, 0].astype(np.int32) | ((G[:, :, 1] & 1).astype(np.int32) << 8)
    return R, G[:, :, 2].astype(np.int32)

def trees(raw, rows, width, H, W):
    import tempfile, os
    f = tempfile.NamedTemporaryFile(delete=False); f.write(raw); f.close()
    h, models = P.read(f.name); os.unlink(f.name)
    a = np.zeros((rows, width), np.float32)
    for _, r in models:
        cc = (r['x']/SX).astype(int); rr = (rows - r['z']/SZ).astype(int)
        ok = (cc >= 0) & (cc < width) & (rr >= 0) & (rr < rows); np.add.at(a, (rr[ok], cc[ok]), 1)
    tt = np.zeros((H, W), np.float32)
    for r in range(H):
        y1 = rows - 2*r; y0 = max(0, y1 - 2)
        if y1 <= 0: continue
        blk = a[y0:y1, :2*W]; tt[r, :blk.shape[1]//2] = blk.reshape(blk.shape[0], -1, 2).sum(axis=(0, 2))
    return tt, int(a.sum())

def hex_label(mask):
    """6-neighbour components on the flat-top offset grid: shear to axial (a = r - x//2), label with the axial 6-structure."""
    H, W = mask.shape; off = W // 2 + 1
    A = np.zeros((H + off, W), bool); xs = np.arange(W)
    for x in range(W): A[np.arange(H) - x//2 + off, x] = mask[:, x]
    st = np.array([[0, 1, 1], [1, 1, 1], [1, 1, 0]], bool)   # (da,dx): (-1,0),(-1,+1),(0,±1),(+1,-1),(+1,0)
    L, n = ndi.label(A, structure=st)
    out = np.zeros((H, W), np.int32)
    for x in range(W): out[:, x] = L[np.arange(H) - x//2 + off, x]
    return out, n

def analyse(name, reg, sl, pas, gr, tr, keep, prov, riv=None):
    H, W = reg.shape
    land = (sl != 1) & (reg >= 0); own = np.isin(reg, list(keep)) & land
    ys, xs = np.nonzero(own); r0, r1, c0, c1 = ys.min(), ys.max(), xs.min(), xs.max()
    imp = land & ~pas
    marsh = np.isin(gr, [7, 11]); desert = gr == 1; dforest = gr == 0
    res = {}
    for kind in ('州际', '州内', '全部'):
        cnt = collections.Counter(); E = 0; pair_open = collections.defaultdict(set); pairs = set()
        for y in range(r0, r1+1):
            for x in range(c0, c1+1):
                if not own[y, x]: continue
                for dq, dr in (NBR_EVEN if x % 2 == 0 else NBR_ODD)[:3]:
                    q, r = x+dq, y+dr
                    if not (0 <= q < W and 0 <= r < H and own[r, q] and reg[r, q] != reg[y, x]): continue
                    inter = prov.get(int(reg[y, x])) != prov.get(int(reg[r, q]))
                    if kind == '州际' and not inter or kind == '州内' and inter: continue
                    E += 1; p = tuple(sorted((int(reg[y, x]), int(reg[r, q])))); pairs.add(p)
                    a, b = (y, x), (r, q)
                    if imp[a] or imp[b]:
                        cnt['river_wall' if riv is not None and (riv[a] or riv[b]) else 'blocked'] += 1; continue
                    if tr[a] >= 3 or tr[b] >= 3: cnt['trees3'] += 1
                    elif tr[a] >= 1 or tr[b] >= 1: cnt['trees1'] += 1
                    elif marsh[a] or marsh[b]: cnt['marsh'] += 1
                    elif desert[a] or desert[b]: cnt['desert'] += 1
                    else: cnt['open'] += 1
                    pair_open[p].add((x, y)); pair_open[p].add((q, r))
        widths = []; nop = []
        for p, cs in pair_open.items():
            seen = set(); k = 0
            for s in cs:
                if s in seen: continue
                k += 1; st = [s]; seen.add(s); n = 0
                while st:
                    x, y = st.pop(); n += 1
                    for dq, dr in (NBR_EVEN if x % 2 == 0 else NBR_ODD):
                        u = (x+dq, y+dr)
                        if u in cs and u not in seen: seen.add(u); st.append(u)
                widths.append(n/2)
            nop.append(k)
        f = lambda k: cnt[k]/max(E, 1)
        res[kind] = dict(E=E, blocked=f('blocked'), river=f('river_wall'), trees3=f('trees3'), trees1=f('trees1'), marsh=f('marsh'), desert=f('desert'), open=f('open'),
                         pairs=len(pairs), sealed=len(pairs) - len(pair_open), open_med=float(np.median(nop)) if nop else 0,
                         gap50=float(np.median(widths)) if widths else 0, gap90=float(np.percentile(widths, 90)) if widths else 0)
    win = np.zeros_like(land); win[r0:r1+1, c0:c1+1] = True
    m_imp = imp & win & (~riv if riv is not None else True)
    lab, n = hex_label(m_imp); sz = np.bincount(lab.ravel())[1:] if n else np.array([0])
    big = np.where(sz >= 20)[0] + 1
    bord = np.zeros_like(land); bord[:, 1:] |= reg[:, 1:] != reg[:, :-1]; bord[1:, :] |= reg[1:, :] != reg[:-1, :]; bord &= own
    near_b = ndi.binary_dilation(bord, iterations=3)
    dist = ndi.distance_transform_edt(~(imp & land))
    pl = own & pas
    ms = dict(massif_n=len(big), massif_p25=float(np.percentile(sz[big-1], 25)) if len(big) else 0, massif_p50=float(np.median(sz[big-1])) if len(big) else 0,
              massif_p75=float(np.percentile(sz[big-1], 75)) if len(big) else 0, specks=float(sz[sz < 20].sum()/max(1, sz.sum())),
              imp_trees=float((tr[m_imp & own] >= 1).mean()) if (m_imp & own).any() else 0, imp_dforest=float(dforest[m_imp & own].mean()) if (m_imp & own).any() else 0,
              imp_near_border=float(near_b[m_imp & own].mean()) if (m_imp & own).any() else 0, land_near_border=float(near_b[own].mean()),
              wall50=float(np.median(dist[pl])), wall90=float(np.percentile(dist[pl], 90)),
              trees_per_1k=1000*float(tr[own].sum()/max(1, own.sum())))
    return res, ms

def report(name, res, ms, out):
    for k in ('州际', '州内', '全部'):
        r = res[k]
        out.append([name, k, r['E'], *(round(100*r[x]) for x in ('blocked', 'river', 'trees3', 'trees1', 'marsh', 'desert', 'open')), r['pairs'], r['sealed'], r['open_med'], r['gap50'], round(r['gap90'], 1),
                    *([ms['massif_n'], ms['massif_p25'], ms['massif_p50'], ms['massif_p75'], round(100*ms['specks']), round(100*ms['imp_trees']), round(100*ms['imp_dforest']),
                       round(100*ms['imp_near_border']), round(100*ms['land_near_border']), round(ms['wall50'], 1), round(ms['wall90'], 1), round(ms['trees_per_1k'])] if k == '全部' else [''] * 12)])

if __name__ == '__main__':
    rows = []
    mv, reg, sl, pas = load_hex('out/build/v1_14/resize_1016.hex')
    Rv, gv = load_md(open('out/staging/vanilla_corpus/campaign_maps/main_attila_map/map_data.esf', 'rb').read())
    # orientation + sameness check: map_data region index vs hex region index on land
    same = float(((Rv == reg) | (sl == 1))[...].mean()); same_f = float(((Rv[::-1] == reg) | (sl == 1)).mean())
    if same_f > same: gv = gv[::-1]; Rv = Rv[::-1]
    print('vanilla hex vs vanilla map_data: region equal on %.4f of cells (as-is %.4f, flipped %.4f)' % (max(same, same_f), same, same_f))
    gv = gv.copy(); gv[sl == 1] = 99
    trv, nv = trees(open('out/build/east_geo_r6/w21/trees/van.campaign_tree_list', 'rb').read(), 1441, 2032, *reg.shape)
    names = mv.land_regions
    import subprocess
    pk = sorted(set(subprocess.run("strings out/staging/vanilla_corpus/db/provinces_tables/* | grep -o 'att_prov_[a-z_]*'", shell=True, capture_output=True, text=True).stdout.split()), key=len, reverse=True)
    vprov = {}
    for i, k in enumerate(names):
        s = k.replace('att_reg_', '')
        vprov[i] = next((p for p in pk if s.startswith(p.replace('att_prov_', '') + '_')), s)
    groups = {'小亚(丘陵)': ['asia', 'bithynia', 'cappadocia', 'cilicia'], '巴尔干(丘陵)': ['macedonia', 'dardania', 'thracia', 'dalmatia'], '高卢(丘陵林地)': ['aquitania', 'lugdunensis', 'belgica', 'maxima_sequanorum', 'narbonensis'],
              '潘诺尼亚(平原)': ['pannonia', 'dacia'], '波河(平原)': ['liguria', 'venetia'], '两河(平原)': ['asorstan', 'osroene'], '尼罗(平原)': ['aegyptus'], '北高卢(平原)': ['belgica', 'frisia', 'germania'],
              '黑海北岸(草原)': ['sarmatia_europaea', 'sarmatia_asiatica', 'scythia'], '阿拉伯(沙漠)': ['arabia_magna', 'arabia_felix', 'syria', 'palaestinea']}
    for nm, ps in groups.items():
        keep = {i for i in range(len(names)) if any(names[i].startswith('att_reg_' + p + '_') for p in ps)}
        res, ms = analyse(nm, reg, sl, pas, gv, trv, keep, vprov); report('原版 ' + nm, res, ms, rows)
    print('vanilla trees total', nv)
    # ours 0.8f
    m8, reg8, sl8, pas8 = load_hex('out/build/east_geo/w23/loop2/ref_08e/painted.hex')
    x = Pack('out/build/east_geo/w23/content/v12_08f/zz_xiyu_x_east_v8.pack'); ent = {e['name']: e for e in x.entries}
    R8, g8 = load_md(x.read(ent['campaign_maps\\xiyu_attila_map\\map_data.esf']))
    s1 = float(((R8 == reg8) | (sl8 == 1)).mean()); s2 = float(((R8[::-1] == reg8) | (sl8 == 1)).mean())
    if s2 > s1: g8 = g8[::-1]; R8 = R8[::-1]
    print('0.8f hex vs 0.8f pack map_data: region equal on %.4f of cells' % max(s1, s2))
    g8 = g8.copy(); g8[sl8 == 1] = 99
    tr8, n8t = trees(x.read(ent['campaign_maps\\xiyu_attila_map\\display\\trees\\trees.campaign_tree_list']), 1761, 4080, *reg8.shape)
    print('0.8f trees total', n8t)
    gz = np.load('out/build/east_geo/w23/loop2/ref_08e/hexgeo.npz'); c0 = int(gz['col0']); rv = np.zeros_like(pas8)
    rl = gz['river_line'] | gz['river_strict']; rv[:rl.shape[0], c0:c0+rl.shape[1]] = rl
    riv8 = ndi.binary_dilation(rv, iterations=2) & ~pas8
    spec = list(csv.DictReader(open('out/build/east_geo/w23/world/audit/regions_east_v4.csv', encoding='utf-8-sig')))
    idx = {k: i for i, k in enumerate(m8.land_regions)}
    prov8 = {idx[r['region_key']]: r['province_key'] for r in spec if r['region_key'] in idx}
    zh = {idx[r['region_key']]: r['name_zh'] for r in spec if r['region_key'] in idx}
    byzh = {v: k for k, v in zh.items()}
    macro = {'中原·黄淮': '濮阳 颍川 彭城 邺 洛阳 汝南 寿阳 淮阴 信都 中山 广固 泰山 东莱 陈留 谯 下邳 南阳 弋阳',
             '关中·秦岭': '长安 冯翊 安定 天水 南郑 上庸 上洛 仇池',
             '太行·并州': '晋阳 上党 平阳 雁门 代 邺 中山',
             '江南': '建康 京口 吴郡 会稽 临海 浔阳 庐陵 南康 豫章 宣城 晋安 建安',
             '巴蜀': '成都 梓潼 江州 巴东 旄牛 南郑',
             '河西': '姑臧 张掖 酒泉 敦煌 金城 乐都 西平 白兰 浇河',
             '西域': '高昌 焉耆 龟兹 尉头 疏勒 莎车 于阗 且末 鄯善 楼兰 伊吾',
             '海东': '乐浪 国内城 新城 汉城 斯卢 金官 夫余',
             '漠北': '弓卢水 贺兰 鲜卑山 高车 袁纥 护骨 潢水 涿邪山 柔然牙帐 解如 坚昆 丁灵',
             '东方全部': None}
    for nm, s in macro.items():
        keep = set(zh) if s is None else {byzh[z] for z in s.split() if z in byzh}
        miss = [] if s is None else [z for z in s.split() if z not in byzh]
        if miss: print(nm, 'not in spec:', miss)
        res, ms = analyse(nm, reg8, sl8, pas8, g8, tr8, keep, prov8, riv8); report('我们0.8f ' + nm, res, ms, rows)
    hdr = ['窗口', '边界类', '边界格对', '不可通行%', '河墙%', '树≥3%', '树1-2%', '沼泽%', '沙漠%', '空旷%', '省对', '封死', '开口中位', '口宽p50', '口宽p90',
           '山体数', '山体p25', '山体p50', '山体p75', '零碎%', '不可通行有树%', '不可通行密林地面%', '不可通行近边界%', '陆地近边界%', '离墙p50', '离墙p90', '树/千格']
    w = csv.writer(open('out/share/plan/dividers09/measure2.csv', 'w', encoding='utf-8-sig')); w.writerow(hdr); w.writerows(rows)
    for r in rows: print(','.join(str(v) for v in r))
