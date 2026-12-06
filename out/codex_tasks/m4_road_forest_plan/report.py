"""Write the measured design guide and the dividers review handoff."""
from inputs import SAMPLE


def v(p):
    return f'{p:.3f}'


def rate(r):
    return f"{r['loops']:,} / {r['cells']:,}（{r['loops_per_1000']:.2f}／千格）"


def hist(d):
    return '、'.join(f'{key} 條有 {n} 城' for key, n in d.items())


def med(t):
    return '—' if not t else f'{t[2]:g}（{t[1]:g}–{t[3]:g}）'


def forest_table(groups):
    head = '| 離主槽 | ' + ' | '.join(label for label, _ in groups) + ' |'
    table = [head, '|---|' + '|'.join('---:' for _ in groups) + '|']
    for i, band in enumerate(groups[0][1]):
        lo, hi = band['band']
        row = [f'{lo}–{hi} 格']
        for _, data in groups:
            r = data[i]
            row.append(f"{v(r['share'])} / {r['directions']:g}")
        table.append('| ' + ' | '.join(row) + ' |')
    return '\n'.join(table)


def write_rules(path, a):
    west = a['west']
    r = west['roads_main_slots_only']
    corners = west['widths']
    rings = west['ring']
    lengths = west['straightness']
    table = []
    for c in a['capitals']:
        tree, ground = c['tree'], c['ground']
        label = f"{c['name']} ({c['pos'][0]}, {c['pos'][1]})"
        ds = '/'.join(f'{i:g}' for i in c['radial'][3:6])
        table.append(f"| {label} | {v(c['land'])} / {c['land_dirs']} | {v(tree[0])} / {tree[1]} | {v(ground[0])} / {ground[1]} | {ds} | {v(c['mountain'][0])} |")
    path.write_text(f"""# 道路與森林規則

原版樣本是 world09i 的西部欄 0–1015，共 {west['n']} 座陸地城。對照採用同一份 hex、slot 0、look34b 樹表及地形 tile list。格坐標為南起算，樣區是欄 [{SAMPLE[0]}, {SAMPLE[1]})、列 [{SAMPLE[2]}, {SAMPLE[3]})。

## 道路

| 項目 | 原版實測 | 東部規則 |
|---|---|---|
| 城池出路 | {hist(west['outlets'])}。中位數 2。 | 每城 1–5 條，常態 2–3。獨立島城與欄界個案見報告。 |
| 離城岔口 | {r['junctions']} 團，{r['junctions'] * 1000 / r['cells']:.2f}／千格。 | 只在主槽及外一格、距共同端點最多 4 格共享路格。一般交會留在城。 |
| 離城環 | {rate(r)} | 上限 1／千格。用實際邊重算。 |
| 道路直度 | {west['direct_paths']} 對。步數／最短六角格步數中位 {med(lengths[0])}，步數／兩端直線中位 {med(lengths[1])}，最大側偏／直線中位 {med(lengths[3])}。 | 優先短而順的鄰城路。普通候選最多 1.55× 六角格直距加 5 步。跨屏障補連與極端繞行另記。 |

原版出路按六位道路邊遮罩數離開主槽占地的邊。碰到下一座城的主槽即收束，原版測線對每個出口取最先抵達的外城，按城對合併後取最短。直度由實際兩端路格計算，原版端點可在主槽邊緣，方案端點是 slot 0。岔口是離城的度 ≥3 格，每團算一次。離城指主槽占地加外一格之外，環數為 `E − V + C`。把所有次槽與港槽也排除時，西部離城環為 {west['roads']['loops']}。

- 史路用 `roads395.csv` 的 in use 陸路，用 w23 投影。沿投影廊道次序串接城池，通常捕捉到 5.5 格內的城，有直接同名或已知異名的城可到 8.5 格。史路實走格一般離投影線最多 12 格，確需繞至既有通口才能連通的史路可放寬至 19 格，並在邊表單獨說明。
- 無證據的路按相對鄰域選。若同一可通行陸地內有第三城同時比兩端彼此更近，兩端先各找鄰城。連通需要時由近至遠試走，沿實際格繞行。全線與任一非端點城的主槽中心保持大於 4 個六角格，且避開其城池占地。
- 通行以 v20c、world09i 水面與不可通行旗標一起判定。城區清障曾開過的牆格和公開渡口逐格核驗，長江只接受兩個已命名渡址的乾地開口。不同河岸的路仍須接到現有合法連續格。所用渡口格寫入邊表。
- 鄰城路優先利用空地與原走廊，對疏林、海岸、屏障近處和地形高差適度加成本，沿較緩的谷地轉向。地圖標的是實走線。兩端間新增異向路須有自己的出口和分隔口。

## 林地

各格用交錯列的六角中心座標量距，方向分 16 扇區。樹表 3×3 均值 ≥0.67 為森林。比例是各城「有林陸地格／可觀測陸地格」的中位數，方向數是一個扇區至少有 1 有林格。距離帶含下界、不含上界。下表每格為 **森林比例 / 有林方向數**。

{forest_table([('西部原版', west['forest'])])}

| 項目 | 原版實測 | 東部規則 |
|---|---|---|
| 城周開地 | 0–4 格中位為 0。4–8 格為 {v(west['forest'][1]['share'])}，{west['forest'][1]['directions']:g}/16 方位。 | 保留所有距城主槽 8 步內及六角中心直距 8 格內的開地，保護整個有槽或城鎮蔓延的占地。 |
| 林圈距離 | {rings['count']:,} 條有林扇區的最長徑向林段。起點中位 {med(rings['start'])} 格，中心 {med(rings['mid'])} 格。 | 林弧從 8 格外開始，中心依方位由約 8–21 格連續變化，寬度隨既有林量調整。林地少的城加成圈林弧，林量充足處保留現有林。 |
| 林圈寬度 | 徑向林段中位 {med(rings['width'])} 格。 | 新增部分一般 1–4 格，接上現有林後形成較寬林帶。刪去無依附且少於 4 格的碎片。 |
| 林圈覆蓋 | 8–20 格中位 {v(west['forest'][-1]['share'])}，{west['forest'][-1]['directions']:g}/16。米迪奧蘭努姆 12–25 格為 16/16。 | 8–20 格城群中位 0.16–0.30 且 ≥7/16。開地由森林的內緣圍住，路肩與天然地形決定缺口。 |
| 穿林缺口 | {corners['gap_n']} 條兩側 6 格內有林的道路橫切線，空隙中位 {med(corners['gap_width'])} 格。 | 路中心向外各保留 2 層六角格。兩側通常共 5 格，彎道依格形變化。 |
| 鄰城間林帶 | {corners['belt_n']} 個城際中段兩側的相連林斑橫切段，寬度中位 {med(corners['belt_width'])} 格。 | 22–51 六角格的相對鄰城間，在路側 7–10 格查找兩圈接點。用約 3 格寬短帶接合，連續性或合法地格不足時保留地形原狀。 |

括號為四分位範圍。林圈寬度由每城每扇區在 8–25 格內、森林占該段陸地至少半數的最長連續徑向格段估算。缺口與城間帶由道路垂線逐格量測，城間取行程中間 32%–68% 的兩側。

## 君士坦丁堡周圍與原版首府抽查

此表量 12–25 格。陸地欄為「陸地占整環 / 有陸地方向」。樹表、林地 ground 欄各為「占有陸地的比例 / 方位」。最後三個方向數依次為 12–16、16–20、20–25 格。

| 參照城 | 陸地 | 樹表 | 森林 ground | 分帶有林方位 | 山體貼花 |
|---|---:|---:|---:|---:|---:|
{chr(10).join(table)}

君士坦丁堡 12–25 格有約 38% 水面。其樹表在 12–16、16–20 格僅 1 和 2 向，20–25 格增至 7 向。林地 ground 涵蓋 9 向。look34b 西部 tile list 裡沒找到獨立森林第 7 層貼花或第 6 層 woodland 類。城外 12–25 格有 3.4% 陸地被農地 detail 覆蓋，周圍可見海岸、林地 ground 和遠林的分界。使用者看到的「圈」最可能是這些分界與遠處樹帶疊加，原鏡位未提供，原因仍待同鏡位確認。近滿圈的原版構形以米迪奧蘭努姆、特里爾和瑟米烏姆為對照，尼科米底亞和羅馬用於看海岸截斷的林帶。

## 交付資料

`belts_east.npy` 是南起算的 880 × 2040 `uint8`，西部為 0。樣區為全東部矩陣裁出的 125 × 130 子陣列。1 在 v20c 0/3 類格上配置新林，避開城、既有和保留道路、渡口、水面、岩石與不可通行格。2 預留林木清空區，底下的岩石、河牆與其他通行旗標仍依底圖。少數環帶被舊道地格和天然屏障截斷，已退出路網的舊道要等地類轉換後才能補植。0 維持現況。林量預測是保留的既有樹表密度遮罩聯集新林格，落地後用同樣 3×3 密度閾值重驗。

重跑用 `python3 -B plan.py`，需 NumPy、SciPy、Pillow 和中文字型。專案同機可用 `../../build/east_geo/.pyenv/bin/python -B plan.py`。資料根目錄若不在預設相對位置，可加 `--root /path/to/attila-map`。非 macOS 可加 `--font /path/to/NotoSansCJK-Regular.ttc`。腳本會在自身目錄寫規劃產物。
""", encoding='utf-8')


def write_report(path, a):
    west, old, sample, east = (a[k] for k in ('west', 'before', 'sample', 'east'))
    wr, br, nr = [t['roads_main_slots_only'] if 'roads_main_slots_only' in t else t['roads'] for t in (west, old, east)]
    forest = a['forest_design']
    routing = a['routing']
    names = routing['unserved']
    no_access = '\n'.join(f"| {x['town']} | ({x['pos'][0]}, {x['pos'][1]}) | {x['walkable_component_cells']:,} | {x['towns_in_component']} |" for x in names)
    omitted = '、'.join(f"{row['a']}—{row['b']}（{row['name']}）" for row in routing['unserved_historical'])
    pcts = lambda s: s['forest'][-1]['meeting_both']
    path.write_text(f"""# 分隔層會話審閱｜城際道路與森林方案

東部 {east['n']} 座城規劃 {sum(east['edges'].values())} 條道路，其中 {east['edges'].get('historical', 0)} 條史路。道路格縮到 {nr['cells']:,}，離城環 {nr['loops']} 個，離城岔口 {nr['junctions']} 處。有 {east['n'] - len(names)} 城符合 1–5 條陸路，另 {len(names)} 城的東部可通行陸地分量各只有本城。

## 與分隔層初稿的差異

- 初稿用兩城間直線呈現，也會因畫線穿過森林或跨過郡界而在那裡標缺口。現方案以六鄰格找完整可走的端到端路線，逐條檢查端點、鄰接、沿線地類、非端點城的 4 格緩衝和授權渡口。樣區保留洛陽—彭城馳道，洛陽—潁川—壽陽按洛陽—許昌—壽春馳道，建康—壽陽按史路走采石。樣區 CSV 收錄所有進入窗格的路段及其實際兩端，圖上可見窗緣裁線。
- 用圍住城外開地的連續林弧，以及連接相鄰兩圈的短帶，取代沿郡界的實心塊。新林以深青綠呈現，現有林用灰綠。東部增林 {forest['new']:,} 格，其中 {forest['bridge']:,} 格屬城間連接帶。{east['gaps']} 處缺口在保留道路穿過林弧的位置，逐處帶城對鍵。
- 渡口判定以 v20c 的牆格、v20 final 已開口對照、公開渡口表和 world09i 水面為準。長江下游有實際水格，用投影水系與現有水／牆格續接審核用河線，關閉其他乾缺口。全圖長江過河位置為 {('、'.join(name for name in a['crossings'] if name in ('采石渡', '京口渡')) or '無')}。長江兩處渡址依現有錨點周圍 3 步尋找乾地開口，水格一律排除。
- 樣區實際林地成熟後，請在潁川—濮陽—彭城這一視角查看平原林帶與通道，在壽陽—建康查看兩岸是否只在采石轉換，在洛陽—邺看黃河渡口。原版對照優先看米迪奧蘭努姆的完整林圈、尼科米底亞的岸邊開口。

## 前後數字

| 道路指標 | 西部原版 | 東部 v20e | 東部方案 |
|---|---:|---:|---:|
| 路格 | {wr['cells']:,} | {br['cells']:,} | {nr['cells']:,} |
| 離城環 | {rate(wr)} | {rate(br)} | {rate(nr)} |
| 離城岔口團 | {wr['junctions']} | {br['junctions']} | {nr['junctions']} |
| 離城斷頭格 | {wr['dead_ends']} | {br['dead_ends']} | {nr['dead_ends']} |
| 直度中位，路步數／六角最短步數 | {west['straightness'][0][2]:.3f} | {old['straightness'][0][2]:.3f} | {east['straightness'][0][2]:.3f} |
| 直度中位，路步數／兩端直線距離 | {west['straightness'][1][2]:.3f} | {old['straightness'][1][2]:.3f} | {east['straightness'][1][2]:.3f} |

原版出路及東部現況按主槽出邊計。原版分布為 {hist(west['outlets'])}，現況為 {hist(old['outlets'])}。東部方案按獨立城對計，分布為 {hist(east['degree'])}，中位數 2。樣區 {sample['n']} 城，{sum(sample['edges'].values())} 條道路進入窗格，離城環 {sample['before_roads']['loops']} → {sample['roads']['loops']}，配置新林 {sample['new']:,} 格，標記缺口 {sample['gaps']} 處。

分隔層原先的 170 個離城環與本次沿六角真邊、排除主槽與 1 格緩衝後所得 {br['loops']} 個相近。按「所有槽加 1 格」重算，東部是 {old['roads']['loops']}。方案兩種口徑的離城環皆為 0。規劃路線比原版直，因為城際新段以合法的近路為優先，原版取樣則包含田野岔口導致的繞行。東部林隙與城間林帶測得的中位寬度分別為 {east['widths']['gap_width'][2]:g} 格與 {east['widths']['belt_width'][2]:g} 格。

下表是城群中位數，每格為 **森林比例 / 有林方位數**。

{forest_table([('西部原版', west['forest']), ('東部現況', old['forest']), ('東部方案', east['forest']), ('樣區現況', sample['before_forest']), ('樣區方案', sample['forest'])])}

以 8–20 格整圈計，東部方案與樣區方案的兩項中位數都落在指定範圍。逐城同時落在 0.16–0.30 且 ≥7 向的，原版有 {pcts(west)}/{west['n']}、東部方案有 {pcts(east)}/{east['n']}、樣區有 {pcts(sample)}/{sample['n']}。保留自然海岸、低林乾地及早已超過上限的大片既有林會留下個別偏差。城周 0–8 格的預測林格共 {forest['zone_forest_after']}。

## 待分隔層會話決定

| 東部陸路度數 0 | 城格 | 可通行分量格數 | 分量內城數 |
|---|---:|---:|---:|
{no_access}

- 壹岐、對馬、師子洲與夷洲的通路需由水運評估。休循靠近第 1016 欄界，現有資料沒有沿道路邊可追到另一座城的西側路段。西側是否增接西部城池由會話決定。基於同一份凍結圖層和東部欄界，所有城市皆有 1–5 條陸路的驗收無法成立。
- 江州—且兰是江州的孤城補連，受長江渡址限制而繞行。南岸局部同岸近鄰如果要出現更短的通路，須先釐清岸線與關隘。長江審核線有 {routing['yangtze_center_indirect']} 格只能從相鄰河段和投影推定。京口的乾格候選未被最終路線採用，進場前請在同一鏡位查兩個渡址與岸邊銜接。
- 開地和走廊預留涵蓋 {forest['dense_in_open']:,} 格既有 2/5 類林地，含城郊、路肩和林緣。落地前要決定其中哪些只清林木、哪些需要改成可通行林緣。2 的交付值只指林木留空。既有阻隔繼續由分隔層控制，不能僅依矩陣數字直接重畫通行地類。
- 史路證據最初匹配 {len(routing['historical_candidates'])} 對，最終 {east['edges'].get('historical', 0)} 對能在凍結通行約束和廊道內落地。尚未安排合規直連的史路為 {omitted or "無"}。規劃的新林格仍需樹表密度驗證，實際觀感按使用者的轉鏡驗收。

## 檔案

- `plan_sample.png`、`plan_east.png` 為兩張審閱圖。
- `edges_sample.csv`、`edges_east.csv` 是城對和理由，`paths_east.json` 提供每條路的有序六角格與渡口名。渡口欄以分號分隔 `col,row`。
- `belts_sample.npy`、`belts_east.npy` 和 `gaps_east.csv` 是林地、留白、缺口座標。
- `audit.json` 保留統計與逐城覆蓋。重跑方式見 `RULES.md`。
""", encoding='utf-8')
