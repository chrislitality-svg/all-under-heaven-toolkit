<p align="center">
  <img src="../images/hero.jpg" alt="帶淡淡六角網格的東亞水墨戰役地圖" width="100%">
</p>

<h1 align="center">Total War: ATTILA 地圖 Mod 工具鏈</h1>

<p align="center">
  <b>像做軟體一樣做全面戰爭 mod。</b><br>
  一本手冊、可重複使用的程式碼和一份完整案例：可重現的建置、離線閘門、彼此隔離的腳本，<br>
  一切都以原版為標尺。經驗來自我們為《全面戰爭：阿提拉》加入東亞的過程。
</p>

<p align="center">
  <a href="../../README.md">English</a> ·
  <a href="README.zh-CN.md">简体中文</a> ·
  <b>繁體中文</b> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.ko.md">한국어</a> ·
  <a href="README.ru.md">Русский</a>
</p>

<p align="center">
  <a href="https://github.com/chrislitality-svg/total-war-attila-map-mod-toolkit/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/chrislitality-svg/total-war-attila-map-mod-toolkit/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/chrislitality-svg/total-war-attila-map-mod-toolkit/releases"><img alt="Release" src="https://img.shields.io/github/v/release/chrislitality-svg/total-war-attila-map-mod-toolkit?label=release"></a>
  <a href="https://github.com/chrislitality-svg/all-under-heaven-release/releases"><img alt="All Under Heaven Mod" src="https://img.shields.io/badge/All%20Under%20Heaven-Play%20Mod%20(macOS)-b8860b"></a>
  <img alt="Python" src="https://img.shields.io/badge/python-3.10%20%7C%203.12-3776ab">
  <img alt="Lua" src="https://img.shields.io/badge/Lua-5.1%20%2F%20LuaJIT-2c2d72">
  <img alt="Game data" src="https://img.shields.io/badge/game%20data-not%20included-8a2b1d">
  <a href="../../LICENSE"><img alt="License" src="https://img.shields.io/badge/license-NC%20Share--Alike-4c1"></a>
</p>

---

## 這是什麼

小型全面戰爭 mod 靠手工就能做：打開一個 pack，改幾列資料，啟動遊戲，看一眼。大型 mod 很快就超出這種做法。一旦有了新地圖、腳本機制、成百上千個單位、多語言文字，還有好幾個人（或 AI 代理）同時開工，同樣的三件事會反覆出問題：

- **沒人說得清建置裡有什麼。** 某個 pack 被就地修改過。修好一處的那次修改弄壞了另一處，卻沒人知道是哪次修改。
- **遊戲是唯一的測試。** 每次檢查都要啟動一次、跑一次載入畫面、再有人盯著看，結果問題都由玩家發現。
- **修正留不住。** 同一個坑每隔幾週就回來，每次又被另一個人踩到。

這個儲存庫記錄了我們在製作《*[天下大同](#案例研究天下大同)*》時如何走出這個困境。《天下大同》是一個免費的阿提拉 mod，加入了公元 395 年的東亞。儲存庫分四層：

| 層 | 內容 | 適合誰 |
|---|---|---|
| **[手冊](../handbook/README.md)** | 十一章，約 200 個坑，覆蓋完整六階段生命週期。每個條目都寫明症狀、根因、修復、驗證和適用範圍。 | 所有做全面戰爭 mod 的人 |
| **[`twkit/`](../../twkit/README.md)** | 可安裝 CLI 與重複使用庫：PFH4/PFH5 包讀寫、史料溯源/禁詞審查、突破 64 KB 的 Lua 存檔、隔離打包與靜態檢查、DB 增量閘門、多包衝突檢測、`SHA256SUMS` 校驗與 PS 5.1 發布閘門。 | 有腳本、資料與發布需求的作者 |
| **[模板](../../templates/README.md) 與 [Skill](../../skills/total-war-mod-engineering/SKILL.md)** | 覆蓋可行性調研、史料稽核、藍圖、派工單、交付報告、發布檢查表的即用模板與 AI 代理技能。 | 團隊與 AI 協同流水線 |
| **戰役地圖流水線** | 每種戰役地圖二進位檔的編譯器、確定性的地形流水線，以及九個以原版校準的地圖偵測器。 | 製作地圖的人 |

> **不含任何遊戲檔案，以後也不會包含。** 所有工具都讀取*你自己的*安裝目錄。pack、解出的素材和建置產物由 `.gitignore`、一個 CI 測試和一次金鑰掃描擋住。

## 生命週期

大型 mod 是一條完整的六階段工程流水線：先調研可行性與稽核史料，再切分四條並行生產管線，最後由單一整合者合包，再分層測試。

```mermaid
flowchart LR
    P1[1. 可行性調研<br/><i>ch.00 · pack</i>] --> P2[2. 史料收集與稽核<br/><i>ch.05 · source-gate</i>]
    P2 --> P3[3. 藍圖與數值設計<br/><i>勢力 · 數值 · 地圖規劃</i>]
    P3 --> P4[4. 四條並行管線<br/><i>地圖 · 2D/UI · 3D · 資料/Lua</i>]
    P4 --> P5[5. 稽核、合包與打包<br/><i>step/pack/pins/ps-gate</i>]
    P5 --> P6[6. L0–L6 測試與發布<br/><i>ch.07 · ch.08</i>]
    P6 -. 經驗固化為離線閘門 .-> P1
```

| 階段 | 進入下一階段前的閘門 | 本倉庫工具與模板 |
|---|---|---|
| 1. 可行性調研 | 探明引擎硬限、完成格式位元組級往返、實測原版基線資料 | [`twkit.pack`](../../twkit/pack.py), [`01-feasibility-study.md`](../../templates/01-feasibility-study.md) |
| 2. 史料收集與稽核 | 有效行逐行帶出處、零諡號/年代錯亂詞、存疑條目顯式標 `to_verify` | [`twkit.design.source_gate`](../../twkit/design/source_gate.py), [`02-historical-audit.md`](../../templates/02-historical-audit.md) |
| 3. 藍圖與數值設計 | 勢力、兵種數值、機制規格、美術清單、路網與水系圖全部帶原版對標基準 | [`03-design-spec.md`](../../templates/03-design-spec.md), [`04-work-order-brief.md`](../../templates/04-work-order-brief.md) |
| 4A–C. 地圖、2D 與 3D | 邏輯與原版對照區零偏差（`mapcheck`）；1× 圖示與 3D 兵模在同機位與原版並排對照 | [`tools/mapcheck/`](../../tools/mapcheck), [`pytools/`](../../pytools), [`ref/esf_v2.py`](../../ref/esf_v2.py) |
| 4D. 資料、Lua 與文字 | 帶 tag 增量表、Lua 靜態檢查零報錯、`loadstring+pcall` 隔離、`svchunk`、`.cuf` 字形齊備 | [`twkit.lua`](../../twkit/lua/README.md), [`twkit.db.step_gate`](../../twkit/db/step_gate.py) |
| 5. 稽核、合包與打包 | 由單一整合者依序合包、`SHA256SUMS` 鎖定、零同路徑覆蓋衝突、PS 5.1/Batch 安裝腳本過檢 | [`twkit.release`](../../twkit/release/README.md), [`tools/pack_type_gate.py`](../../tools/pack_type_gate.py) |
| 6. L0–L6 測試與發布 | L0–L3 離線全綠、L4–L5 安靜環境下游戲實測對比原版、L6 人工審美觀片、乾淨機裝卸驗證 | [`tests/`](../../tests), [`tools/watchdog/`](../../tools/watchdog), [`07-release-checklist.md`](../../templates/07-release-checklist.md) |

這一切背後的七條原則見[第 01 章](../handbook/01-lifecycle.md)。

## 大型 mod 都會遇到的五個問題

### 1. 長戰役會忘記自己的狀態

`cm:set_saved_value()` 把所有值放進**一個字串**，存檔用 16 位元記錄它的長度。mod 的狀態一旦超過 65,535 位元組，讀檔就會重置所有腳本機制，而且沒有任何錯誤訊息。玩家只會回報說：mod 在第 70 回合之後就不運作了。

[`twkit/lua/savestate/svchunk.lua`](../../twkit/lua/savestate) 把這個字串拆成每塊最多 30 KB 的資料塊來儲存，讀檔時再拼回去。舊存檔仍可讀取。某一塊損毀時，已經解析成功的內容都會保留。[`svprune.lua`](../../twkit/lua/savestate/svprune.lua) 則防止角色死亡後，依角色產生的 key 不斷堆積。

```lua
local svchunk = require("svchunk")
svchunk.install(cm, { prefix = "mymod_sv_", log = out })
```

CI 測試先用一個模擬的 campaign manager **重現這個 bug**，它像 16 位元欄位那樣讓長度繞回；然後示範 110 KB 的狀態經過一次存檔和讀檔後完好無損。

### 2. 一個腳本錯誤拖垮所有機制

所有戰役腳本共用一個 Lua 狀態，所以載入時的一個錯誤就可能讓整個檔案停擺。[`twkit/lua/bundle.py`](../../twkit/lua/bundle.py) 把每個機制包進各自的 `loadstring` + `pcall`。壞掉的模組只記錄一行日誌，其餘照常執行。功能開關關閉時，輸出**位元組一致**，所以只要切換一個環境變數，就能二分定位迴歸。

```bash
python -m twkit.lua.bundle mechanics.json -o campaign/mymod_mechanics.lua
# BUNDLE_DONE 3f9a1c2e campaign/mymod_mechanics.lua (48210 bytes)
```

### 3. 「成功」卻什麼都沒做的引擎呼叫

`pcall` 回傳 true 說明不了什麼：引擎可能忽略了這次呼叫，或者該方法在這個遊戲裡根本不存在。[`twkit/lua/lint.py`](../../twkit/lua/lint.py) 在離線時抓出靜態可查的部分：目標版本裡缺少的呼叫、沒有受保護呼叫的監聽器、重複註冊的同一監聽器、隨角色或隨回合增長的存檔 key，以及遊戲的 Lua 版本處理不好的字串模式。執行期的部分見[第 03 章](../handbook/03-campaign-scripting.md)：在探針裡把每次呼叫讀回來驗證。

### 4. 悄悄互相破壞的建置步驟

當兩個步驟修改同一張表時，由載入順序決定誰的修改生效。一列指向無人定義的勢力 key 的資料，可能在遊戲建立戰役時導致當機，而這離新增那一列的步驟已經很遠。[`twkit/db/step_gate.py`](../../twkit/db/step_gate.py) 把每一步都當作「pack 進、pack 出」來檢查：這一步不得刪除或修改已有的任何內容，每個新檔案都必須帶這一步的標籤，每個被引用的 key 都必須存在，每個新字元都必須在字型裡有字形。

```bash
python -m twkit.db.step_gate base.pack out.pack --tag zz_mymod_int_factions \
    --key-prefix mymod_fact_ --ref-pack "<game>/data/data.pack"
```

### 5. 看起來對、玩起來錯的地圖，或者相反

戰役地圖由一組邏輯檔（區域、高度、可通行性、尋路）和上面的美術層組成。兩者對不上時，就會出現能走過去的山、走不過去的平地，以及卡在河邊的 AI 軍隊。下面的地圖流水線讓兩層保持同步。它用九個偵測器，把新地圖與同一張地圖中未改動的原版部分對照檢查。

## 案例研究：天下大同

《天下大同》是《**全面戰爭：阿提拉**》的免費 mod。它在戰役地圖上加入東亞，西起塔里木盆地，東到日本，有新的省份、河流、山脈、道路、關隘和長城。一名開發者在約 40 天內完成，期間與多個 AI 程式設計助手（Claude、Codex、Antigravity、GLM）合作。手冊裡的大部分內容都是在做它的過程中學到的。下面的地圖流水線是它最大的一塊程式碼。

> **想直接遊玩模組本身？** 請至 [all-under-heaven-release](https://github.com/chrislitality-svg/all-under-heaven-release/releases) 下載 macOS 公開測試版安裝包，或在 [huyicun.cloud/theword](https://www.huyicun.cloud/theword/) 閱讀開發日誌。

| 部分 | 做什麼 | 位置 |
|---|---|---|
| **格式編譯器** | 讀、寫、重新生成戰役地圖的各種二進位檔：`map.hex`、`map_data.esf`、`pathfinding.ppd`、`hlp_data.esf`、`borders.pbd`、`trade_routes.ptd`、lookup TGA、`dynamic_resources.esf`。與零售版檔案逐位元組往返一致。 | [`pytools/`](../../pytools), [`s0/tools/maphex.py`](../../s0/tools/maphex.py), [`ref/esf_v2.py`](../../ref/esf_v2.py) |
| **pack 工具** | PFH4 `.pack` 讀寫器、pack 類型閘門、RPFM 伺服器橋接。 | [`tools/pack.py`](../../tools/pack.py), [`tools/rpfm_mcp.py`](../../tools/rpfm_mcp.py) |
| **地形流水線 v2** | 高度 → 衍生圖層 → 水 → 道路與河流 → 森林、地表、積雪與海色 → 統一做一次邏輯重建。每一步都是確定性的：pack 進、pack 出。 | [`out/codex_tasks/terrain_v2/`](../../out/codex_tasks/terrain_v2) |
| **mapcheck** | 九個地圖缺陷偵測器（D1–D9）。每個都以同一張圖未改動的原版半邊校準。 | [`tools/mapcheck/`](../../tools/mapcheck) |
| **海岸與湖泊輔助工具** | 海岸線、彎曲的湖泊圖塊、alpha 湖泊、pack 收尾。 | [`tools/map11lib/`](../../tools/map11lib) |

<p align="center"><img src="../diagrams/pipeline.svg" alt="流水線總覽：輸入、邏輯層、地形 v2 各步驟、閘門、發布路徑" width="100%"></p>

### 地圖流水線如何運作

#### 1. 原版就是標尺

我們地圖的西半邊與發行版遊戲**位元組一致**。每個地圖偵測器的調校目標，都是讓這一半得零分。一個偵測器若把原版那半邊標成有問題，就是偵測器錯了，執行會以 `WEST_FAIL` 失敗，而不是交出一個虛假的通過。生成出來的東半邊，分數必須和原版西半邊一樣。像*每 1000 個陸地圖塊的樹木數*、*隨緯度變化的雪線*、*山體貼花間距*、*海色隨離岸距離的變化*這類數值，都是**在原版上量出來的**，然後再重現出來，沒有一個是猜的。

<p align="center"><img src="../images/ruler.jpg" alt="一把尺和圓規，正在量一張分成原版半邊與新增半邊的地圖" width="80%"></p>

#### 2. pack 進、pack 出，保持確定

```text
heights_derive_step.py BASE.pack HEIGHTS.npy OUT.pack
  Deterministic: no clock, no unseeded randomness; same inputs -> byte-identical OUT (run twice, compare sha).
  Members written: lf_height_map.dds, lf_height_map_lq.dds, lf_normal.dds, terrain.tile_list ...
  (everything else is copied byte for byte, member order and timestamps kept)
```

每一步都列出自己可以改動的成員。一道閘門（`G1 MEMBERS`）證明沒有別的東西被動過。輸入用 `SHA256SUMS_*` 清單固定。出現 bug 時，你可以**二分定位**：任何一步都能關掉，關掉之後的輸出與沒有這一步的執行位元組一致。

#### 3. 先有山谷，山脈夾在其間

高度場從一個**山谷骨架**長出來。先佈置河流和道路，再在它們之間抬起山脈。每條河都嚴格向下游切出，剖面採用在原版上量得的山谷剖面。城鎮地基和奇觀地基被精確凍結。邏輯與美術保持同步：不可通行的六角格看起來像山，可通行的則不像（偵測器 D6，*誤導性地形*）。

```mermaid
flowchart LR
    A[設計表<br/>河流 · 道路 · 關隘] --> B[山谷骨架]
    B --> C[山谷之間的山脈<br/>平滑取大的山腳, 柔和山脊]
    C --> D[河流向下游切出<br/>原版山谷剖面]
    D --> E[凍結城鎮, 奇觀,<br/>湖盆]
    E --> F[推導法線, LQ, CHMF,<br/>在新山脊上放山體貼花]
    F --> G{mapcheck D1–D9<br/>對照原版西半邊}
    G -- NOT_WORSE --> H[下一個槽位]
    G -- WORSE --> X[退回此步並回報]
```

#### 4. 邏輯只重建一次，而不是十次

水、淺灘、道路和山脊都會改動邏輯六角格。這些步驟都只寫**遮罩**。最後由唯一的 `logic_regen_step.py` 把 `pathfinding.ppd`、`map_data.esf` 和 AI 的高階尋路器一次性重建。此前每個步驟各自重建邏輯、互相覆蓋，造成了一連串當機和過期的尋路資料，這個做法終結了它們。

#### 5. 道路是圖論問題

`road_logic.py` 讀取道路邊遮罩，只保留成對的邊。它修剪斷頭的支線、去掉重複連線，然後對每塊陸地上的每個城鎮群，用多源 Dijkstra 把它們連起來。代價是坡度，再加上靠近既有道路時的懲罰（不要平行重複）和靠近外勢力城鎮時的懲罰。大河視同海洋，道路只能在淺灘處過河。`plan_rivers.py` 把小河建成**由原版 2×2 河流塊組成的下坡樹**：每個邏輯六角格一塊，埠口朝向六角格的方向。

#### 6. 先過閘門，再用眼睛看

<p align="center"><img src="../images/gates.jpg" alt="城門前，守衛正在檢查地圖卷軸" width="80%"></p>

| 偵測器 | 抓什麼 | 原版校準 |
|---|---|---|
| D1 | 沙漠或亞熱帶地面上的雪 | 西半邊沙漠：0 個雪簇 |
| D2 | 鋸齒狀、階梯狀的海岸線 | 西半邊海岸剖面 |
| D3 | 山地和河岸之外的陡坡 | 西半邊 > 56° 的簇 |
| D4 | 碎片：孤立的小丘、小島、水窪 | 西半邊數量 |
| D5 | 懸空或埋入地下的擺件、游離的城牆塊 | 西半邊佔地餘量 |
| D6 | 不可通行卻平坦、可通行卻高山 | 依邏輯類別統計的西半邊地勢 |
| D7 | 生硬可見的邊緣（一切都必須羽化） | 西半邊邊緣銳度 |
| D8 | 畫出的水與邏輯水不一致的湖盆 | 西半邊湖泊 |
| D9 | 水與貼花的 z-fighting、黑色河帶 | 西半邊重疊 |

之後 `compare.py` 用 23 個數字把候選版本與其基線做比較。結論是 `MAPCHECK_VS_BASE NOT_WORSE` 或 `WORSE`。這些數字只負責過濾。最終的裁判是人：在玩家的鏡頭視角下，拿遊戲與原版並排對照著看。

#### 7. AI 助手是怎麼工作的

<p align="center"><img src="../images/collab.jpg" alt="一位製圖大師指揮機械書吏在地圖桌前工作" width="80%"></p>

```mermaid
sequenceDiagram
    participant H as 開發者
    participant C as Claude（總監、審閱）
    participant W as Codex / Antigravity / GLM（執行者）
    participant G as 閘門
    H->>C: 目標 + 品味（像原版，要好玩）
    C->>W: 任務書：輸入（固定 sha）、允許改動的成員、閘門、完成標準
    W->>W: 在各自的任務資料夾裡建置一步
    W->>G: 執行自檢閘門，寫 REPORT + SHA256SUMS
    G-->>C: PASS / FAIL 行
    C->>C: 重跑閘門，讀 diff，看畫面
    C->>H: 整合，或帶著確切的失敗行退回
```

`out/codex_tasks/` 底下的資料夾名稱就是這些任務書。因為固定的清單和 import 都指向它們，所以我們保留了這些名稱。

## 快速開始

```bash
git clone https://github.com/chrislitality-svg/total-war-attila-map-mod-toolkit.git
cd total-war-attila-map-mod-toolkit
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pip install --no-deps -e .               # 安裝 `twkit` 命令列
pytest                                   # 僅使用合成資料，無需遊戲本體
luajit tests/lua/test_savestate.lua      # Lua 存檔狀態測試（任意 Lua 5.1 均可）
```

用 `twkit` 執行全流程各階段閘門：

```bash
twkit pack info "<path to>/data.pack"
twkit source-gate design/ --required-cols id,name,source --id-col id --ban-list design/ban.txt
twkit lua-lint path/to/campaign/scripts
twkit lua-bundle mechanics.json -o campaign/mymod_mechanics.lua
twkit step-gate before.pack after.pack --tag zz_mymod_int_units
twkit pack-check dist/ --require-type movie
twkit pins create dist/ -o dist/SHA256SUMS --base-dir dist && twkit pins verify dist/SHA256SUMS --strict-extra dist
twkit ps-gate dist/installers/
```

對你建置的戰役地圖 pack 執行地圖閘門：

```bash
python3 tools/mapcheck/mapcheck.py --x my_map.pack --out runs/mine
python3 tools/mapcheck/compare.py runs/mine/mapcheck.json runs/base/mapcheck.json
```

完整的地形流水線需要從你自己的遊戲中擷取的輸入（原版地形、基礎地圖 pack），放在 `SHA256SUMS_*` 清單期望的位置。腳本會自己找到儲存庫根目錄。要指向別處，請設定 `AUH_ROOT`；如果你的 `data.pack` 不在預設的 Steam 位置，請設定 `ATTILA_DATA_PACK`。

## 用於其他全面戰爭作品

| 部分 | 可移植性 |
|---|---|
| 手冊原則（第 00、01、05–10 章）與 `templates/` | 任何遊戲 mod |
| `twkit pack`、`twkit pack-check`、`twkit step-gate` | 任意未加密 PFH4/PFH5 pack（`--font` 使用阿提拉 `.cuf` 佈局） |
| `twkit source-gate`、`twkit pins`、`twkit ps-gate` | 任意 mod（CSV/TSV/`.loc`/文字審查、`SHA256SUMS`、Windows PS 5.1/批處理） |
| `twkit lua-bundle` | 任何有戰役 Lua 的作品（`loadstring` + `pcall` 是標準 Lua 5.1） |
| `twkit lua-lint` | 任何作品。`missing_api` 列表針對阿提拉，請按作品設定你自己的 |
| `twkit/lua/savestate` | campaign manager 把 `cm.saved_values` 存在一個字串裡的作品。請先在你的作品上執行測試 |
| 戰役地圖編譯器與地形流水線 | 阿提拉。其他作品的地圖格式相近但不同 |

## 儲存庫結構

```text
docs/handbook/    全面戰爭 Mod 工程手冊（11 章，ch.00–10）
twkit/            可安裝 CLI 與複用庫：pack、design/source_gate、lua/、db/step_gate、release/
templates/        第 1–6 階段即用模板（可行性、史料、藍圖、派工單、報告、發布檢查表）
skills/           可移植 Agent Skill（total-war-mod-engineering）
AGENTS.md         AI 程式設計助手協作守則與本地驗證命令
tools/            pack I/O、mapcheck 閘門、map11lib 海岸工具、RPFM 橋接、watchdog/
pytools/          T1–T4 格式編譯器、hexbuild、HLP、動態資源、build_mod 編排
s0/tools/         map.hex 讀寫器
ref/              ESF 解析器（CA 的 LEB128 變體與節點樹）
out/codex_tasks/  terrain v2 步驟與庫（每個工作單一個目錄，名稱被清單引用）
out/build/        步驟引用的共享庫（瓦片、法線、樹木、地標、幾何）
tests/            合成資料的 pytest 測試套件與 tests/lua/ LuaJIT 測試
docs/             架構、設計原則、示意圖與多語言譯本
```

<p align="center"><img src="../diagrams/grids.svg" alt="同一張戰役地圖的四套座標網格" width="100%"></p>

更多細節：[docs/ARCHITECTURE.md](../ARCHITECTURE.md) · [docs/DESIGN_PRINCIPLES.md](../DESIGN_PRINCIPLES.md) · [CHANGELOG.md](../../CHANGELOG.md)

## 侷限，請務必閱讀

- **`twkit/` 是整潔的部分。** 它小巧、有文件、有測試。地圖流水線是研究性質的程式碼，由人和 AI 在時間壓力下一起寫成。註解有一部分是中文，很多模組帶有輪次後綴（`_r4`、`_d10`）。清單固定的是最新一輪。
- **地圖常數屬於我們自己的地圖。** 地圖大小是 2040×880 個六角格，東部從六角格第 940 欄開始。方法是通用的，數字不是。
- **在阿提拉上驗證過。** 開發在 Feral 的 macOS 版上進行（《天下大同》首個公開測試版目前亦發布於 macOS），而 `twkit ps-gate` 等 Windows 打包閘門則是為後續 Windows 版準備的。手冊的每個條目都寫明適用範圍。對「其他作品裡大概也一樣」這種說法，請當作待驗證的假設。
- 沒有從遊戲中取得的輸入，地形流水線無法端到端執行，而這些輸入我們不能提供。
- 這個 mod 自己的機制、資料表和文字不在這裡。`twkit` 只收通用的部分，並且已改寫成可用於任何 mod。

## 參與貢獻

歡迎提交 Pull Request，也歡迎依同樣格式（症狀、原因、修正、驗證、適用範圍）補充手冊條目。請閱讀 [CONTRIBUTING.md](../../CONTRIBUTING.md)。簡單說：每個 PR 只改一件事，測試通過，地圖步驟保持確定性並附上閘門輸出，不含遊戲資料。

## 致謝

- [CampaignMapToolkit / CAIME](https://github.com/TW-Campaign-Map-Modding-Team/CampaignMapToolkit)，我們的 T2–T4 工具是把它的匯出器移植到 Python 的成果。參見 [NOTICE](../../NOTICE)。
- [RPFM](https://github.com/Frodo45127/rpfm)，用於 pack 和資料庫工作，並用來交叉核對 HLP 版面。
- Creative Assembly 與 Feral Interactive，感謝《全面戰爭：阿提拉》。這是非官方的同人專案，與他們沒有關聯，也未獲他們認可。

## 授權

見 [LICENSE](../../LICENSE) / [NOTICE](../../NOTICE)。

## 聯絡方式

維護者：**harrypotermac@gmail.com**。資安問題請寄電子郵件，不要公開提 issue（見 [SECURITY.md](../../SECURITY.md)）。
