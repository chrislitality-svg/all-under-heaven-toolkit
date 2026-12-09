<p align="center">
  <img src="../images/hero.jpg" alt="うっすらと六角グリッドが重なる東アジアの水墨キャンペーンマップ" width="100%">
</p>

<h1 align="center">Total War: ATTILA マップ MOD ツールキット</h1>

<p align="center">
  <b>Total War の MOD を、ソフトウェアのように作る。</b><br>
  ハンドブック、再利用できるコード、そして完全なケーススタディ。再現できるビルド、オフラインのゲート、隔離されたスクリプト、<br>
  すべてをバニラを物差しに測ります。Total War: ATTILA に東アジアを加える中で学んだことです。
</p>

<p align="center">
  <a href="../../README.md">English</a> ·
  <a href="README.zh-CN.md">简体中文</a> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
  <b>日本語</b> ·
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

## これは何か

小さな Total War の MOD は手作業で作れます。パックを開き、数行を書き換え、ゲームを起動して見る。大きな MOD はこの方法では回らなくなります。新しいマップ、スクリプトによるメカニクス、数百のユニット、複数言語のテキスト、そして複数の人（や AI エージェント）の同時作業が加わると、同じ 3 つのことが何度も起こります。

- **ビルドに何が入っているか、誰にも言えない。** パックがその場で編集された。ある修正が別の箇所を壊したが、どの編集が原因か分からない。
- **ゲームしかテストがない。** 確認のたびに起動、ロード画面、そして見張る人が必要になり、結局プレイヤーが不具合を見つける。
- **修正が定着しない。** 同じ落とし穴が数週間ごとに戻ってきて、毎回別の人が踏む。

このリポジトリは、*[天下大同](#ケーススタディ天下大同)* を作りながら、そこから抜け出した方法の記録です。天下大同は、西暦 395 年の東アジアを加える ATTILA 向けの無料 MOD です。4 つの層があります。

| 層 | 内容 | 対象 |
|---|---|---|
| **[ハンドブック](../handbook/README.md)** | 全 11 章、6 フェーズの MOD ライフサイクルにまたがる約 200 の落とし穴。各項目に症状、原因、対処、確認方法、適用範囲を記載。 | Total War の MOD を作るすべての人 |
| **[`twkit/`](../../twkit/README.md)** | 再利用できる CLI と Python/Lua ライブラリ：PFH4/PFH5 パック、出典・時代錯誤の監査、64 KB を越える Lua セーブ状態、障害を隔離する Lua バンドラーとリンター、DB ステップゲート、配布セットの衝突検査、`SHA256SUMS` による固定、PowerShell 5.1 のリリースゲート。 | スクリプト、データ、インストーラーを扱う MOD 作者 |
| **[テンプレート](../../templates/README.md)と[スキル](../../skills/total-war-mod-engineering/SKILL.md)** | そのまま使える仕様書、作業指示書、納品レポート、リリースチェックリスト、AI エージェント用のワークフロースキル。 | チームと AI 支援のワークフロー |
| **キャンペーンマップ・パイプライン** | キャンペーンマップの全バイナリのコンパイラ、決定的な地形パイプライン、バニラで較正した 9 つのマップ検出器。 | マップ制作者 |

> **ゲームファイルは一切含みません。今後も含みません。** すべてのツールは*あなた自身の*インストールを読みます。パック、展開したアセット、ビルド成果物は、`.gitignore`、CI テスト、シークレットスキャンで防いでいます。

## ライフサイクル

大きな MOD は、6 フェーズのエンジニアリングパイプラインとして進めます。最初に実現可能性と史実の検証、中ほどに互いに切り離した 4 本の制作レーン、続いて担当者を 1 人に絞ったパッケージング、最後にすぐ失敗させる階層化テストです。

```mermaid
flowchart LR
    P1[1. 実現可能性<br/><i>ch.00 · pack</i>] --> P2[2. 出典と監査<br/><i>ch.05 · source-gate</i>]
    P2 --> P3[3. 設計図<br/><i>勢力 · バランス · マップ</i>]
    P3 --> P4[4. 並行レーン<br/><i>マップ · 2D/UI · 3D · データ/Lua</i>]
    P4 --> P5[5. 監査とパッケージ<br/><i>step/pack/pins/ps-gate</i>]
    P5 --> P6[6. L0–L6 テストとリリース<br/><i>ch.07 · ch.08</i>]
    P6 -. 教訓をゲートにする .-> P1
```

| フェーズ | 次のフェーズに進む前のゲート | ここにあるツールとテンプレート |
|---|---|---|
| 1. 実現可能性 | ハードな上限を調べる、製品版フォーマットがバイト単位で往復一致する、バニラの基準値を測る | [`twkit.pack`](../../twkit/pack.py), [`01-feasibility-study.md`](../../templates/01-feasibility-study.md) |
| 2. 出典と監査 | すべての行に出典がある、時代錯誤や没後の名前がゼロ、不確かな項目は `to_verify` と記す | [`twkit.design.source_gate`](../../twkit/design/source_gate.py), [`02-historical-audit.md`](../../templates/02-historical-audit.md) |
| 3. 設計図 | 勢力、ユニット性能、メカニクス、アートのチェックリスト、マップのグラフにバニラの比較対象がある | [`03-design-spec.md`](../../templates/03-design-spec.md), [`04-work-order-brief.md`](../../templates/04-work-order-brief.md) |
| 4A–C. マップ、2D、3D | ファイル間でロジックが一致する（バニラ西側との `mapcheck`）、等倍アイコンと 3D キットをバニラと並べて確認 | [`tools/mapcheck/`](../../tools/mapcheck), [`pytools/`](../../pytools), [`ref/esf_v2.py`](../../ref/esf_v2.py) |
| 4D. データ、Lua、テキスト | タグ付き DB 断片、Lint を通る、隔離した `loadstring+pcall` モジュール、`svchunk`、`.cuf` グリフ | [`twkit.lua`](../../twkit/lua/README.md), [`twkit.db.step_gate`](../../twkit/db/step_gate.py) |
| 5. 統合とパッケージ | 統合担当は 1 人、`SHA256SUMS` で固定、パスの重複なし、PowerShell 5.1/Batch インストーラーに問題なし | [`twkit.release`](../../twkit/release/README.md), [`tools/pack_type_gate.py`](../../tools/pack_type_gate.py) |
| 6. L0–L6 テストとリリース | L0–L3 はオフラインで合格、L4–L5 は静かなゲーム画面をバニラと並べて確認、L6 はレビュー、クリーンな環境へのインストール | [`tests/`](../../tests), [`tools/watchdog/`](../../tools/watchdog), [`07-release-checklist.md`](../../templates/07-release-checklist.md) |

これらを支える 7 つの原則は[第 01 章](../handbook/01-lifecycle.md)にあります。

## 大きな MOD が必ず突き当たる 5 つの問題

### 1. 長いキャンペーンは状態を忘れる

`cm:set_saved_value()` はすべての値を**1 つの文字列**に入れ、セーブはその長さを 16 ビットで保存します。MOD の状態が 65,535 バイトを超えると、セーブを読み込んだ時にスクリプトのメカニクスがすべてリセットされます。エラーは出ません。プレイヤーからは、70 ターン目あたりで MOD が動かなくなったと報告されるだけです。

[`twkit/lua/savestate/svchunk.lua`](../../twkit/lua/savestate) は、その文字列を最大 30 KB のチャンクに分けて保存し、読み込み時に結合します。古いセーブも読めます。壊れたチャンクがあっても、解析できた分はすべて残ります。[`svprune.lua`](../../twkit/lua/savestate/svprune.lua) は、キャラクターが死んだ後にキャラクター別のキーが溜まり続けるのを防ぎます。

```lua
local svchunk = require("svchunk")
svchunk.install(cm, { prefix = "mymod_sv_", log = out })
```

CI のテストではまず、16 ビットのフィールドのように長さが折り返すモックのキャンペーンマネージャーで**バグを再現**します。そのうえで、110 KB の状態が保存と読み込みを経ても残ることを示します。

### 2. スクリプトエラー 1 つが全メカニクスを巻き込む

すべてのキャンペーンスクリプトは 1 つの Lua ステートを共有するため、読み込み時のエラー 1 つでファイル全体が止まることがあります。[`twkit/lua/bundle.py`](../../twkit/lua/bundle.py) は各メカニクスを、それぞれ独自の `loadstring` + `pcall` で包みます。壊れたモジュールはログを 1 行出すだけで、残りは動き続けます。機能スイッチをオフにすると出力は**バイト単位で同一**になるので、環境変数を 1 つ切り替えるだけで退行を二分探索できます。

```bash
python -m twkit.lua.bundle mechanics.json -o campaign/mymod_mechanics.lua
# BUNDLE_DONE 3f9a1c2e campaign/mymod_mechanics.lua (48210 bytes)
```

### 3. 「成功」したのに何もしないエンジン呼び出し

`pcall` が true を返しても何の証明にもなりません。エンジンが呼び出しを無視したのかもしれず、このタイトルにそのメソッドが存在しないのかもしれません。[`twkit/lua/lint.py`](../../twkit/lua/lint.py) は、静的に分かる部分をオフラインで捕まえます。対象ビルドに存在しない呼び出し、保護呼び出しのないリスナー、同じリスナーの二重登録、キャラクター別やターン別に増え続けるセーブキー、ゲームの Lua ビルドが正しく扱えない文字列パターンです。実行時の部分は[第 03 章](../handbook/03-campaign-scripting.md)で扱います。プローブですべての呼び出しを読み戻して確かめます。

### 4. 気づかないうちに互いを壊すビルドステップ

2 つのステップが同じテーブルを編集すると、読み込み順でどちらが勝つかが決まります。誰も定義していない勢力キーを指す行は、その行を加えたステップからずっと後の、ゲームがキャンペーンを構築する時にクラッシュを起こすことがあります。[`twkit/db/step_gate.py`](../../twkit/db/step_gate.py) は、各ステップを「パックを入れて、パックを出す」ものとして検査します。ステップは既存のものを削除も変更もできません。新しいファイルにはすべてそのステップのタグが必要で、参照されるキーはすべて存在し、新しい文字にはすべてフォントのグリフが必要です。

```bash
python -m twkit.db.step_gate base.pack out.pack --tag zz_mymod_int_factions \
    --key-prefix mymod_fact_ --ref-pack "<game>/data/data.pack"
```

### 5. 見た目は正しいのに遊ぶと間違っているマップ、あるいはその逆

キャンペーンマップは、アートの層の下にあるロジックファイル（地域、高さ、通行可否、経路探索）の集まりです。2 つが食い違うと、歩いて越えられる山、越えられない平地、川で立ち往生する AI 軍が生まれます。以下のマップパイプラインは、この 2 つの層を揃えます。9 つの検出器で、新しいマップを同じマップの手つかずのバニラ部分と照らして検査します。

## ケーススタディ：天下大同

*天下大同*は **Total War: ATTILA** 向けの無料 MOD です。タリム盆地から日本まで、新しい州、河川、山脈、道路、関所、万里の長城を、キャンペーンマップの東アジアに加えます。開発者 1 人が約 40 日で作り、複数の AI コーディングアシスタント（Claude、Codex、Antigravity、GLM）と協働しました。ハンドブックの大半はこの MOD で学んだことです。以下のマップパイプラインは、そのうち最大のコードです。

> **MOD 本体を遊びたい場合：** [all-under-heaven-release](https://github.com/chrislitality-svg/all-under-heaven-release/releases) から macOS 公開ベータ版をダウンロードできます。開発ログは [huyicun.cloud/theword](https://www.huyicun.cloud/theword/) で公開しています。

| 部分 | 役割 | 場所 |
|---|---|---|
| **フォーマットコンパイラ** | `map.hex`、`map_data.esf`、`pathfinding.ppd`、`hlp_data.esf`、`borders.pbd`、`trade_routes.ptd`、lookup TGA、`dynamic_resources.esf` の読み書きと再生成。製品版ファイルとバイト単位で往復一致します。 | [`pytools/`](../../pytools), [`s0/tools/maphex.py`](../../s0/tools/maphex.py), [`ref/esf_v2.py`](../../ref/esf_v2.py) |
| **パックツール** | PFH4 `.pack` の読み書き、パック種別ゲート、RPFM サーバー連携 | [`tools/pack.py`](../../tools/pack.py), [`tools/rpfm_mcp.py`](../../tools/rpfm_mcp.py) |
| **地形パイプライン v2** | 高さ → 派生レイヤー → 水 → 道路と川 → 森・地表・雪・海 → ロジックの再生成を 1 回だけ。全ステップが決定的で、パックを入れてパックを出します。 | [`out/codex_tasks/terrain_v2/`](../../out/codex_tasks/terrain_v2) |
| **mapcheck** | マップ欠陥の検出器 9 種（D1–D9）。それぞれ、同じマップの手つかずのバニラ側で較正済み。 | [`tools/mapcheck/`](../../tools/mapcheck) |
| **海岸と湖のヘルパー** | 海岸線、曲がった湖タイル、アルファ湖、パックの仕上げ。 | [`tools/map11lib/`](../../tools/map11lib) |

<p align="center"><img src="../diagrams/pipeline.svg" alt="パイプライン全体図：入力、ロジック層、地形 v2 の各スロット、ゲート、リリース経路" width="100%"></p>

### マップパイプラインの仕組み

#### 1. バニラが物差し

私たちのマップの西半分は、**出荷されたゲームとバイト単位で同一**です。マップ検出器はすべて、この半分で 0 点になるように調整されています。バニラ側を指摘する検出器は間違っており、その場合は偽の合格を出さず、`WEST_FAIL` で実行を失敗させます。生成した東側は、バニラの西側と同じ得点でなければなりません。*陸地 1000 タイルあたりの木の数*、*緯度ごとの雪線*、*山のデカールの間隔*、*陸からの距離による海の色*といった値は、**バニラで測り**、それを再現します。推測した値は 1 つもありません。

<p align="center"><img src="../images/ruler.jpg" alt="定規とコンパスで、バニラ側と新規側に分かれた地図を測っている" width="80%"></p>

#### 2. パックを入れてパックを出す、決定的に

```text
heights_derive_step.py BASE.pack HEIGHTS.npy OUT.pack
  Deterministic: no clock, no unseeded randomness; same inputs -> byte-identical OUT (run twice, compare sha).
  Members written: lf_height_map.dds, lf_height_map_lq.dds, lf_normal.dds, terrain.tile_list ...
  (everything else is copied byte for byte, member order and timestamps kept)
```

各ステップは、変更してよいメンバーを列挙します。ゲート（`G1 MEMBERS`）が、それ以外が動いていないことを証明します。入力は `SHA256SUMS_*` マニフェストで固定します。バグが出たら**二分探索**できます。どのステップもオフにでき、オフにした出力はそのステップなしの実行とバイト単位で同一になります。

#### 3. まず谷、山はその間に

高さ場は**谷の骨格**から育てます。先に川と道路を配置し、その間に山脈を盛り上げます。川はすべて、バニラで測った谷の断面を使って、厳密に下り方向へ削ります。町の敷地と不思議（ワンダー）の基礎は完全に固定します。ロジックとアートは揃えます。通行不可の六角セルは山に見え、通行可能なセルは山に見えません（検出器 D6、*紛らわしい起伏*）。

```mermaid
flowchart LR
    A[設計テーブル<br/>河川 · 道路 · 関所] --> B[谷の骨格]
    B --> C[谷と谷の間の山脈<br/>スムース最大の裾野, やわらかい尾根]
    C --> D[川を下りに削る<br/>バニラの谷断面]
    D --> E[町, 不思議,<br/>湖盆を固定]
    E --> F[法線, LQ, CHMF を導出,<br/>新しい稜線に山のデカール]
    F --> G{mapcheck D1–D9<br/>対 バニラ西側}
    G -- NOT_WORSE --> H[次のスロット]
    G -- WORSE --> X[ステップを戻して報告]
```

#### 4. ロジックの再生成は 10 回ではなく 1 回

水、浅瀬、道路、尾根はどれもロジックの六角セルを編集します。これらのステップが書くのは**マスク**だけです。最後に `logic_regen_step.py` が 1 つだけ、`pathfinding.ppd`、`map_data.esf`、AI の高レベル経路探索を 1 回で作り直します。以前は各ステップが個別にロジックを再生成して互いに上書きし、クラッシュと古い経路データが続いていました。この方式でそれが終わりました。

#### 5. 道路はグラフの問題

`road_logic.py` は道路の辺マスクを読み、対になった辺だけを残します。行き止まりの枝を刈り込み、重複するリンクを取り除いてから、陸地ごとにすべての町グループを複数始点のダイクストラ法で結びます。コストは勾配で、既存の道路の近く（平行する重複を避ける）と他勢力の町の近くには罰則を加えます。大きな川は海として扱い、道路が渡れるのは浅瀬だけです。`plan_rivers.py` は小さな川を、**バニラの 2×2 河川ピースによる下り方向の木**として作ります。ロジックの六角セル 1 つにつきピース 1 つで、ポートは六角形の方向を向きます。

#### 6. 目で見る前にゲート

<p align="center"><img src="../images/gates.jpg" alt="城門で、守り手が地図の巻物を検査している" width="80%"></p>

| 検出器 | 捕まえるもの | バニラでの較正 |
|---|---|---|
| D1 | 砂漠や亜熱帯の地面にある雪 | 西側の砂漠：雪のクラスターは 0 |
| D2 | ギザギザや階段状の海岸線 | 西側の海岸プロファイル |
| D3 | 山や川岸以外の急斜面 | 西側の 56° 超のクラスター |
| D4 | 断片：ぽつんとした丘、小島、水たまり | 西側の個数 |
| D5 | 浮いた、または埋まった小物、迷い込んだ城壁パーツ | 西側のフットプリント余裕 |
| D6 | 通行不可なのに平ら、通行可能なのに高山 | ロジック区分ごとの西側の起伏 |
| D7 | くっきり見えるエッジ（すべてぼかすこと） | 西側のエッジの鋭さ |
| D8 | 描画された水とロジック上の水が食い違う湖盆 | 西側の湖 |
| D9 | 水とデカールの z-fighting、黒い川の帯 | 西側の重なり |

その後 `compare.py` が、候補と基準を 23 の数値で比べます。判定は `MAPCHECK_VS_BASE NOT_WORSE` か `WORSE` です。これらの数値はふるいにすぎません。最終的な審判は人で、プレイヤーのカメラでゲームを見て、バニラと並べて判断します。

#### 7. AI ヘルパーの働き方

<p align="center"><img src="../images/collab.jpg" alt="地図台の前で、熟練の地図師が機械仕掛けの書記たちに指示している" width="80%"></p>

```mermaid
sequenceDiagram
    participant H as 開発者
    participant C as Claude（ディレクター、レビュー担当）
    participant W as Codex / Antigravity / GLM（作業担当）
    participant G as ゲート
    H->>C: 目標 + 好み（バニラのように見え、よく遊べる）
    C->>W: 指示書：入力（sha 固定）、変更を許すメンバー、ゲート、完了条件
    W->>W: 専用のタスクフォルダでステップを作る
    W->>G: 自己ゲートを実行し、REPORT と SHA256SUMS を書く
    G-->>C: PASS / FAIL の行
    C->>C: ゲートを再実行し、diff を読み、画面を見る
    C->>H: 統合する、または失敗した行をそのまま添えて差し戻す
```

`out/codex_tasks/` の下のフォルダ名は、この指示書そのものです。固定したマニフェストと import がこの名前を指しているため、名前は残しています。

## クイックスタート

```bash
git clone https://github.com/chrislitality-svg/total-war-attila-map-mod-toolkit.git
cd total-war-attila-map-mod-toolkit
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pip install --no-deps -e .               # installs the `twkit` CLI
pytest                                   # synthetic fixtures only, no game needed
luajit tests/lua/test_savestate.lua      # the Lua save-state suite (any Lua 5.1 works)
```

自分の MOD のライフサイクル全体で、`twkit` のエンジニアリングゲートを実行します。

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

自分でビルドしたキャンペーンマップのパックに、マップゲートを実行します。

```bash
python3 tools/mapcheck/mapcheck.py --x my_map.pack --out runs/mine
python3 tools/mapcheck/compare.py runs/mine/mapcheck.json runs/base/mapcheck.json
```

地形パイプライン全体を動かすには、自分のゲームから取り出した入力（バニラの地形、ベースのマップパック）を、`SHA256SUMS_*` マニフェストが期待する場所に置く必要があります。スクリプトはリポジトリのルートを自分で見つけます。別の場所を指すには `AUH_ROOT` を設定し、`data.pack` が Steam の既定の場所にない場合は `ATTILA_DATA_PACK` を設定します。

## 他の Total War タイトルで使う

| 部品 | 移植性 |
|---|---|
| ハンドブックの原則（第 00、01、05–10 章）と `templates/` | あらゆるゲームの MOD |
| `twkit pack`, `twkit pack-check`, `twkit step-gate` | 暗号化されていない任意の PFH4/PFH5 パック（`--font` は ATTILA の `.cuf` レイアウト） |
| `twkit source-gate`, `twkit pins`, `twkit ps-gate` | 任意の MOD（CSV/TSV/`.loc`/テキストの監査、`SHA256SUMS`、Windows の PS 5.1/Batch インストーラー） |
| `twkit lua-bundle` | キャンペーン Lua を持つ任意のタイトル（`loadstring` + `pcall` は素の Lua 5.1） |
| `twkit lua-lint` | 任意のタイトル。`missing_api` のリストは ATTILA 用なので、タイトルごとに自分のものを設定してください |
| `twkit/lua/savestate` | キャンペーンマネージャーが `cm.saved_values` を 1 つの文字列で持つタイトル。先に自分のタイトルでテストを実行してください |
| キャンペーンマップのコンパイラと地形パイプライン | ATTILA。他のタイトルのマップ形式は似ていますが異なります |

## リポジトリの構成

```text
docs/handbook/    the Total War mod engineering handbook (11 chapters, ch.00–10)
twkit/            installable CLI & library: pack, design/source_gate, lua/, db/step_gate, release/
templates/        drop-in specs, briefs, delivery reports & release checklists for Phases 1–6
skills/           portable Agent Skill (total-war-mod-engineering)
AGENTS.md         guardrails & verification commands for AI coding assistants
tools/            pack I/O, mapcheck gates, map11lib coast helpers, RPFM bridge, watchdog/
pytools/          T1–T4 format compilers, hexbuild, HLP, dynamic resources, build_mod orchestrator
s0/tools/         map.hex reader/writer
ref/              ESF reader (CA's LEB128 variant and node tree)
out/codex_tasks/  terrain v2 steps and their libraries (one folder per work order; names are load-bearing)
out/build/        shared libraries the steps import (tiles, normals, trees, markers, geo)
tests/            pytest suites on synthetic fixtures, and tests/lua/ for LuaJIT
docs/             architecture, design principles, diagrams, translations
```

<p align="center"><img src="../diagrams/grids.svg" alt="1 つのキャンペーンマップが持つ 4 つの座標グリッド" width="100%"></p>

詳細：[docs/ARCHITECTURE.md](../ARCHITECTURE.md) · [docs/DESIGN_PRINCIPLES.md](../DESIGN_PRINCIPLES.md) · [CHANGELOG.md](../../CHANGELOG.md)

## 限界 — 必ずお読みください

- **`twkit/` はきれいな部分です。** 小さく、文書化され、テストされています。マップパイプラインは研究用のコードで、人と AI が時間に追われて作りました。コメントの一部は中国語で、多くのモジュールにラウンドの接尾辞（`_r4`、`_d10`）が付いています。マニフェストが固定しているのは最新のラウンドです。
- **マップの定数は私たちのマップのものです。** マップは 2040×880 の六角セルで、東側は六角セルの 940 列目から始まります。手法は汎用ですが、数値は汎用ではありません。
- **検証したのは ATTILA です。** 開発は Feral の macOS 版で行い（現在公開中の *天下大同* ベータ版も macOS 向けです）、`twkit ps-gate` などの Windows 配布用ゲートは今後の Windows 版リリース向けに用意しています。ハンドブックの各項目に適用範囲を書いてあります。「他のタイトルでもたぶん同じ」は、試すべき仮説として扱ってください。
- 地形パイプラインは、ゲームから取り出した入力がないと最初から最後まで動かせません。その入力は同梱できません。
- この MOD 自体のメカニクス、テーブル、テキストはここにありません。`twkit` には汎用の部分を、どの MOD でも動くよう書き直して収めています。

## コントリビュート

プルリクエストを歓迎します。同じ形式（症状、原因、対処、確認、適用範囲）でのハンドブック項目の追加も歓迎します。[CONTRIBUTING.md](../../CONTRIBUTING.md) をお読みください。要点は、1 つの PR では 1 つの変更、テストが通ること、マップのステップは決定的でゲートの出力を添えること、ゲームデータを含めないこと、です。

## クレジット

- [CampaignMapToolkit / CAIME](https://github.com/TW-Campaign-Map-Modding-Team/CampaignMapToolkit)。私たちの T2–T4 ツールは、そのエクスポーターを Python に移植したものです。[NOTICE](../../NOTICE) を参照してください。
- [RPFM](https://github.com/Frodo45127/rpfm)。パックとデータベースの作業と、HLP レイアウトの照合に使いました。
- Total War: ATTILA の Creative Assembly と Feral Interactive。これは非公式のファンプロジェクトで、両社とは無関係であり、承認も受けていません。

## ライセンス

[LICENSE](../../LICENSE) / [NOTICE](../../NOTICE) を参照してください。

## 連絡先

メンテナー：**harrypotermac@gmail.com**。セキュリティ報告は公開 issue ではなくメールでお送りください（[SECURITY.md](../../SECURITY.md) を参照）。
