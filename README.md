# music-video-anything (`mva`)

> **Give an agent your existing video clips, a song, and an optional reference video. Get a beat-locked, story-driven music video — plus editable FCPXML / EDL / OTIO timelines — with zero AI video generation cost.**

**music-video-anything**는 AI 디퓨전으로 어설픈 영상을 새로 생성하지 않고, **이미 갖고 있는 촬영본·폰 영상·B-roll·매드무비 클립**을 레퍼런스 영상의 편집 문법(컷 리듬·전환·색감·에너지 아크)과 음원 구조(BPM·비트·드롭·Verse/Chorus/Bridge)에 맞춰 **스토리형 뮤직비디오로 자동 편집**하는 공유 엔진(`mva-engine`) + Claude Code/Cross-Agent 스킬 + 커피값 단건 웹앱(**1-Cup MV**) 모노레포입니다.

---

## 데모

왼쪽이 레퍼런스(Toca Toca 애니 댄스 MV), 오른쪽이 방송 클립 6개로 다시 편집한 결과입니다(`cut_01_reference`, 45초). 소리를 켜고 보세요.

https://github.com/user-attachments/assets/3791a96c-2b07-4ad6-bd27-62511ca9aa14

완성 영상에서 잰 값: 계획한 컷 100%가 화면에 보임, 컷 밀림 0프레임(p90), 컷의 74%가 비트·반 비트 60ms 이내. 춤 동작 자체의 박자 일치는 1.09(1.0이 우연)로 아직 약합니다.

> 데모에 나오는 음악, 애니메이션, 방송 영상의 권리는 각 원저작자에게 있습니다. 기술 시연용이며 이 저장소의 MIT 라이선스 대상이 아닙니다.

---

## 왜 만들었나 (Core Thesis)

- **AI 음악은 1분이면 나오지만, 편집은 여전히 고통이다.** Suno/Udio/Lyria로 곡을 뽑거나 인디 음원을 녹음한 뒤, 갤러리의 20\~50개 클립을 스토리 있게 편집해 줄 도구는 비어 있습니다.
- **기존 영상 편집은 AI 영상 생성보다 원가가 100\~400배 싸다.** 기획 단계 추정으로 3분 풀 1080p MV의 클라우드 편집 원가는 **\~$0.13(₩180)**, 다시 자르는 리롤 원가는 **\~$0.01\~$0.03(₩15\~₩40)**입니다. 현재 엔진은 로컬 CPU에서 돕니다.
- **"커피 한 잔(₩3,900 / $4.99)으로 3가지 디렉터 컷 뽑기"**가 풀 3분 MV에서도 **80\~90% 매출총이익률**로 성립한다는 가정입니다(웹앱 결제는 아직 시뮬레이션).
- **선행 최고 플레이어들의 장점만 결합했다:**
  - `editast` (`video-reverse-engineer`): 레퍼런스 영상의 컷/비트/전환/모션/색감을 Edit AST와 규칙(`patterns`)으로 역설계
  - `vidx`: 클립을 로컬 1회 인덱싱 + 4×4 컨택트 시트 생성으로 에이전트 토큰 **6\~18× 절감**
  - `eisencut`: 음원 구조·클립 품질(선명도/움직임/얼굴/색감)·감독 디렉팅·렌더 QA 루프
  - `promo-video-skill` / `motion-graphic-skill`: `MV_DIRECTION.md` → `STORYBOARD.md` → 승인 게이트 → 검수 워크플로
  - `Versegen` / `TONTRIA` / `OpenTimelineIO`: FCPXML / CMX 3600 EDL / `.otio` 프로 NLE 라운드트립 내보내기

---

## 레포지토리 구조

```text
music-video-anything/
├── docs/
│   ├── DEVLOG.md               # 전체 작업 기록, 버전별 변화와 현재 한계
│   ├── PRO_MV_CRAFT.md         # 현업 MV 편집 기법 정리
│   ├── VIRAL_MV_GAP_ANALYSIS.md # 히트 리에딧 MV 분석
│   ├── PLAN.md                 # 제품 기획서 (사용자 여정, 2단계 로드맵, 성공 게이트)
│   ├── STRATEGY.md             # 사업·수익화 전략 (커피값 3종 뽑기, 단위경제, 규제/저작권 회피)
│   ├── ARCHITECTURE.md         # 기술 아키텍처 (결정론적 IR, 환각 컷 0건 설계, 스킬↔웹 공유)
│   └── MARKET_RESEARCH.md      # 7개 권역·오픈소스·실패 포스트모템 리서치 종합
├── engine/                     # 공유 Python 코어 엔진 (mva-engine / `mva` CLI)
│   ├── pyproject.toml
│   ├── src/mva/
│   │   ├── models.py           # Pydantic v2 스키마 (AudioMap, EditAST, ClipIndex, TimelineIR)
│   │   ├── audio.py            # 템포, 비트, 구간, 분위기, 같은 음원 판정
│   │   ├── shots.py            # 컷 검출
│   │   ├── vision.py           # 로컬 이미지·텍스트 임베딩, 얼굴 검출
│   │   ├── reference.py        # 레퍼런스 샷, 반복 장면 그룹, 색 → MV_DIRECTION.md
│   │   ├── indexer.py          # 내 클립을 원본 컷 단위 순간으로 분해, 장면 묶음
│   │   ├── director.py         # 레퍼런스 장면에 내 장면 배정, 동작을 비트에 배치
│   │   ├── validator.py        # 소스 구간 검증 (컷 시각은 고정)
│   │   ├── renderer.py         # 프레임 단위 렌더, 레퍼런스 색 매칭, 자막
│   │   ├── lyrics.py           # 가사 받아쓰기와 정렬
│   │   ├── media.py, fetcher.py # FFmpeg 입출력, URL 내려받기
│   │   ├── critic.py           # 완성 MP4 실측
│   │   ├── exporters.py        # OpenTimelineIO (.otio) · FCPXML 1.9 · CMX 3600 EDL · preview.html
│   │   ├── presets.py          # 사전 추출된 감독 문법 프리셋 (Hype, Cinema, Indie Film, Flash AMV 등)
│   │   ├── demo.py             # 합성 테스트 클립·레퍼런스·비트 음원 생성기 (오프라인 즉시 체험)
│   │   └── cli.py              # `mva` CLI 엔트리포인트 (JSON 출력 + 파이프라인 일괄 실행)
│   └── tests/                  # pytest 단위·통합 검증 스위트
├── skills/
│   └── music-video-anything/   # Claude Code / Codex / Cursor Cross-Agent Skill
│       ├── SKILL.md            # 6단계 MV 감독 워크플로 런북
│       └── references/         # 레퍼런스 문법·스토리보드·컷 어휘·QA 체크리스트
├── .claude-plugin/
│   ├── marketplace.json        # Claude Code Plugin Marketplace 매니페스트
│   └── plugin.json
└── web/                        # "1-Cup MV" 커피값 3종 디렉터 컷 뽑기 웹앱 (Bun + Next-free 경량 풀스택)
    ├── package.json
    ├── server.ts               # API 서버 (클립/음원/레퍼런스 업로드, mva-engine 실행, 체크아웃 시뮬레이션)
    └── public/                 # 프론트엔드 (스튜디오 UI, 3종 디렉터 컷 가챠 뷰어, 타임라인, NLE 다운로드)
```

---

## 빠른 시작 (Quick Start)

### 1. 엔진 설치 (`uv` 권장)

```bash
cd engine
uv sync
```

### 2. 오프라인 데모 1분 완주 (합성 클립 + 비트 음원 + 레퍼런스 → 3종 디렉터 컷 렌더)

```bash
cd engine
uv run mva demo-assets ./workspace/demo
uv run mva auto \
  --clips ./workspace/demo/clips \
  --music ./workspace/demo/song.wav \
  --reference ./workspace/demo/reference.mp4 \
  --variants 3 \
  --out ./workspace/out
```

첫 실행은 영상 인식 모델(약 380MB)과 가사 모델(약 1.6GB)을 한 번 내려받습니다. 가사를 정확히 넣으려면 한 줄씩 적은 텍스트 파일을 `--lyrics lyrics.txt`로 주고, 자막이 필요 없으면 `--no-lyrics`.

출력물:
- `cuts/cut_01_reference.mp4`: 레퍼런스의 순서·길이·색을 그대로 따른 컷
- `cuts/cut_02_recast.mp4`: 같은 구성에 다른 배역
- `cuts/cut_03_song.mp4`: 가사 구절과 박자 우선
- `cuts/compare_ref_vs_remake.mp4`: 레퍼런스와 결과를 나란히 놓은 비교 영상
- `cuts/*.otio`, `*.fcpxml`, `*.edl`: Premiere Pro, DaVinci Resolve, Final Cut Pro용 타임라인
- `MV_DIRECTION.md`, `STORYBOARD.md`: 레퍼런스 샷 표와 컷별 배역표
- `CRITIC_REPORT.md`: 완성 MP4를 다시 읽은 실측값(종합 점수 없음)

### 3. Claude Code / Cross-Agent 스킬 설치

```bash
# 방법 1: 프로젝트/개인 스킬로 바로 복사
cp -r skills/music-video-anything ~/.claude/skills/music-video-anything

# 방법 2: Claude Code Plugin Marketplace
# /plugin marketplace add minsing-jin/music-video-anything
# /plugin install music-video-anything@music-video-anything

# 방법 3: Vercel skills.sh Cross-Agent CLI
# npx skills add minsing-jin/music-video-anything
```

### 4. "1-Cup MV" 웹앱 실행

```bash
cd web
bun install
bun run dev
# → http://localhost:3100
```

---

## 문서 목록

- [작업 기록 (`docs/DEVLOG.md`)](docs/DEVLOG.md)
- [현업 MV 편집 기법 (`docs/PRO_MV_CRAFT.md`)](docs/PRO_MV_CRAFT.md)
- [히트 리에딧 MV 분석 (`docs/VIRAL_MV_GAP_ANALYSIS.md`)](docs/VIRAL_MV_GAP_ANALYSIS.md)
- [제품 기획서 (`docs/PLAN.md`)](docs/PLAN.md)
- [사업·수익화 전략 (`docs/STRATEGY.md`)](docs/STRATEGY.md)
- [기술 아키텍처 (`docs/ARCHITECTURE.md`)](docs/ARCHITECTURE.md)
- [글로벌 시장·오픈소스·실패 사례 리서치 (`docs/MARKET_RESEARCH.md`)](docs/MARKET_RESEARCH.md)

## 라이선스

MIT
