<p align="center"><img src="../images/hero.jpg" alt="육각 격자가 겹쳐진 동아시아 수묵 전역 지도" width="100%"></p>

<h1 align="center">천하대동(天下大同, All Under Heaven) · 툴킷</h1>

<p align="center"><b>AI와 협업해 Total War: ATTILA의 캠페인 지도를 서기 395년 동아시아로 다시 만든 코드 전체.</b><br>
포맷 컴파일러, 결정적 지형 파이프라인, 바닐라를 자로 삼는 품질 게이트.</p>

<p align="center">
  <a href="../../README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.zh-TW.md">繁體中文</a> ·
  <a href="README.ja.md">日本語</a> · <b>한국어</b> · <a href="README.ru.md">Русский</a>
</p>

---

## 소개

『천하대동』은 Total War: ATTILA용 무료 모드입니다. 타림 분지부터 일본까지, 새 주(州)와 강, 산맥, 도로, 관문, 만리장성을 캠페인 지도에 더합니다. 개발자 한 명이 여러 AI 코딩 도우미(Claude, Codex, Antigravity, GLM)와 함께 약 40일 만에 만들었습니다.

이 저장소에는 그 지도를 만든 **코드**가 있습니다.

| 구성 | 역할 | 위치 |
|---|---|---|
| **포맷 컴파일러** | `map.hex`, `map_data.esf`, `pathfinding.ppd`, `hlp_data.esf`, `borders.pbd`, `trade_routes.ptd`, lookup TGA, `dynamic_resources.esf`를 읽고 쓰고 다시 생성합니다. 정식판 파일과 바이트 단위로 왕복 일치합니다. | [`pytools/`](../../pytools) |
| **팩 도구** | PFH4 `.pack` 읽기·쓰기, 팩 유형 게이트, RPFM 서버 연동 | [`tools/pack.py`](../../tools/pack.py) |
| **지형 파이프라인 v2** | 높이 → 파생 레이어 → 물 → 도로와 강 → 숲·지표·눈·바다 → 마지막에 로직을 한 번만 재계산. 모든 단계는 팩을 받아 팩을 내놓고, 결과는 결정적입니다. | [`out/codex_tasks/terrain_v2/`](../../out/codex_tasks/terrain_v2) |
| **mapcheck** | 지도 결함 검출기 9종(D1–D9). 같은 지도의 손대지 않은 바닐라 쪽으로 보정되어 있습니다. | [`tools/mapcheck/`](../../tools/mapcheck) |

> **게임 파일은 전혀 포함하지 않습니다.** 모든 도구는 *직접 설치한* ATTILA를 읽습니다.

<p align="center"><img src="../diagrams/pipeline.svg" alt="파이프라인 개요" width="100%"></p>

## 핵심 설계

1. **바닐라가 자(尺)다.** 지도 서쪽 절반은 정식판과 바이트 단위로 같습니다. 검출기는 서쪽에서 0점이 나오도록 맞춥니다. 바닐라 쪽에서 경고를 내는 검출기는 보정이 잘못된 것이므로 `WEST_FAIL`로 그 실행을 실패시킵니다. 나무 밀도, 위도별 설선, 산 데칼 간격, 해안에서의 거리별 바다색은 모두 **바닐라에서 실측**한 값입니다.
2. **팩을 넣고 팩을 낸다. 결정적으로.** 각 단계는 자신이 바꿀 수 있는 멤버를 선언합니다. 게이트 `G1 MEMBERS`가 나머지 멤버가 1바이트도 바뀌지 않았음을 확인합니다. 같은 입력으로 두 번 실행하면 sha256이 같습니다. 입력은 `SHA256SUMS_*`로 고정하고, 어떤 기능이든 끄면 출력이 바이트 단위로 원래대로 돌아가므로 이분 탐색으로 원인을 좁힐 수 있습니다.
3. **계곡이 먼저, 산은 그 사이에.** 강과 도로의 뼈대를 먼저 깔고 그 사이에 산맥을 올립니다. 강은 바닐라 계곡 단면을 따라 반드시 아래쪽으로 깎습니다.
4. **로직 재생성은 한 번만.** 물·나루·도로·능선 단계는 마스크만 쓰고, 마지막에 `logic_regen_step.py`가 경로 탐색과 map_data를 한꺼번에 다시 만듭니다.
5. **도로는 그래프 문제.** 짝이 맞는 간선만 남기고 막다른 길을 잘라 냅니다. 그다음 육괴마다 다중 출발점 다익스트라로 모든 도시를 잇습니다. 작은 강은 바닐라 2×2 강 조각으로 만든, 내리막으로 흐르는 트리입니다.
6. **사람이 보기 전에 게이트부터.** D1–D9와 `compare.py`가 `NOT_WORSE`인지 판정합니다. 최종 판단은 플레이어 시점에서 바닐라와 나란히 놓고 사람이 눈으로 합니다.

<p align="center"><img src="../images/gates.jpg" alt="성문에서 지도를 검사하는 수문장" width="80%"></p>

```mermaid
sequenceDiagram
    participant H as 개발자
    participant C as Claude (지휘·검수)
    participant W as Codex / Antigravity / GLM (구현)
    participant G as 게이트
    H->>C: 목표와 취향 (바닐라답게, 재미있게)
    C->>W: 작업 지시서: 고정 입력, 변경 가능 멤버, 게이트, 완료 기준
    W->>G: 자체 게이트 실행, REPORT와 SHA256SUMS
    G-->>C: PASS / FAIL
    C->>H: 통합, 또는 실패 줄을 붙여 반려
```

<p align="center"><img src="../images/collab.jpg" alt="지도 장인과 기계 서기들" width="80%"></p>

## 빠른 시작

```bash
git clone https://github.com/chrislitality-svg/all-under-heaven-toolkit.git
cd all-under-heaven-toolkit
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest
```

<p align="center"><img src="../diagrams/grids.svg" alt="지도 하나, 좌표계 넷" width="100%"></p>

## 한계

연구용 코드이며 주석 일부는 중국어입니다. 상수는 우리 지도 전용(2040×880 헥스, 동쪽은 940열부터)이고, ATTILA만 지원합니다. 모드 본체 콘텐츠(Lua, DB, 텍스트)는 포함하지 않습니다.

## 기여 · 라이선스 · 연락처

Pull Request를 환영합니다. 먼저 [CONTRIBUTING.md](../../CONTRIBUTING.md)를 읽어 주세요. 라이선스는 [LICENSE](../../LICENSE)와 [NOTICE](../../NOTICE)를 참고하세요. 연락처: **harrypotermac@gmail.com**
