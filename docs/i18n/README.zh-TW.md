<p align="center"><img src="../images/hero.jpg" alt="帶六角網格的東亞水墨戰役地圖" width="100%"></p>

<h1 align="center">天下大同 · 工具鏈</h1>

<p align="center"><b>用 AI 協作把《全面戰爭：阿提拉》大戰役地圖重建為公元 395 年東亞的整套程式碼。</b><br>
格式編譯器、確定性地形流水線、以原版為標尺的質量閘門。</p>

<p align="center">
  <a href="../../README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <b>繁體中文</b> ·
  <a href="README.ja.md">日本語</a> · <a href="README.ko.md">한국어</a> · <a href="README.ru.md">Русский</a>
</p>

---

## 這是什麼

《天下大同》是《全面戰爭：阿提拉》的免費 mod，把東亞加進了大戰役地圖：西起塔里木盆地，東到日本，有新的州郡、河流、山脈、道路、關隘和長城。一名開發者和多個 AI 程式設計助手（Claude、Codex、Antigravity、GLM）一起，約 40 天做成。

本儲存庫是這張地圖背後的**程式碼**：

| 部分 | 做什麼 | 位置 |
|---|---|---|
| **格式編譯器** | 讀、寫、重新生成戰役地圖的各種二進位制檔案：`map.hex`、`map_data.esf`、`pathfinding.ppd`、`hlp_data.esf`、`borders.pbd`、`trade_routes.ptd`、lookup TGA、`dynamic_resources.esf`。與零售版檔案逐位元組迴環一致。 | [`pytools/`](../../pytools)、[`s0/tools/maphex.py`](../../s0/tools/maphex.py)、[`ref/esf_v2.py`](../../ref/esf_v2.py) |
| **包工具** | PFH4 `.pack` 讀寫、包型別閘門、RPFM 服務橋接 | [`tools/pack.py`](../../tools/pack.py) |
| **地形流水線 v2** | 高度 → 派生層 → 水 → 路與河 → 森林、地表、積雪、海色 → 統一重算一次邏輯。每一步都是“包進包出”、結果確定。 | [`out/codex_tasks/terrain_v2/`](../../out/codex_tasks/terrain_v2) |
| **mapcheck** | 九個地圖缺陷檢測器（D1–D9），全部以同一張圖未改動的原版半邊標定 | [`tools/mapcheck/`](../../tools/mapcheck) |

> **不含任何遊戲檔案，以後也不會包含。** 所有工具都讀取*你自己安裝的*阿提拉。打包檔案、解包素材和建置產物由 `.gitignore`、CI 測試和金鑰掃描三道關擋住。

<p align="center"><img src="../diagrams/pipeline.svg" alt="流水線總覽" width="100%"></p>

## 乾貨：我們是怎麼做的

我們手上沒有只能在 Windows 跑的 Assembly Kit DLL，於是用 Python 重寫了整條工具鏈，把地圖當成**建置產物**來對待。下面這些思路對任何遊戲 mod 都適用，對大部分程式碼由 AI 寫的專案也適用。

### 1. 原版就是尺子
地圖西半邊與遊戲原版**逐位元組相同**。每個檢測器都要調到西半邊得零分。哪個檢測器在原版上報錯，就說明它自己沒標定好，這次執行直接以 `WEST_FAIL` 失敗，而不是放過一個假的“透過”。東邊新生成的部分必須和西邊原版考出一樣的分。每千格陸地的樹數、按緯度的雪線、山體貼花間距、按離岸距離的海色，這些數值都是**在原版上量出來**的，不是猜的。

<p align="center"><img src="../images/ruler.jpg" alt="用尺和規丈量一半原版一半新繪的地圖" width="80%"></p>

### 2. 包進包出，結果確定
每一步只讀一個包、寫一個包。步驟要宣告自己可以改哪些成員，閘門 `G1 MEMBERS` 證明其餘成員一個位元組都沒動。不用時鐘，不用無種子隨機數：同樣的輸入跑兩遍，sha256 必須一樣。輸入檔案用 `SHA256SUMS_*` 釘住。任何功能都能關掉，關掉後輸出逐位元組不變，所以出了問題可以**二分查詢**。

### 3. 先有河谷，再起群山
高度場從**河谷骨架**長出來：先鋪河流和道路，再在它們之間抬起山脈。每條河都嚴格往低處刻，河谷剖面用原版量出的形狀。城池地基、奇觀地基原樣凍結。邏輯和美術保持一致：不可通行的格子要看起來像山，可通行的格子不能像高山（檢測器 D6）。

```mermaid
flowchart LR
    A[設計表<br/>河流 · 道路 · 關隘] --> B[河谷骨架]
    B --> C[谷間起山<br/>平滑山腳 · 柔和山脊]
    C --> D[河道下切<br/>原版河谷剖面]
    D --> E[凍結城池、奇觀、湖盆]
    E --> F[派生法線、LQ、CHMF<br/>新山脊上放山體貼花]
    F --> G{mapcheck D1–D9<br/>對照原版西半邊}
    G -- 不比底包差 --> H[下一步]
    G -- 變差 --> X[撤回本步並報告]
```

### 4. 邏輯只重算一次
水、渡口、道路、山脊都會改邏輯格。它們一律只寫**掩碼**，最後由 `logic_regen_step.py` 統一重算一次尋路、map_data 和 AI 高層尋路。以前每個步驟各自重算、互相覆蓋，造成了一長串崩潰和過期尋路，這樣做之後才解決。

### 5. 道路是圖論問題
`road_logic.py` 只保留成對的路邊，剪掉斷頭支路，去掉重複連線，再按陸塊用多源 Dijkstra 把每組城池連起來。代價包括坡度，靠近已有道路要加罰（避免平行重複），靠近別國城池也要加罰。大河算作海，只能在渡口過。小河由 `plan_rivers.py` 用原版 2×2 河段拼成**順坡而下的樹**。

### 6. 先過閘門，再給人看

<p align="center"><img src="../images/gates.jpg" alt="城門口的守衛逐卷驗圖" width="80%"></p>

| 檢測器 | 抓什麼 |
|---|---|
| D1 | 沙漠或亞熱帶地面上的雪 |
| D2 | 臺階狀鋸齒海岸 |
| D3 | 山體與水邊以外的陡坡 |
| D4 | 孤立土包、碎島、積水等碎片 |
| D5 | 懸空或埋地的物件、孤立的長城段 |
| D6 | 不可通行卻像平地、可通行卻像高山 |
| D7 | 生硬的可見邊界（都要羽化） |
| D8 | 湖盆畫出的水與邏輯水不一致 |
| D9 | 水面與貼花穿插、河面黑條 |

`compare.py` 拿候選包和底包逐項比較 23 個數值，結論是 `NOT_WORSE` 或 `WORSE`。數字只負責過濾，最終由人在玩家視角、和原版並排來看。

### 7. 人與 AI 怎麼分工

<p align="center"><img src="../images/collab.jpg" alt="製圖師指揮機關木人繪製地圖" width="80%"></p>

```mermaid
sequenceDiagram
    participant H as 開發者
    participant C as Claude（指揮、驗收）
    participant W as Codex / Antigravity / GLM（執行）
    participant G as 閘門
    H->>C: 目標與品味（像原版、好玩）
    C->>W: 任務書：釘死的輸入、可改的成員、閘門、完成標準
    W->>W: 在自己的任務目錄裡寫步驟
    W->>G: 跑自檢閘門，寫 REPORT 和 SHA256SUMS
    G-->>C: PASS / FAIL
    C->>C: 重跑閘門、讀 diff、看截幀
    C->>H: 合入，或帶著失敗的那一行退回
```

`out/codex_tasks/` 下的目錄名就是當年的任務單。清單和 import 都指向這些名字，所以保留原名。

## 快速上手

```bash
git clone https://github.com/chrislitality-svg/all-under-heaven-toolkit.git
cd all-under-heaven-toolkit
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest
```

完整的地形流水線需要從你自己的遊戲裡提取的輸入，放到 `SHA256SUMS_*` 指定的位置。指令碼會自己找儲存庫根目錄。要指向別處就設 `AUH_ROOT`；`data.pack` 不在預設 Steam 位置時設 `ATTILA_DATA_PACK`。

<p align="center"><img src="../diagrams/grids.svg" alt="一張圖的四套座標" width="100%"></p>

## 侷限

- 這是研究型程式碼：趕工期間由人和 AI 一起寫成，註釋有一部分是中文，很多模組帶輪次後綴（`_r4`、`_d10`），以清單釘住的最新一輪為準。
- 常數是為我們這張圖調的（2040×880 格，東部從第 940 列開始）。方法通用，數值不通用。
- 只支援阿提拉。
- 沒有遊戲提取出的輸入，地形流水線沒法從頭跑到尾，而這些輸入我們不能分發。
- 本次不含 mod 內容（Lua、資料庫表、文字），以後可能另行釋出。

## 參與貢獻

歡迎提 Pull Request，請先讀 [CONTRIBUTING.md](../../CONTRIBUTING.md)。

## 許可與聯絡

許可見 [LICENSE](../../LICENSE) 與 [NOTICE](../../NOTICE)。維護者郵箱：**harrypotermac@gmail.com**。安全問題請發郵件，不要開公開 issue。
