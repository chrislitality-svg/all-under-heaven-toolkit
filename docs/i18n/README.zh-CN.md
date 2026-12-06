<p align="center"><img src="../images/hero.jpg" alt="带六角网格的东亚水墨战役地图" width="100%"></p>

<h1 align="center">天下大同 · 工具链</h1>

<p align="center"><b>用 AI 协作把《全面战争：阿提拉》大战役地图重建为公元 395 年东亚的整套代码。</b><br>
格式编译器、确定性地形流水线、以原版为标尺的质量闸门。</p>

<p align="center">
  <a href="../../README.md">English</a> · <b>简体中文</b> · <a href="README.zh-TW.md">繁體中文</a> ·
  <a href="README.ja.md">日本語</a> · <a href="README.ko.md">한국어</a> · <a href="README.ru.md">Русский</a>
</p>

---

## 这是什么

《天下大同》是《全面战争：阿提拉》的免费 mod，把东亚加进了大战役地图：西起塔里木盆地，东到日本，有新的州郡、河流、山脉、道路、关隘和长城。一名开发者和多个 AI 编程助手（Claude、Codex、Antigravity、GLM）一起，约 40 天做成。

本仓库是这张地图背后的**代码**：

| 部分 | 做什么 | 位置 |
|---|---|---|
| **格式编译器** | 读、写、重新生成战役地图的各种二进制文件：`map.hex`、`map_data.esf`、`pathfinding.ppd`、`hlp_data.esf`、`borders.pbd`、`trade_routes.ptd`、lookup TGA、`dynamic_resources.esf`。与零售版文件逐字节回环一致。 | [`pytools/`](../../pytools)、[`s0/tools/maphex.py`](../../s0/tools/maphex.py)、[`ref/esf_v2.py`](../../ref/esf_v2.py) |
| **包工具** | PFH4 `.pack` 读写、包类型闸门、RPFM 服务桥接 | [`tools/pack.py`](../../tools/pack.py) |
| **地形流水线 v2** | 高度 → 派生层 → 水 → 路与河 → 森林、地表、积雪、海色 → 统一重算一次逻辑。每一步都是“包进包出”、结果确定。 | [`out/codex_tasks/terrain_v2/`](../../out/codex_tasks/terrain_v2) |
| **mapcheck** | 九个地图缺陷检测器（D1–D9），全部以同一张图未改动的原版半边标定 | [`tools/mapcheck/`](../../tools/mapcheck) |

> **不含任何游戏文件，以后也不会包含。** 所有工具都读取*你自己安装的*阿提拉。打包文件、解包素材和构建产物由 `.gitignore`、CI 测试和密钥扫描三道关挡住。

<p align="center"><img src="../diagrams/pipeline.svg" alt="流水线总览" width="100%"></p>

## 干货：我们是怎么做的

我们手上没有只能在 Windows 跑的 Assembly Kit DLL，于是用 Python 重写了整条工具链，把地图当成**构建产物**来对待。下面这些思路对任何游戏 mod 都适用，对大部分代码由 AI 写的项目也适用。

### 1. 原版就是尺子
地图西半边与游戏原版**逐字节相同**。每个检测器都要调到西半边得零分。哪个检测器在原版上报错，就说明它自己没标定好，这次运行直接以 `WEST_FAIL` 失败，而不是放过一个假的“通过”。东边新生成的部分必须和西边原版考出一样的分。每千格陆地的树数、按纬度的雪线、山体贴花间距、按离岸距离的海色，这些数值都是**在原版上量出来**的，不是猜的。

<p align="center"><img src="../images/ruler.jpg" alt="用尺和规丈量一半原版一半新绘的地图" width="80%"></p>

### 2. 包进包出，结果确定
每一步只读一个包、写一个包。步骤要声明自己可以改哪些成员，闸门 `G1 MEMBERS` 证明其余成员一个字节都没动。不用时钟，不用无种子随机数：同样的输入跑两遍，sha256 必须一样。输入文件用 `SHA256SUMS_*` 钉住。任何功能都能关掉，关掉后输出逐字节不变，所以出了问题可以**二分查找**。

### 3. 先有河谷，再起群山
高度场从**河谷骨架**长出来：先铺河流和道路，再在它们之间抬起山脉。每条河都严格往低处刻，河谷剖面用原版量出的形状。城池地基、奇观地基原样冻结。逻辑和美术保持一致：不可通行的格子要看起来像山，可通行的格子不能像高山（检测器 D6）。

```mermaid
flowchart LR
    A[设计表<br/>河流 · 道路 · 关隘] --> B[河谷骨架]
    B --> C[谷间起山<br/>平滑山脚 · 柔和山脊]
    C --> D[河道下切<br/>原版河谷剖面]
    D --> E[冻结城池、奇观、湖盆]
    E --> F[派生法线、LQ、CHMF<br/>新山脊上放山体贴花]
    F --> G{mapcheck D1–D9<br/>对照原版西半边}
    G -- 不比底包差 --> H[下一步]
    G -- 变差 --> X[撤回本步并报告]
```

### 4. 逻辑只重算一次
水、渡口、道路、山脊都会改逻辑格。它们一律只写**掩码**，最后由 `logic_regen_step.py` 统一重算一次寻路、map_data 和 AI 高层寻路。以前每个步骤各自重算、互相覆盖，造成了一长串崩溃和过期寻路，这样做之后才解决。

### 5. 道路是图论问题
`road_logic.py` 只保留成对的路边，剪掉断头支路，去掉重复连线，再按陆块用多源 Dijkstra 把每组城池连起来。代价包括坡度，靠近已有道路要加罚（避免平行重复），靠近别国城池也要加罚。大河算作海，只能在渡口过。小河由 `plan_rivers.py` 用原版 2×2 河段拼成**顺坡而下的树**。

### 6. 先过闸门，再给人看

<p align="center"><img src="../images/gates.jpg" alt="城门口的守卫逐卷验图" width="80%"></p>

| 检测器 | 抓什么 |
|---|---|
| D1 | 沙漠或亚热带地面上的雪 |
| D2 | 台阶状锯齿海岸 |
| D3 | 山体与水边以外的陡坡 |
| D4 | 孤立土包、碎岛、积水等碎片 |
| D5 | 悬空或埋地的物件、孤立的长城段 |
| D6 | 不可通行却像平地、可通行却像高山 |
| D7 | 生硬的可见边界（都要羽化） |
| D8 | 湖盆画出的水与逻辑水不一致 |
| D9 | 水面与贴花穿插、河面黑条 |

`compare.py` 拿候选包和底包逐项比较 23 个数值，结论是 `NOT_WORSE` 或 `WORSE`。数字只负责过滤，最终由人在玩家视角、和原版并排来看。

### 7. 人与 AI 怎么分工

<p align="center"><img src="../images/collab.jpg" alt="制图师指挥机关木人绘制地图" width="80%"></p>

```mermaid
sequenceDiagram
    participant H as 开发者
    participant C as Claude（指挥、验收）
    participant W as Codex / Antigravity / GLM（执行）
    participant G as 闸门
    H->>C: 目标与品味（像原版、好玩）
    C->>W: 任务书：钉死的输入、可改的成员、闸门、完成标准
    W->>W: 在自己的任务目录里写步骤
    W->>G: 跑自检闸门，写 REPORT 和 SHA256SUMS
    G-->>C: PASS / FAIL
    C->>C: 重跑闸门、读 diff、看截帧
    C->>H: 合入，或带着失败的那一行退回
```

`out/codex_tasks/` 下的目录名就是当年的任务单。清单和 import 都指向这些名字，所以保留原名。

## 快速上手

```bash
git clone https://github.com/chrislitality-svg/all-under-heaven-toolkit.git
cd all-under-heaven-toolkit
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest
```

完整的地形流水线需要从你自己的游戏里提取的输入，放到 `SHA256SUMS_*` 指定的位置。脚本会自己找仓库根目录。要指向别处就设 `AUH_ROOT`；`data.pack` 不在默认 Steam 位置时设 `ATTILA_DATA_PACK`。

<p align="center"><img src="../diagrams/grids.svg" alt="一张图的四套坐标" width="100%"></p>

## 局限

- 这是研究型代码：赶工期间由人和 AI 一起写成，注释有一部分是中文，很多模块带轮次后缀（`_r4`、`_d10`），以清单钉住的最新一轮为准。
- 常数是为我们这张图调的（2040×880 格，东部从第 940 列开始）。方法通用，数值不通用。
- 只支持阿提拉。
- 没有游戏提取出的输入，地形流水线没法从头跑到尾，而这些输入我们不能分发。
- 本次不含 mod 内容（Lua、数据库表、文本），以后可能另行发布。

## 参与贡献

欢迎提 Pull Request，请先读 [CONTRIBUTING.md](../../CONTRIBUTING.md)。

## 许可与联系

许可见 [LICENSE](../../LICENSE) 与 [NOTICE](../../NOTICE)。维护者邮箱：**harrypotermac@gmail.com**。安全问题请发邮件，不要开公开 issue。
