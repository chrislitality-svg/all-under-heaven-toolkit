<p align="center">
  <img src="../images/hero.jpg" alt="희미한 육각 격자가 겹쳐진 동아시아 수묵 전역 지도" width="100%">
</p>

<h1 align="center">Total War: ATTILA 맵 모드 툴킷</h1>

<p align="center">
  <b>Total War 모드를 소프트웨어처럼 만드세요.</b><br>
  핸드북, 재사용 가능한 코드, 그리고 완전한 사례 연구: 재현 가능한 빌드, 오프라인 게이트, 격리된 스크립트,<br>
  모든 것을 바닐라와 견주어 측정합니다. Total War: ATTILA에 동아시아를 더하며 배운 내용입니다.
</p>

<p align="center">
  <a href="../../README.md">English</a> ·
  <a href="README.zh-CN.md">简体中文</a> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
  <a href="README.ja.md">日本語</a> ·
  <b>한국어</b> ·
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

## 이것은 무엇인가

작은 Total War 모드는 손으로 만듭니다. 팩을 열고, 몇 줄을 고치고, 게임을 실행해서 확인합니다. 큰 모드는 이 방식으로 감당이 안 됩니다. 새 지도, 스크립트 메커니즘, 수백 개의 유닛, 여러 언어의 텍스트, 그리고 여러 사람(또는 AI 에이전트)이 동시에 일하기 시작하면 같은 세 가지가 계속 문제를 일으킵니다.

- **빌드에 무엇이 들어 있는지 아무도 말하지 못합니다.** 팩을 그 자리에서 고쳤습니다. 한 곳을 고친 수정이 다른 곳을 망가뜨렸는데, 어느 수정인지 알 수 없습니다.
- **게임이 유일한 테스트입니다.** 확인할 때마다 실행, 로딩 화면, 그리고 지켜보는 사람이 필요해서, 결국 플레이어가 문제를 찾아냅니다.
- **수정이 정착하지 않습니다.** 같은 함정이 몇 주마다 돌아오고, 그때마다 다른 사람이 밟습니다.

이 저장소는 서기 395년의 동아시아를 더하는 ATTILA용 무료 모드 *[천하대동](#사례-연구-천하대동)*을 만들면서 이 문제에서 벗어난 방법을 담고 있습니다. 네 개의 층이 있습니다.

| 층 | 내용 | 대상 |
|---|---|---|
| **[핸드북](../handbook/README.md)** | 11개 장, 6단계 모드 수명 주기에 걸친 약 200개의 함정. 각 항목에 증상, 원인, 해결, 확인 방법, 적용 범위를 적었습니다. | Total War 모드를 만드는 모든 사람 |
| **[`twkit/`](../../twkit/README.md)** | 재사용 가능한 CLI와 Python/Lua 라이브러리: PFH4/PFH5 팩, 출처·시대착오 감사, 64 KB를 넘는 Lua 세이브 상태, 실패를 격리하는 Lua 번들러와 린터, DB 단계 게이트, 배포 세트 충돌 검사, `SHA256SUMS` 고정, PowerShell 5.1 릴리스 게이트. | 스크립트, 데이터, 설치 프로그램을 다루는 모더 |
| **[템플릿](../../templates/README.md)과 [스킬](../../skills/total-war-mod-engineering/SKILL.md)** | 바로 쓸 수 있는 명세서, 작업 지시서, 납품 보고서, 릴리스 체크리스트, AI 에이전트 워크플로 스킬. | 팀과 AI 지원 워크플로 |
| **캠페인 지도 파이프라인** | 캠페인 지도 바이너리 전부의 컴파일러, 결정적 지형 파이프라인, 바닐라로 보정한 지도 검출기 9종. | 지도 제작자 |

> **게임 파일은 전혀 포함하지 않으며, 앞으로도 포함하지 않습니다.** 모든 도구는 *직접 설치한* 게임을 읽습니다. 팩, 추출한 에셋, 빌드 결과물은 `.gitignore`, CI 테스트, 비밀 정보 스캔으로 막아 둡니다.

## 수명 주기

큰 모드는 6단계 엔지니어링 파이프라인으로 진행합니다. 먼저 실현 가능성과 역사 검증, 중간에 서로 분리된 네 개의 제작 레인, 이어서 담당자 한 명이 맡는 패키징, 마지막으로 빠르게 실패하는 계층형 테스트입니다.

```mermaid
flowchart LR
    P1[1. 실현 가능성<br/><i>ch.00 · pack</i>] --> P2[2. 출처와 감사<br/><i>ch.05 · source-gate</i>]
    P2 --> P3[3. 청사진<br/><i>세력 · 밸런스 · 지도</i>]
    P3 --> P4[4. 병렬 레인<br/><i>지도 · 2D/UI · 3D · 데이터/Lua</i>]
    P4 --> P5[5. 감사와 패키징<br/><i>step/pack/pins/ps-gate</i>]
    P5 --> P6[6. L0–L6 테스트와 릴리스<br/><i>ch.07 · ch.08</i>]
    P6 -. 교훈을 게이트로 .-> P1
```

| 단계 | 다음 단계 전의 게이트 | 여기 있는 도구와 템플릿 |
|---|---|---|
| 1. 실현 가능성 | 하드 한계를 확인함, 정식 출시 포맷이 바이트 단위로 왕복 일치함, 바닐라 기준값을 측정함 | [`twkit.pack`](../../twkit/pack.py), [`01-feasibility-study.md`](../../templates/01-feasibility-study.md) |
| 2. 출처와 감사 | 모든 행에 출처가 있음, 시대착오나 사후 명칭이 0건, 불확실한 항목은 `to_verify`로 표시 | [`twkit.design.source_gate`](../../twkit/design/source_gate.py), [`02-historical-audit.md`](../../templates/02-historical-audit.md) |
| 3. 청사진 | 세력, 유닛 능력치, 메카닉, 아트 체크리스트, 지도 그래프에 바닐라 비교 대상이 있음 | [`03-design-spec.md`](../../templates/03-design-spec.md), [`04-work-order-brief.md`](../../templates/04-work-order-brief.md) |
| 4A–C. 지도, 2D, 3D | 파일 간 로직이 일치함(바닐라 서쪽과 비교한 `mapcheck`), 1배율 아이콘과 3D 키트를 바닐라 옆에 놓고 확인 | [`tools/mapcheck/`](../../tools/mapcheck), [`pytools/`](../../pytools), [`ref/esf_v2.py`](../../ref/esf_v2.py) |
| 4D. 데이터, Lua, 텍스트 | 태그가 붙은 DB 조각, 린트 통과, 격리된 `loadstring+pcall` 모듈, `svchunk`, `.cuf` 글리프 | [`twkit.lua`](../../twkit/lua/README.md), [`twkit.db.step_gate`](../../twkit/db/step_gate.py) |
| 5. 통합과 패키징 | 통합 담당은 한 명, `SHA256SUMS` 고정, 중복 경로 없음, PowerShell 5.1/Batch 설치 프로그램 이상 없음 | [`twkit.release`](../../twkit/release/README.md), [`tools/pack_type_gate.py`](../../tools/pack_type_gate.py) |
| 6. L0–L6 테스트와 릴리스 | L0–L3 오프라인 통과, L4–L5 조용한 게임 화면을 바닐라 옆에서 확인, L6 리뷰, 깨끗한 환경에서 설치 | [`tests/`](../../tests), [`tools/watchdog/`](../../tools/watchdog), [`07-release-checklist.md`](../../templates/07-release-checklist.md) |

이 모든 것의 바탕이 되는 일곱 가지 원칙은 [01장](../handbook/01-lifecycle.md)에 있습니다.

## 큰 모드가 모두 부딪히는 다섯 가지 문제

### 1. 긴 캠페인은 자기 상태를 잊는다

`cm:set_saved_value()`는 모든 값을 **하나의 문자열**에 넣고, 세이브는 그 길이를 16비트로 저장합니다. 모드의 상태가 65,535바이트를 넘으면, 세이브를 불러올 때 스크립트 메커니즘이 전부 초기화됩니다. 오류는 나지 않습니다. 플레이어는 70턴쯤부터 모드가 동작하지 않는다고 보고할 뿐입니다.

[`twkit/lua/savestate/svchunk.lua`](../../twkit/lua/savestate)는 그 문자열을 최대 30 KB 조각으로 나누어 저장하고, 불러올 때 다시 합칩니다. 옛 세이브도 그대로 불러옵니다. 조각 하나가 손상되어도 해석에 성공한 내용은 모두 남습니다. [`svprune.lua`](../../twkit/lua/savestate/svprune.lua)는 캐릭터가 죽은 뒤에도 캐릭터별 키가 계속 쌓이는 것을 막습니다.

```lua
local svchunk = require("svchunk")
svchunk.install(cm, { prefix = "mymod_sv_", log = out })
```

CI 테스트는 먼저 16비트 필드처럼 길이가 한 바퀴 돌아 버리는 모의 campaign manager로 **버그를 재현**합니다. 그런 다음 110 KB의 상태가 저장과 불러오기를 거쳐 살아남는 것을 보여 줍니다.

### 2. 스크립트 오류 하나가 모든 메커니즘을 끌어내린다

모든 캠페인 스크립트는 하나의 Lua 상태를 공유하므로, 로드 시점의 오류 하나가 파일 전체를 멈출 수 있습니다. [`twkit/lua/bundle.py`](../../twkit/lua/bundle.py)는 각 메커니즘을 저마다의 `loadstring` + `pcall`로 감쌉니다. 고장 난 모듈은 로그를 한 줄 남길 뿐이고 나머지는 계속 실행됩니다. 기능 스위치를 끄면 출력이 **바이트 단위로 같아지므로**, 환경 변수 하나를 바꿔 가며 퇴행을 이분 탐색할 수 있습니다.

```bash
python -m twkit.lua.bundle mechanics.json -o campaign/mymod_mechanics.lua
# BUNDLE_DONE 3f9a1c2e campaign/mymod_mechanics.lua (48210 bytes)
```

### 3. "성공"했지만 아무것도 하지 않는 엔진 호출

`pcall`이 true를 돌려준다고 해서 증명되는 것은 없습니다. 엔진이 호출을 무시했을 수도 있고, 이 타이틀에 그 메서드가 없을 수도 있습니다. [`twkit/lua/lint.py`](../../twkit/lua/lint.py)는 정적으로 알 수 있는 부분을 오프라인에서 잡아냅니다. 대상 빌드에 없는 호출, 보호 호출이 없는 리스너, 같은 리스너의 중복 등록, 캐릭터별 또는 턴별로 계속 커지는 저장 키, 게임의 Lua 빌드가 잘못 처리하는 문자열 패턴입니다. 런타임 부분은 [03장](../handbook/03-campaign-scripting.md)에서 다룹니다. 프로브에서 모든 호출을 다시 읽어 확인합니다.

### 4. 조용히 서로를 망가뜨리는 빌드 단계

두 단계가 같은 테이블을 고치면 로드 순서가 어느 쪽이 이길지 정합니다. 아무도 정의하지 않은 세력 키를 가리키는 행은, 그 행을 추가한 단계에서 한참 뒤, 게임이 캠페인을 만드는 도중에 충돌을 일으킬 수 있습니다. [`twkit/db/step_gate.py`](../../twkit/db/step_gate.py)는 모든 단계를 "팩이 들어가고, 팩이 나온다"는 방식으로 검사합니다. 단계는 이미 있던 것을 지우거나 바꿀 수 없고, 새 파일에는 모두 그 단계의 태그가 있어야 하며, 참조된 키는 모두 존재해야 하고, 새 문자는 모두 글꼴에 글리프가 있어야 합니다.

```bash
python -m twkit.db.step_gate base.pack out.pack --tag zz_mymod_int_factions \
    --key-prefix mymod_fact_ --ref-pack "<game>/data/data.pack"
```

### 5. 보기엔 맞는데 플레이하면 틀린 지도, 혹은 그 반대

캠페인 지도는 아트 레이어 아래에 놓인 로직 파일(지역, 높이, 통행 가능 여부, 경로 탐색)의 집합입니다. 둘이 어긋나면 걸어서 넘는 산, 건널 수 없는 평지, 강가에서 멈춘 AI 군대가 생깁니다. 아래의 지도 파이프라인은 두 레이어를 맞춰 줍니다. 아홉 개의 검출기로 새 지도를 같은 지도에서 손대지 않은 바닐라 부분과 견주어 검사합니다.

## 사례 연구: 천하대동

*천하대동(天下大同)*은 **Total War: ATTILA**용 무료 모드입니다. 타림 분지부터 일본까지, 새 주(州), 강, 산맥, 도로, 관문, 만리장성을 캠페인 지도의 동아시아에 더합니다. 개발자 한 명이 약 40일 만에 만들었고, 여러 AI 코딩 도우미(Claude, Codex, Antigravity, GLM)와 함께 작업했습니다. 핸드북의 대부분은 이 모드에서 배운 것입니다. 아래의 지도 파이프라인이 그중 가장 큰 코드입니다.

> **모드 자체를 플레이하고 싶다면?** [all-under-heaven-release](https://github.com/chrislitality-svg/all-under-heaven-release/releases)에서 macOS 공개 베타 빌드를 다운로드하거나 [huyicun.cloud/theword](https://www.huyicun.cloud/theword/)에서 개발 일지를 확인하세요.

| 구성 | 역할 | 위치 |
|---|---|---|
| **포맷 컴파일러** | `map.hex`, `map_data.esf`, `pathfinding.ppd`, `hlp_data.esf`, `borders.pbd`, `trade_routes.ptd`, lookup TGA, `dynamic_resources.esf`를 읽고 쓰고 다시 생성합니다. 정식판 파일과 바이트 단위로 왕복 일치합니다. | [`pytools/`](../../pytools), [`s0/tools/maphex.py`](../../s0/tools/maphex.py), [`ref/esf_v2.py`](../../ref/esf_v2.py) |
| **팩 도구** | PFH4 `.pack` 읽기·쓰기, 팩 유형 게이트, RPFM 서버 연동 | [`tools/pack.py`](../../tools/pack.py), [`tools/rpfm_mcp.py`](../../tools/rpfm_mcp.py) |
| **지형 파이프라인 v2** | 높이 → 파생 레이어 → 물 → 도로와 강 → 숲·지표·눈·바다 → 로직 재생성은 단 한 번. 모든 단계는 결정적이며 팩이 들어가고 팩이 나옵니다. | [`out/codex_tasks/terrain_v2/`](../../out/codex_tasks/terrain_v2) |
| **mapcheck** | 지도 결함 검출기 9종(D1–D9). 각각 같은 지도에서 손대지 않은 바닐라 쪽으로 보정되어 있습니다. | [`tools/mapcheck/`](../../tools/mapcheck) |
| **해안·호수 도우미** | 해안선, 굽은 호수 타일, 알파 호수, 팩 마무리. | [`tools/map11lib/`](../../tools/map11lib) |

<p align="center"><img src="../diagrams/pipeline.svg" alt="파이프라인 개요: 입력, 로직 레이어, 지형 v2 슬롯, 게이트, 릴리스 경로" width="100%"></p>

### 지도 파이프라인의 작동 방식

#### 1. 바닐라가 곧 자(尺)다

우리 지도의 서쪽 절반은 **출시된 게임과 바이트 단위로 같습니다**. 모든 지도 검출기는 이 절반에서 0점이 나오도록 조정되어 있습니다. 바닐라 쪽을 문제라고 표시하는 검출기는 틀린 것이며, 이때는 가짜 통과를 내보내는 대신 `WEST_FAIL`로 실행이 실패합니다. 생성한 동쪽은 바닐라 서쪽과 같은 점수를 받아야 합니다. *육지 타일 1000개당 나무 수*, *위도별 설선*, *산 데칼 간격*, *해안에서의 거리에 따른 바다 색* 같은 값은 **바닐라에서 측정한** 뒤 그대로 재현합니다. 짐작으로 정한 값은 하나도 없습니다.

<p align="center"><img src="../images/ruler.jpg" alt="자와 컴퍼스로 바닐라 쪽과 새 쪽으로 나뉜 지도를 재는 모습" width="80%"></p>

#### 2. 팩이 들어가고 팩이 나온다, 결정적으로

```text
heights_derive_step.py BASE.pack HEIGHTS.npy OUT.pack
  Deterministic: no clock, no unseeded randomness; same inputs -> byte-identical OUT (run twice, compare sha).
  Members written: lf_height_map.dds, lf_height_map_lq.dds, lf_normal.dds, terrain.tile_list ...
  (everything else is copied byte for byte, member order and timestamps kept)
```

각 단계는 바꿔도 되는 멤버를 나열합니다. 게이트(`G1 MEMBERS`)가 그 밖의 것은 움직이지 않았음을 증명합니다. 입력은 `SHA256SUMS_*` 매니페스트로 고정합니다. 버그가 생기면 **이분 탐색**할 수 있습니다. 어떤 단계든 끌 수 있고, 끈 뒤의 출력은 그 단계가 없는 실행과 바이트 단위로 같습니다.

#### 3. 골짜기가 먼저, 산은 그 사이에

높이 필드는 **골짜기 뼈대**에서 자라납니다. 강과 도로를 먼저 배치하고, 그 사이에 산맥을 올립니다. 모든 강은 바닐라에서 측정한 골짜기 단면으로 엄격하게 내리막 방향으로 깎습니다. 마을 터와 불가사의 기초는 정확히 고정합니다. 로직과 아트는 보조를 맞춥니다. 통행 불가 육각 칸은 산처럼 보이고, 통행 가능한 칸은 그렇지 않습니다(검출기 D6, *오해를 부르는 지형*).

```mermaid
flowchart LR
    A[설계 테이블<br/>강 · 도로 · 관문] --> B[골짜기 뼈대]
    B --> C[골짜기 사이의 산맥<br/>매끄러운 최댓값 기슭, 부드러운 능선]
    C --> D[강을 내리막으로 깎기<br/>바닐라 골짜기 단면]
    D --> E[마을, 불가사의,<br/>호수 분지 고정]
    E --> F[노멀, LQ, CHMF 도출,<br/>새 능선에 산 데칼]
    F --> G{mapcheck D1–D9<br/>대 바닐라 서쪽}
    G -- NOT_WORSE --> H[다음 슬롯]
    G -- WORSE --> X[단계를 되돌리고 보고]
```

#### 4. 로직 재생성은 열 번이 아니라 한 번

물, 여울, 도로, 능선은 모두 로직 육각 칸을 고칩니다. 이 단계들은 **마스크**만 씁니다. 마지막에 단 하나의 `logic_regen_step.py`가 `pathfinding.ppd`, `map_data.esf`, AI의 상위 경로 탐색기를 한 번에 다시 만듭니다. 예전에는 각 단계가 따로 로직을 재생성해 서로 덮어썼고, 그 때문에 충돌과 오래된 경로 데이터가 이어졌습니다. 이 방식으로 그것이 끝났습니다.

#### 5. 도로는 그래프 문제

`road_logic.py`는 도로 가장자리 마스크를 읽어 짝이 맞는 가장자리만 남깁니다. 막다른 곁가지를 쳐내고 중복된 연결을 없앤 뒤, 땅덩어리별로 모든 마을 그룹을 다중 출발점 다익스트라로 잇습니다. 비용은 경사이고, 기존 도로 근처(평행한 중복을 피하기 위해)와 타 세력 마을 근처에는 벌점을 더합니다. 큰 강은 바다로 취급하며, 도로는 여울에서만 강을 건넙니다. `plan_rivers.py`는 작은 강을 **바닐라 2×2 강 조각으로 이루어진 내리막 트리**로 만듭니다. 로직 육각 칸 하나에 조각 하나이고, 포트는 육각형의 방향을 향합니다.

#### 6. 눈으로 보기 전에 게이트

<p align="center"><img src="../images/gates.jpg" alt="성문에서 수문장이 지도 두루마리를 검사하는 모습" width="80%"></p>

| 검출기 | 잡아내는 것 | 바닐라 보정 |
|---|---|---|
| D1 | 사막이나 아열대 지면 위의 눈 | 서쪽 사막: 눈 군집 0 |
| D2 | 들쭉날쭉하거나 계단 모양인 해안선 | 서쪽 해안 프로파일 |
| D3 | 산과 강둑 바깥의 가파른 경사 | 서쪽 56° 초과 군집 |
| D4 | 조각: 외딴 언덕, 작은 섬, 물웅덩이 | 서쪽 개수 |
| D5 | 떠 있거나 묻힌 소품, 길 잃은 성벽 조각 | 서쪽 설치 면적 여유 |
| D6 | 통행 불가인데 평평함, 통행 가능한데 고산 | 로직 구분별 서쪽 기복 |
| D7 | 선명하게 보이는 가장자리(모든 것은 부드럽게 이어져야 함) | 서쪽 가장자리 선명도 |
| D8 | 그려진 물과 로직 물이 다른 호수 분지 | 서쪽 호수 |
| D9 | 물과 데칼의 z-fighting, 검은 강 띠 | 서쪽 겹침 |

그다음 `compare.py`가 후보를 기준과 23개 수치로 비교합니다. 판정은 `MAPCHECK_VS_BASE NOT_WORSE` 또는 `WORSE`입니다. 이 수치들은 걸러 내는 용도일 뿐입니다. 최종 심판은 사람이며, 플레이어의 카메라로 게임을 바닐라와 나란히 놓고 봅니다.

#### 7. AI 도우미는 어떻게 일했나

<p align="center"><img src="../images/collab.jpg" alt="지도 탁자 앞에서 지도 장인이 기계 서기들을 지휘하는 모습" width="80%"></p>

```mermaid
sequenceDiagram
    participant H as 개발자
    participant C as Claude (디렉터, 검토자)
    participant W as Codex / Antigravity / GLM (작업자)
    participant G as 게이트
    H->>C: 목표 + 취향 (바닐라처럼 보이고, 잘 플레이될 것)
    C->>W: 지시서: 입력(sha 고정), 허용된 멤버, 게이트, 완료 기준
    W->>W: 자기 작업 폴더에서 단계를 만듦
    W->>G: 자체 게이트 실행, REPORT와 SHA256SUMS 작성
    G-->>C: PASS / FAIL 줄
    C->>C: 게이트 재실행, diff 읽기, 화면 확인
    C->>H: 통합하거나, 실패한 줄을 그대로 붙여 돌려보냄
```

`out/codex_tasks/` 아래의 폴더 이름이 곧 이 지시서입니다. 고정된 매니페스트와 import가 이 이름을 가리키기 때문에 이름을 그대로 두었습니다.

## 빠른 시작

```bash
git clone https://github.com/chrislitality-svg/total-war-attila-map-mod-toolkit.git
cd total-war-attila-map-mod-toolkit
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pip install --no-deps -e .               # installs the `twkit` CLI
pytest                                   # synthetic fixtures only, no game needed
luajit tests/lua/test_savestate.lua      # the Lua save-state suite (any Lua 5.1 works)
```

자신의 모드 수명 주기 전체에 걸쳐 `twkit` 엔지니어링 게이트를 실행하세요.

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

직접 빌드한 캠페인 지도 팩에 지도 게이트를 실행하세요.

```bash
python3 tools/mapcheck/mapcheck.py --x my_map.pack --out runs/mine
python3 tools/mapcheck/compare.py runs/mine/mapcheck.json runs/base/mapcheck.json
```

지형 파이프라인 전체를 돌리려면 자신의 게임에서 추출한 입력(바닐라 지형, 기본 지도 팩)을 `SHA256SUMS_*` 매니페스트가 기대하는 위치에 두어야 합니다. 스크립트는 저장소 루트를 스스로 찾습니다. 다른 곳을 가리키려면 `AUH_ROOT`를 설정하고, `data.pack`이 기본 Steam 위치에 없다면 `ATTILA_DATA_PACK`을 설정하세요.

## 다른 Total War 타이틀에서 쓰기

| 구성 요소 | 이식성 |
|---|---|
| 핸드북 원칙(00, 01, 05–10장)과 `templates/` | 모든 게임의 모드 |
| `twkit pack`, `twkit pack-check`, `twkit step-gate` | 암호화되지 않은 모든 PFH4/PFH5 팩(`--font`는 ATTILA의 `.cuf` 레이아웃) |
| `twkit source-gate`, `twkit pins`, `twkit ps-gate` | 모든 모드(CSV/TSV/`.loc`/텍스트 감사, `SHA256SUMS`, Windows PS 5.1/Batch 설치 프로그램) |
| `twkit lua-bundle` | 캠페인 Lua가 있는 모든 타이틀(`loadstring` + `pcall`은 평범한 Lua 5.1) |
| `twkit lua-lint` | 모든 타이틀. `missing_api` 목록은 ATTILA용이므로 타이틀마다 직접 설정하세요 |
| `twkit/lua/savestate` | campaign manager가 `cm.saved_values`를 하나의 문자열로 보관하는 타이틀. 먼저 자신의 타이틀에서 테스트를 실행하세요 |
| 캠페인 지도 컴파일러와 지형 파이프라인 | ATTILA. 다른 타이틀의 지도 포맷은 비슷하지만 다릅니다 |

## 저장소 구성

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

<p align="center"><img src="../diagrams/grids.svg" alt="하나의 전역 지도가 가진 네 가지 좌표 격자" width="100%"></p>

자세한 내용: [docs/ARCHITECTURE.md](../ARCHITECTURE.md) · [docs/DESIGN_PRINCIPLES.md](../DESIGN_PRINCIPLES.md) · [CHANGELOG.md](../../CHANGELOG.md)

## 한계 — 꼭 읽어 주세요

- **`twkit/`은 깔끔한 부분입니다.** 작고, 문서화되어 있고, 테스트됩니다. 지도 파이프라인은 연구용 코드이며, 사람과 AI가 시간에 쫓기며 함께 만들었습니다. 주석 일부는 중국어이고, 많은 모듈에 라운드 접미사(`_r4`, `_d10`)가 붙어 있습니다. 매니페스트가 고정하는 것은 가장 최근 라운드입니다.
- **지도 상수는 우리 지도의 것입니다.** 지도는 2040×880 육각 칸이고, 동쪽은 육각 칸 940열에서 시작합니다. 방법은 일반적이지만, 숫자는 그렇지 않습니다.
- **ATTILA에서 검증했습니다.** 개발은 Feral의 macOS 빌드에서 진행했으며(현재 *천하대동* 첫 공개 베타도 macOS용으로 배포 중), `twkit ps-gate` 등 Windows 패키징 게이트는 향후 Windows용 배포를 위해 마련되어 있습니다. 핸드북의 모든 항목에 적용 범위가 적혀 있습니다. "다른 타이틀에서도 아마 같을 것"이라는 말은 시험해 볼 가설로 다루세요.
- 지형 파이프라인은 게임에서 얻은 입력이 없으면 처음부터 끝까지 실행할 수 없고, 그 입력은 우리가 배포할 수 없습니다.
- 이 모드 자체의 메커니즘, 테이블, 텍스트는 여기에 없습니다. `twkit`에는 범용 부분만 있으며, 어떤 모드에서도 동작하도록 다시 썼습니다.

## 기여하기

풀 리퀘스트를 환영하며, 같은 형식(증상, 원인, 해결, 확인, 적용 범위)의 새 핸드북 항목도 환영합니다. [CONTRIBUTING.md](../../CONTRIBUTING.md)를 읽어 주세요. 요약하면, PR 하나에 변경 하나, 테스트 통과, 지도 단계는 결정적이어야 하고 게이트 출력을 함께 제출, 게임 데이터는 넣지 않기입니다.

## 크레디트

- [CampaignMapToolkit / CAIME](https://github.com/TW-Campaign-Map-Modding-Team/CampaignMapToolkit). 우리의 T2–T4 도구는 그 익스포터를 Python으로 옮긴 것입니다. [NOTICE](../../NOTICE)를 참고하세요.
- [RPFM](https://github.com/Frodo45127/rpfm). 팩과 데이터베이스 작업, 그리고 HLP 레이아웃 교차 확인에 사용했습니다.
- Total War: ATTILA의 Creative Assembly와 Feral Interactive. 이 프로젝트는 비공식 팬 프로젝트이며, 두 회사와 제휴하거나 승인받지 않았습니다.

## 라이선스

[LICENSE](../../LICENSE) / [NOTICE](../../NOTICE)를 참고하세요.

## 연락처

메인테이너: **harrypotermac@gmail.com**. 보안 보고는 공개 이슈가 아니라 이메일로 보내 주세요([SECURITY.md](../../SECURITY.md) 참고).
