<p align="center"><img src="../images/hero.jpg" alt="六角グリッドが重なる東アジアの水墨キャンペーンマップ" width="100%"></p>

<h1 align="center">天下大同（All Under Heaven）· ツールキット</h1>

<p align="center"><b>Total War: ATTILA のキャンペーンマップを、AI との協働で西暦 395 年の東アジアに作り替えたコード一式。</b><br>
フォーマットコンパイラ、決定的な地形パイプライン、バニラを物差しにした品質ゲート。</p>

<p align="center">
  <a href="../../README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.zh-TW.md">繁體中文</a> ·
  <b>日本語</b> · <a href="README.ko.md">한국어</a> · <a href="README.ru.md">Русский</a>
</p>

---

## 概要

『天下大同』は Total War: ATTILA 向けの無料 MOD です。タリム盆地から日本まで、新しい州、河川、山脈、道路、関所、万里の長城をキャンペーンマップに加えます。開発者 1 人が複数の AI コーディングアシスタント（Claude、Codex、Antigravity、GLM）と組み、約 40 日で作りました。

このリポジトリはそのマップを支える**コード**です。

| 部分 | 役割 | 場所 |
|---|---|---|
| **フォーマットコンパイラ** | `map.hex`、`map_data.esf`、`pathfinding.ppd`、`hlp_data.esf`、`borders.pbd`、`trade_routes.ptd`、lookup TGA、`dynamic_resources.esf` の読み書きと再生成。製品版ファイルとバイト単位で往復一致します。 | [`pytools/`](../../pytools) |
| **パックツール** | PFH4 `.pack` の読み書き、パック種別ゲート、RPFM サーバー連携 | [`tools/pack.py`](../../tools/pack.py) |
| **地形パイプライン v2** | 高さ → 派生レイヤー → 水 → 道路と川 → 森・地表・雪・海 → ロジックの再計算は最後に 1 回だけ。全ステップがパックを受け取りパックを返し、結果は決定的です。 | [`out/codex_tasks/terrain_v2/`](../../out/codex_tasks/terrain_v2) |
| **mapcheck** | マップ欠陥の検出器 9 種（D1–D9）。同じマップの手つかずのバニラ側で較正済み | [`tools/mapcheck/`](../../tools/mapcheck) |

> **ゲームファイルは一切含みません。** ツールはすべて、*あなた自身がインストールした* ATTILA を読みます。

<p align="center"><img src="../diagrams/pipeline.svg" alt="パイプライン全体図" width="100%"></p>

## 設計の要点

1. **バニラが物差し。** マップの西半分は製品版とバイト単位で同一です。検出器は西半分で 0 点になるよう調整します。バニラ側で警告を出す検出器は較正が間違っているので、`WEST_FAIL` でその実行ごと失敗させます。木の密度、緯度ごとの雪線、山デカールの間隔、岸からの距離ごとの海の色は、どれも**バニラで実測**した値です。
2. **パックを入れてパックを出す。決定的に。** 各ステップは、自分が書き換えてよいメンバーを宣言します。ゲート `G1 MEMBERS` が、ほかのメンバーが 1 バイトも変わっていないことを確かめます。同じ入力で 2 回実行すれば、sha256 は一致します。入力は `SHA256SUMS_*` で固定してあり、どの機能も無効にすれば出力がバイト単位で元に戻るので、二分探索で原因を絞り込めます。
3. **谷が先、山はその間。** 河川と道路の骨格を先に敷き、その間に山脈を盛ります。川はバニラの谷断面に沿って、必ず下り方向に刻みます。
4. **ロジックの再生成は 1 回だけ。** 水・渡し場・道路・尾根のステップはマスクだけを書き、最後に `logic_regen_step.py` が経路探索と map_data をまとめて作り直します。
5. **道路はグラフ問題。** 対になった辺だけを残し、行き止まりを刈り込みます。そのうえで陸塊ごとに多始点ダイクストラで全都市をつなぎます。小河川は、バニラの 2×2 河川ピースで組んだ下り方向の木です。
6. **人が見る前にゲートを通す。** D1–D9 と `compare.py` が `NOT_WORSE` を判定します。最後の判断は、プレイヤー視点でバニラと並べて人の目で行います。

<p align="center"><img src="../images/gates.jpg" alt="城門で地図を検める守衛" width="80%"></p>

```mermaid
sequenceDiagram
    participant H as 開発者
    participant C as Claude（指揮・レビュー）
    participant W as Codex / Antigravity / GLM（実装）
    participant G as ゲート
    H->>C: 目標と好み（バニラらしく、遊びやすく）
    C->>W: 指示書：固定入力・変更可能メンバー・ゲート・完了条件
    W->>G: 自己ゲート実行、REPORT と SHA256SUMS
    G-->>C: PASS / FAIL
    C->>H: 統合、または失敗行を添えて差し戻し
```

<p align="center"><img src="../images/collab.jpg" alt="地図師とからくり書記たち" width="80%"></p>

## クイックスタート

```bash
git clone https://github.com/chrislitality-svg/all-under-heaven-toolkit.git
cd all-under-heaven-toolkit
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest
```

<p align="center"><img src="../diagrams/grids.svg" alt="1 枚のマップに 4 つの座標系" width="100%"></p>

## 制約

研究用のコードで、コメントの一部は中国語です。定数は私たちのマップ専用（2040×880 ヘックス、東側は 940 列目から）で、対応するのは ATTILA だけです。MOD 本体のコンテンツ（Lua、DB、テキスト）は含みません。

## 貢献・ライセンス・連絡先

Pull Request を歓迎します。先に [CONTRIBUTING.md](../../CONTRIBUTING.md) をお読みください。ライセンスは [LICENSE](../../LICENSE) と [NOTICE](../../NOTICE) を参照してください。連絡先：**harrypotermac@gmail.com**
