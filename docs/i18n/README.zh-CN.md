<p align="center">
  <img src="../images/hero.jpg" alt="带淡淡六角网格的东亚水墨战役地图" width="100%">
</p>

<h1 align="center">Total War: ATTILA 地图 Mod 工具链</h1>

<p align="center">
  <b>像做软件一样做全面战争 mod。</b><br>
  一本手册、可复用的代码和一份完整案例：可复现的构建、离线闸门、相互隔离的脚本，<br>
  一切都以原版为标尺。经验来自我们为《全面战争：阿提拉》加入东亚的过程。
</p>

<p align="center">
  <a href="../../README.md">English</a> ·
  <b>简体中文</b> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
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

## 这是什么

小型全面战争 mod 靠手工就能做：打开一个 pack，改几行，启动游戏，看一眼。大型 mod 很快就超出这种做法。一旦有了新地图、脚本机制、成百上千个单位、多语言文本，还有好几个人（或 AI 代理）同时开工，同样的三件事会反复出问题：

- **没人说得清构建里有什么。** 某个 pack 被就地改过。修好一处的那次改动弄坏了另一处，却没人知道是哪次改动。
- **游戏是唯一的测试。** 每次检查都要启动一次、过一次加载画面、再有人盯着看，结果问题都由玩家发现。
- **修复留不住。** 同一个坑每隔几周就回来，每次又被另一个人撞上。

这个仓库记录了我们在制作《*[天下大同](#案例研究天下大同)*》时如何走出这个困境。《天下大同》是一个免费的阿提拉 mod，加入了公元 395 年的东亚。仓库分四层：

| 层 | 内容 | 适合谁 |
|---|---|---|
| **[手册](../handbook/README.md)** | 十一章，约 200 个坑，覆盖完整六阶段生命周期。每个条目都写明症状、根因、修复、验证和适用范围。 | 所有做全面战争 mod 的人 |
| **[`twkit/`](../../twkit/README.md)** | 可安装 CLI 与复用库：PFH4/PFH5 包读写、史料溯源/禁词审查、突破 64 KB 的 Lua 存档、隔离打包与静态检查、DB 增量闸门、多包冲突检测、`SHA256SUMS` 校验与 PS 5.1 发布闸门。 | 有脚本、数据与发布需求的作者 |
| **[模板](../../templates/README.md) 与 [Skill](../../skills/total-war-mod-engineering/SKILL.md)** | 覆盖可行性调研、史料审核、蓝图、派工单、交付报告、发布检查表的即用模板与 AI 代理技能。 | 团队与 AI 协同流水线 |
| **战役地图流水线** | 每种战役地图二进制文件的编译器、确定性的地形流水线，以及九个以原版标定的地图检测器。 | 做地图的人 |

> **不含任何游戏文件，以后也不会包含。** 所有工具都读取*你自己的*安装目录。pack、解包素材和构建产物由 `.gitignore`、一个 CI 测试和一次密钥扫描挡住。

## 生命周期

大型 mod 是一条完整的六阶段工程流水线：先调研可行性与审核史料，再切分四条并行生产管线，最后单总控合包与分层测试。

```mermaid
flowchart LR
    P1[1. 可行性调研<br/><i>ch.00 · pack</i>] --> P2[2. 史料收集与审核<br/><i>ch.05 · source-gate</i>]
    P2 --> P3[3. 蓝图与数值设计<br/><i>势力 · 数值 · 地图规划</i>]
    P3 --> P4[4. 四条并行管线<br/><i>地图 · 2D/UI · 3D · 数据/Lua</i>]
    P4 --> P5[5. 审核、合包与打包<br/><i>step/pack/pins/ps-gate</i>]
    P5 --> P6[6. L0–L6 测试与发布<br/><i>ch.07 · ch.08</i>]
    P6 -. 经验固化为离线闸门 .-> P1
```

| 阶段 | 进入下一阶段前的闸门 | 本仓库工具与模板 |
|---|---|---|
| 1. 可行性调研 | 探明引擎硬限、完成格式字节级往返、实测原版基线数据 | [`twkit.pack`](../../twkit/pack.py), [`01-feasibility-study.md`](../../templates/01-feasibility-study.md) |
| 2. 史料收集与审核 | 有效行逐行带出处、零谥号/年代错乱词、存疑条目显式标 `to_verify` | [`twkit.design.source_gate`](../../twkit/design/source_gate.py), [`02-historical-audit.md`](../../templates/02-historical-audit.md) |
| 3. 蓝图与数值设计 | 势力、兵种数值、机制规格、美术清单、路网与水系图全部带原版对标基准 | [`03-design-spec.md`](../../templates/03-design-spec.md), [`04-work-order-brief.md`](../../templates/04-work-order-brief.md) |
| 4A–C. 地图、2D 与 3D | 逻辑与原版对照区零偏差（`mapcheck`）；1× 图标与 3D 兵模在同机位与原版并排对照 | [`tools/mapcheck/`](../../tools/mapcheck), [`pytools/`](../../pytools), [`ref/esf_v2.py`](../../ref/esf_v2.py) |
| 4D. 数据、Lua 与文本 | 带 tag 增量表、Lua 静态检查零报错、`loadstring+pcall` 隔离、`svchunk`、`.cuf` 字形齐备 | [`twkit.lua`](../../twkit/lua/README.md), [`twkit.db.step_gate`](../../twkit/db/step_gate.py) |
| 5. 审核、合包与打包 | 单总控串行合包、`SHA256SUMS` 锁定、零同路径覆盖冲突、PS 5.1/Batch 安装脚本过检 | [`twkit.release`](../../twkit/release/README.md), [`tools/pack_type_gate.py`](../../tools/pack_type_gate.py) |
| 6. L0–L6 测试与发布 | L0–L3 离线全绿、L4–L5 安静环境下游戏实测对比原版、L6 人工审美观片、干净机装卸验证 | [`tests/`](../../tests), [`tools/watchdog/`](../../tools/watchdog), [`07-release-checklist.md`](../../templates/07-release-checklist.md) |

这一切背后的七条原则见[第 01 章](../handbook/01-lifecycle.md)。

## 大型 mod 都会遇到的五个问题

### 1. 长战役会忘记自己的状态

`cm:set_saved_value()` 把所有值放进**一个字符串**，存档用 16 位保存它的长度。mod 的状态一旦超过 65,535 字节，读档就会重置所有脚本机制，而且没有任何报错。玩家只会反馈说：mod 在第 70 回合后就不工作了。

[`twkit/lua/savestate/svchunk.lua`](../../twkit/lua/savestate) 把这个字符串拆成每块最多 30 KB 的数据块来保存，读档时再拼回去。旧存档仍可读取。某一块损坏时，已经解析成功的内容都会保留。[`svprune.lua`](../../twkit/lua/savestate/svprune.lua) 则防止角色死后，按角色生成的 key 不断堆积。

```lua
local svchunk = require("svchunk")
svchunk.install(cm, { prefix = "mymod_sv_", log = out })
```

CI 测试先用一个模拟的 campaign manager **复现这个 bug**，它像 16 位字段那样让长度回绕；然后演示 110 KB 的状态经过一次存档和读档后完好无损。

### 2. 一个脚本错误拖垮所有机制

所有战役脚本共用一个 Lua 状态，所以加载时的一个错误就可能让整个文件停摆。[`twkit/lua/bundle.py`](../../twkit/lua/bundle.py) 把每个机制包进各自的 `loadstring` + `pcall`。坏掉的模块只记一行日志，其余照常运行。功能开关关闭时，输出**字节一致**，所以只要翻转一个环境变量，就能二分定位回归。

```bash
python -m twkit.lua.bundle mechanics.json -o campaign/mymod_mechanics.lua
# BUNDLE_DONE 3f9a1c2e campaign/mymod_mechanics.lua (48210 bytes)
```

### 3. “成功”却什么都没做的引擎调用

`pcall` 返回 true 说明不了什么：引擎可能忽略了这次调用，或者该方法在这个游戏里根本不存在。[`twkit/lua/lint.py`](../../twkit/lua/lint.py) 在离线时抓出静态可查的部分：目标版本里缺失的调用、没有受保护调用的监听器、重复注册的同一监听器、随角色或随回合增长的存档 key，以及游戏的 Lua 版本处理不好的字符串模式。运行时的部分见[第 03 章](../handbook/03-campaign-scripting.md)：在探针里把每次调用读回来验证。

### 4. 悄悄互相破坏的构建步骤

当两个步骤改同一张表时，由加载顺序决定谁的改动生效。一行指向无人定义的势力 key 的数据，可能在游戏构建战役时导致崩溃，而这离添加那一行的步骤已经很远。[`twkit/db/step_gate.py`](../../twkit/db/step_gate.py) 把每一步都当作“包进、包出”来检查：这一步不得删除或修改已有的任何内容，每个新文件都必须带这一步的标签，每个被引用的 key 都必须存在，每个新字符都必须在字体里有字形。

```bash
python -m twkit.db.step_gate base.pack out.pack --tag zz_mymod_int_factions \
    --key-prefix mymod_fact_ --ref-pack "<game>/data/data.pack"
```

### 5. 看起来对、玩起来错的地图，或者相反

战役地图由一组逻辑文件（区域、高度、可通行性、寻路）和上面的美术层组成。两者对不上时，就会出现能走过去的山、走不过去的平地，以及卡在河边的 AI 军队。下面的地图流水线让两层保持同步。它用九个检测器，把新地图与同一张地图中未改动的原版部分对比检查。

## 案例研究：天下大同

《天下大同》是《**全面战争：阿提拉**》的免费 mod。它在战役地图上加入东亚，西起塔里木盆地，东到日本，有新的省份、河流、山脉、道路、关隘和长城。一名开发者在约 40 天内完成，期间和多个 AI 编程助手（Claude、Codex、Antigravity、GLM）合作。手册里的大部分内容都是在做它的过程中学到的。下面的地图流水线是它最大的一块代码。

> **想直接体验模组本身？** 前往 [all-under-heaven-release](https://github.com/chrislitality-svg/all-under-heaven-release/releases) 下载 macOS 测试版安装包，或在 [huyicun.cloud/theword](https://www.huyicun.cloud/theword/) 查看开发日志。

| 部分 | 做什么 | 位置 |
|---|---|---|
| **格式编译器** | 读、写、重新生成战役地图的各种二进制文件：`map.hex`、`map_data.esf`、`pathfinding.ppd`、`hlp_data.esf`、`borders.pbd`、`trade_routes.ptd`、lookup TGA、`dynamic_resources.esf`。与零售版文件逐字节回环一致。 | [`pytools/`](../../pytools), [`s0/tools/maphex.py`](../../s0/tools/maphex.py), [`ref/esf_v2.py`](../../ref/esf_v2.py) |
| **包工具** | PFH4 `.pack` 读写器、包类型闸门、RPFM 服务桥接。 | [`tools/pack.py`](../../tools/pack.py), [`tools/rpfm_mcp.py`](../../tools/rpfm_mcp.py) |
| **地形流水线 v2** | 高度 → 派生层 → 水 → 道路与河流 → 森林、地表、积雪与海色 → 统一做一次逻辑重建。每一步都是确定性的：包进、包出。 | [`out/codex_tasks/terrain_v2/`](../../out/codex_tasks/terrain_v2) |
| **mapcheck** | 九个地图缺陷检测器（D1–D9）。每个都以同一张图未改动的原版半边标定。 | [`tools/mapcheck/`](../../tools/mapcheck) |
| **海岸与湖泊辅助工具** | 海岸线、弯曲的湖泊图块、alpha 湖泊、pack 收尾。 | [`tools/map11lib/`](../../tools/map11lib) |

<p align="center"><img src="../diagrams/pipeline.svg" alt="流水线总览：输入、逻辑层、地形 v2 各步骤、闸门、发布路径" width="100%"></p>

### 地图流水线如何运作

#### 1. 原版就是标尺

我们地图的西半边与发行版游戏**字节一致**。每个地图检测器的调校目标，都是让这一半得零分。一个检测器若把原版那半边标成有问题，就是检测器错了，运行会以 `WEST_FAIL` 失败，而不是交出一个虚假的通过。生成出来的东半边，得分必须和原版西半边一样。像*每 1000 个陆地图块的树木数*、*随纬度变化的雪线*、*山体贴花间距*、*海色随离岸距离的变化*这类数值，都是**在原版上测出来的**，然后再复现出来，没有一个是猜的。

<p align="center"><img src="../images/ruler.jpg" alt="一把尺子和圆规，在量一张分成原版半边与新增半边的地图" width="80%"></p>

#### 2. 包进、包出，保持确定

```text
heights_derive_step.py BASE.pack HEIGHTS.npy OUT.pack
  Deterministic: no clock, no unseeded randomness; same inputs -> byte-identical OUT (run twice, compare sha).
  Members written: lf_height_map.dds, lf_height_map_lq.dds, lf_normal.dds, terrain.tile_list ...
  (everything else is copied byte for byte, member order and timestamps kept)
```

每一步都列出自己可以改动的成员。一道闸门（`G1 MEMBERS`）证明没有别的东西被动过。输入用 `SHA256SUMS_*` 清单固定。出现 bug 时，你可以**二分定位**：任何一步都能关掉，关掉之后的输出与没有这一步的运行字节一致。

#### 3. 先有山谷，山脉夹在其间

高度场从一个**山谷骨架**长出来。先布置河流和道路，再在它们之间抬起山脉。每条河都严格向下游切出，剖面采用在原版上测得的山谷剖面。城镇地基和奇观地基被精确冻结。逻辑与美术保持同步：不可通行的六角格看起来像山，可通行的则不像（检测器 D6，*误导性地形*）。

```mermaid
flowchart LR
    A[设计表<br/>河流 · 道路 · 关隘] --> B[山谷骨架]
    B --> C[山谷之间的山脉<br/>平滑取大的山脚, 柔和山脊]
    C --> D[河流向下游切出<br/>原版山谷剖面]
    D --> E[冻结城镇, 奇观,<br/>湖盆]
    E --> F[推导法线, LQ, CHMF,<br/>在新山脊上放山体贴花]
    F --> G{mapcheck D1–D9<br/>对比原版西半边}
    G -- NOT_WORSE --> H[下一个槽位]
    G -- WORSE --> X[回退此步并报告]
```

#### 4. 逻辑只重建一次，而不是十次

水、浅滩、道路和山脊都会改动逻辑六角格。这些步骤都只写**掩码**。最后由唯一的 `logic_regen_step.py` 把 `pathfinding.ppd`、`map_data.esf` 和 AI 的高层寻路器一次性重建。此前每个步骤各自重建逻辑、互相覆盖，造成了一连串崩溃和过期的寻路数据，这个做法终结了它们。

#### 5. 道路是图问题

`road_logic.py` 读取道路边掩码，只保留成对的边。它修剪断头的支线、去掉重复连接，然后对每块陆地上的每个城镇群，用多源 Dijkstra 把它们连起来。代价是坡度，再加上靠近已有道路时的惩罚（不要并行重复）和靠近外势力城镇时的惩罚。大河按海处理，道路只能在浅滩处过河。`plan_rivers.py` 把小河建成**由原版 2×2 河流块组成的下坡树**：每个逻辑六角格一块，端口朝向六角格的方向。

#### 6. 先过闸门，再用眼睛看

<p align="center"><img src="../images/gates.jpg" alt="城门前，守卫在检查地图卷轴" width="80%"></p>

| 检测器 | 抓什么 | 原版标定 |
|---|---|---|
| D1 | 沙漠或亚热带地面上的雪 | 西半边沙漠：0 个雪簇 |
| D2 | 锯齿状、阶梯状的海岸线 | 西半边海岸剖面 |
| D3 | 山地和河岸之外的陡坡 | 西半边 > 56° 的簇 |
| D4 | 碎片：孤立的小丘、小岛、水洼 | 西半边数量 |
| D5 | 悬空或埋入地下的摆件、游离的城墙块 | 西半边占地余量 |
| D6 | 不可通行却平坦、可通行却高山 | 按逻辑类别统计的西半边地势 |
| D7 | 生硬可见的边缘（一切都必须羽化） | 西半边边缘锐度 |
| D8 | 画出的水与逻辑水不一致的湖盆 | 西半边湖泊 |
| D9 | 水与贴花的 z-fighting、黑色河带 | 西半边重叠 |

之后 `compare.py` 用 23 个数字把候选版本与其基线做比较。结论是 `MAPCHECK_VS_BASE NOT_WORSE` 或 `WORSE`。这些数字只负责过滤。最终的裁判是人：在玩家的镜头视角下，拿游戏与原版并排对照着看。

#### 7. AI 助手是怎么工作的

<p align="center"><img src="../images/collab.jpg" alt="一位制图大师指挥机械书吏在地图桌前工作" width="80%"></p>

```mermaid
sequenceDiagram
    participant H as 开发者
    participant C as Claude（总监、审阅）
    participant W as Codex / Antigravity / GLM（执行者）
    participant G as 闸门
    H->>C: 目标 + 品味（像原版，要好玩）
    C->>W: 任务书：输入（固定 sha）、允许改动的成员、闸门、完成标准
    W->>W: 在各自的任务文件夹里构建一步
    W->>G: 运行自检闸门，写 REPORT + SHA256SUMS
    G-->>C: PASS / FAIL 行
    C->>C: 重跑闸门，读 diff，看画面
    C->>H: 集成，或带着确切的失败行退回
```

`out/codex_tasks/` 下的文件夹名就是这些任务书。因为固定的清单和 import 都指向它们，所以我们保留了这些名字。

## 快速开始

```bash
git clone https://github.com/chrislitality-svg/total-war-attila-map-mod-toolkit.git
cd total-war-attila-map-mod-toolkit
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pip install --no-deps -e .               # 安装 `twkit` 命令行
pytest                                   # 仅使用合成数据，无需游戏本体
luajit tests/lua/test_savestate.lua      # Lua 存档状态测试（任意 Lua 5.1 均可）
```

用 `twkit` 运行全流程各阶段闸门：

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

对你构建的战役地图 pack 运行地图闸门：

```bash
python3 tools/mapcheck/mapcheck.py --x my_map.pack --out runs/mine
python3 tools/mapcheck/compare.py runs/mine/mapcheck.json runs/base/mapcheck.json
```

完整的地形流水线需要从你自己的游戏中提取的输入（原版地形、基础地图 pack），放在 `SHA256SUMS_*` 清单期望的位置。脚本会自己找到仓库根目录。要指向别处，请设置 `AUH_ROOT`；如果你的 `data.pack` 不在默认的 Steam 位置，请设置 `ATTILA_DATA_PACK`。

## 用于其他全面战争作品

| 部分 | 可移植性 |
|---|---|
| 手册原则（第 00、01、05–10 章）与 `templates/` | 任何游戏 mod |
| `twkit pack`、`twkit pack-check`、`twkit step-gate` | 任意未加密 PFH4/PFH5 pack（`--font` 使用阿提拉 `.cuf` 布局） |
| `twkit source-gate`、`twkit pins`、`twkit ps-gate` | 任意 mod（CSV/TSV/`.loc`/文本审查、`SHA256SUMS`、Windows PS 5.1/批处理） |
| `twkit lua-bundle` | 任何有战役 Lua 的作品（`loadstring` + `pcall` 是标准 Lua 5.1） |
| `twkit lua-lint` | 任何作品。`missing_api` 列表针对阿提拉，请按作品设置你自己的 |
| `twkit/lua/savestate` | campaign manager 把 `cm.saved_values` 存在一个字符串里的作品。请先在你的作品上运行测试 |
| 战役地图编译器与地形流水线 | 阿提拉。其他作品的地图格式相近但不同 |

## 仓库结构

```text
docs/handbook/    全面战争 Mod 工程手册（11 章，ch.00–10）
twkit/            可安装 CLI 与复用库：pack、design/source_gate、lua/、db/step_gate、release/
templates/        第 1–6 阶段即用模板（可行性、史料、蓝图、派工单、报告、发布检查表）
skills/           可移植 Agent Skill（total-war-mod-engineering）
AGENTS.md         AI 编程助手协作守则与本地验证命令
tools/            pack I/O、mapcheck 闸门、map11lib 海岸工具、RPFM 桥接、watchdog/
pytools/          T1–T4 格式编译器、hexbuild、HLP、动态资源、build_mod 编排
s0/tools/         map.hex 读写器
ref/              ESF 解析器（CA 的 LEB128 变体与节点树）
out/codex_tasks/  terrain v2 步骤与库（每个工作单一个目录，名称被清单引用）
out/build/        步骤引用的共享库（瓦片、法线、树木、地标、几何）
tests/            合成数据的 pytest 测试套件与 tests/lua/ LuaJIT 测试
docs/             架构、设计原则、示意图与多语言译本
```

<p align="center"><img src="../diagrams/grids.svg" alt="同一张战役地图的四套坐标网格" width="100%"></p>

更多细节：[docs/ARCHITECTURE.md](../ARCHITECTURE.md) · [docs/DESIGN_PRINCIPLES.md](../DESIGN_PRINCIPLES.md) · [CHANGELOG.md](../../CHANGELOG.md)

## 局限，请务必阅读

- **`twkit/` 是整洁的部分。** 它小巧、有文档、有测试。地图流水线是研究性质的代码，由人和 AI 在时间压力下一起写成。注释一部分是中文，很多模块带有轮次后缀（`_r4`、`_d10`）。清单固定的是最新一轮。
- **地图常数属于我们自己的地图。** 地图大小是 2040×880 个六角格，东部从六角格第 940 列开始。方法是通用的，数字不是。
- **在阿提拉上验证过。** 开发在 Feral 的 macOS 版上进行（《天下大同》首个公开测试版当前也发布于 macOS），而 `twkit ps-gate` 等 Windows 打包闸门则是为后续 Windows 版准备的。手册的每个条目都写明适用范围。对“其他作品里大概也一样”这种说法，请当作待验证的假设。
- 没有从游戏中得到的输入，地形流水线无法端到端运行，而这些输入我们不能提供。
- 这个 mod 自己的机制、数据表和文本不在这里。`twkit` 只收通用的部分，并且已改写成可用于任何 mod。

## 参与贡献

欢迎提交 Pull Request，也欢迎按同样格式（症状、原因、修复、验证、适用范围）补充手册条目。请阅读 [CONTRIBUTING.md](../../CONTRIBUTING.md)。简单说：每个 PR 只改一件事，测试通过，地图步骤保持确定性并附上闸门输出，不含游戏数据。

## 致谢

- [CampaignMapToolkit / CAIME](https://github.com/TW-Campaign-Map-Modding-Team/CampaignMapToolkit)，我们的 T2–T4 工具是把它的导出器移植到 Python 的结果。参见 [NOTICE](../../NOTICE)。
- [RPFM](https://github.com/Frodo45127/rpfm)，用于 pack 和数据库工作，并用来交叉核对 HLP 布局。
- Creative Assembly 与 Feral Interactive，感谢《全面战争：阿提拉》。这是非官方的同人项目，与他们没有关联，也未获他们认可。

## 许可证

见 [LICENSE](../../LICENSE) / [NOTICE](../../NOTICE)。

## 联系方式

维护者：**harrypotermac@gmail.com**。安全问题请发邮件，不要公开提 issue（见 [SECURITY.md](../../SECURITY.md)）。
