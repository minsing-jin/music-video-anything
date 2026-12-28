# 기술 아키텍처 (Technical Architecture): music-video-anything

## 1. 설계 제1원칙: "LLM은 감독, 결정론적 엔진이 타임코드를 소유한다"

실패 사례 리서치(`Cutback`의 Claude Opus 직접 편집 11/11 문장 절단 및 재생시간 2배 환각, `TimeBolt` 17건 오디오 절단, `video-use` FFmpeg 타임스탬프 크래시)에서 확인한 가장 중요한 교훈은 다음과 같다.

- **LLM이 잘하는 것**: 레퍼런스 문법 해석, 곡 가사/무드에 맞는 **기승전결 스토리 아크 설계**, 어떤 샷을 어떤 감정 구간에 배치할지 **디렉팅**, 컨택트 시트 시각 검수.
- **LLM이 절대 직접 하면 안 되는 것**: 원시 FFmpeg 명령어 작성, 소수점 타임코드 암산, 클립 길이를 넘어서는 `in`/`out` 지정, 임의 NLE XML 문자열 생성.

따라서 `mva-engine`은 **엄격한 계층 분리 + 단일 타임라인 IR(`TimelineIR` ↔ OpenTimelineIO `.otio`)**로 설계한다.

```mermaid
flowchart LR
  subgraph IN[입력 자산]
    M[음원 MP3/WAV]
    C[보유 클립 폴더\nMP4/MOV/MKV]
    R[레퍼런스 영상\n선택: 파일/프리셋]
  end

  subgraph L1[Layer 1: 결정론적 신호·시각 분석]
    A1[audio.py\nBPM·비트·드롭·섹션]
    A2[reference.py\nEdit AST·패턴·색감\n→ MV_DIRECTION.md]
    A3[indexer.py\nvidx 패턴 샷 인덱싱\n선명도·움직임·얼굴·4×4 시트]
  end

  subgraph L2[Layer 2: 디렉터 & 검증기]
    D[director.py / Agent\n기승전결 매칭·중복 페널티\n3종 디렉터 컷 변주]
    V[validator.py\n바운드·FPS·비트정렬·연속중복\n100% 결정론적 검증]
  end

  subgraph L3[Layer 3: 렌더 & 프로 내보내기]
    FF[renderer.py\nFFmpeg 필터그래프\n컷·전환·색보정·비트줌·타이틀\n+ 렌더 후 QA]
    EX[exporters.py\n.otio · FCPXML 1.9\nCMX 3600 EDL · preview.html]
  end

  M --> A1 --> D
  R --> A2 --> D
  C --> A3 --> D
  D --> V --> FF
  V --> EX
```

---

## 2. 모듈별 상세 설계 (`engine/src/mva/`)

### 2.1 `audio.py` — 음악 구조·비트·드롭 분석기
- **표준 경로**: FFmpeg로 22.05kHz 모노 PCM 추출 → NumPy/SciPy 기반 온셋 엔벨로프(Spectral Flux / RMS 에너지) + 자기상관 템포 추정 + 비트 그리드 추적 + 에너지 급상승 기반 **Drop 감지** + 곡 길이 비율/에너지 변화 기반 **섹션 분할(`intro`, `verse`, `build`, `drop`/`chorus`, `bridge`, `outro`)**.
- **외부 무거운 의존성 최소화**: 순수 Python + `numpy` + `ffmpeg`로 macOS/Linux/Docker 어디서나 즉시 동작하고, `librosa`가 설치되어 있으면 자동으로 고정밀 `beat_track`을 활용하는 graceful upgrade 구조.
- **출력 (`audio_map.json`)**: `duration`, `bpm`, `beats[]`, `downbeats[]`, `drops[]`, `energy_curve[]`, `sections[]` (각 섹션의 `label`, `start`, `end`, `avg_energy`).

### 2.2 `reference.py` — 레퍼런스 영상 Edit AST 역설계 (`editast` 패턴)
- **입력**: 로컬 영상 파일(MP4/MOV) 또는 내장 감독 프리셋(`presets.py`). *(선택적으로 `yt-dlp` 설치 시 URL 다운로드 지원)*
- **추출 지표 (로컬 CPU 전용, 픽셀 미복제)**:
  1. **샷 경계 & 컷 리듬**: 프레임 간 히스토그램/SAD 변화량으로 컷 타임스탬프 추출 → 샷 길이 분포(`median_shot_sec`, `min_shot_sec`, `max_shot_sec`), 컷 밀도(`cuts_per_min`).
  2. **비트/드롭 가속 비율**: 레퍼런스 오디오의 드롭 전후 컷 속도 비율(`drop_acceleration_ratio`) 및 비트 적중률(`cut_on_beat_ratio`).
  3. **전환·모션·색감 문법**: 컷 경계 밝기 스파이크(`flash` 전환 비율), 페이드-투-블랙 비율, 평균 움직임 강도, 평균 채도·명도·색온도(warm/cool/neutral), 종횡비(`16:9` / `9:16` / `1:1`).
  4. **규칙 추론 (`patterns[]`)**: 예) `cut_every_n_beats(n=2.0, section="drop")`, `long_opening_hook(sec=4.2)`, `pacing_accelerates_at_drop(ratio=2.4x)`.
- **출력**: `reference_ast.json` + 사람이 읽고 에이전트가 바로 지침으로 삼는 **`MV_DIRECTION.md`** (레퍼런스의 픽셀/오디오는 저장하지 않음).

### 2.3 `indexer.py` — 저토큰 클립 인덱서 (`vidx` + `Versegen` 패턴)
- 사용자 클립 폴더 내 모든 영상(`.mp4`, `.mov`, `.mkv`, `.webm`)을 `ffprobe` + 샘플링 프레임으로 1회 인덱싱한다.
- **측정 항목 (클립 및 서브세그먼트 단위)**:
  - 메타데이터: 파일 해시(SHA-256 앞 12자), 절대/상대 경로, `duration`, `fps`, `width`, `height`, `has_audio`.
  - 품질 지표: `sharpness` (라플라시안 분산 — 흐린 컷 자동 제외), `brightness`, `contrast`, `saturation`, `color_temp` (`warm`/`cool`/`neutral`), `dominant_rgb`.
  - 움직임 에너지: 인접 샘플 프레임 차이 기반 `motion_score` (0.0~1.0) 및 **최적 하이라이트 윈도우(`best_windows[]`)** — 각 클립에서 흔들리지 않고 가장 역동적이거나 안정적인 구간을 자동 추천.
  - 인물/구도 지표: 중앙 영역 피부톤/대비/엣지 집중도 기반 휴리스틱(및 OpenCV Haar cascade 선택 지원)으로 `face_score` / `shot_size` (`closeup`/`medium`/`wide`) 태깅.
  - **4×4 컨택트 시트 (`contact_sheets/<clip_id>.jpg`)**: 16개 타임스탬프 라벨 타일을 1장의 저용량 JPEG로 생성. Claude Code 에이전트는 원본 영상을 통째로 보지 않고 **~600토큰 텍스트 요약(`clip_index_summary.md`) + 필요한 컷의 컨택트 시트만 `read`**하여 토큰을 6~18× 절감한다.

### 2.4 `director.py` — 스토리 아크 디렉터 & 3종 디렉터 컷 변주
- **입력**: `AudioMap` + `EditAST` (또는 프리셋) + `ClipIndex` + 선택적 사용자 프롬프트/스토리 노트 + 목표 길이(`target_duration`).
- **핵심 알고리즘 (Videoworks "Known Clip Trap" 해결)**:
  1. **섹션별 목표 컷 길이 계산**: `intro`(긴 호흡 3~5초) → `verse`(중간 2~3.5초) → `build`(점진 가속 1~2초) → `drop`/`chorus`(레퍼런스 비트 배수 0.5~1.5초) → `bridge`(감정 이완 2.5~4초) → `outro`(여운 페이드).
  2. **모든 컷 경계를 `AudioMap.beats`에 스냅** (±80ms 이내 최근접 비트/다운비트 정렬).
  3. **서사 에너지 매칭 + 중복 페널티**:
     - 섹션 에너지와 클립의 `motion_score`·`brightness`·`shot_size`를 매칭(예: Intro는 wide/저에너지, Drop은 high-motion/선명한 클립).
     - 직전 컷과 **동일 클립 연속 사용 금지**, 전체 사용 횟수에 지수적 감점(usage decay)을 걸어 보유 클립이 고르게 등장하도록 보장.
     - 클립의 색온도·밝기 흐름을 부드럽게 연결(color continuity bonus).
  4. **3종 디렉터 컷(Variants) 자동 생성**:
     - **Cut 1 — `reference_clone` (or `balanced_narrative`)**: 레퍼런스 문법과 곡 구조를 가장 충실히 따르는 메인 컷.
     - **Cut 2 — `cinema_slowburn`**: 긴 호흡·따뜻한 필름 그레이드·부드러운 디졸브/페이드·서정적 아크.
     - **Cut 3 — `hype_drop_flash`**: 드롭 구간 비트당 1~2컷 초고속 리듬·펀치 줌·화이트 플래시·고대비 LUT.

### 2.5 `validator.py` — 결정론적 타임라인 검증기 (환각 컷 0건)
렌더링 및 내보내기 직전 모든 `TimelineIR`은 아래 불변식을 통과해야 하며, 위반 시 자동 보정(clamp/snap) 또는 명확한 에러를 반환한다:
1. 모든 `source_clip_id`가 실제 존재하는 파일이며, `0 <= src_in < src_out <= clip.duration - 0.02`.
2. 모든 컷의 출력 길이 `>= 0.25s` (1프레임 글리치 방지).
3. 타임라인 연속성: `seg[i].timeline_out == seg[i+1].timeline_in` (갭/겹침 0건).
4. 총 길이 오차 `<= 0.1s` (지정 음원/목표 길이 대비).
5. 전환 길이 `transition_dur < min(prev.dur, next.dur) * 0.4` (FFmpeg `xfade` 크래시 방지).

### 2.6 `renderer.py` — FFmpeg 합성 엔진 + 자동 QA
- **결정론적 FFmpeg 파이프라인**:
  - 각 샷을 목표 해상도/FPS(1080p 30fps, 16:9 또는 9:16 크롭 cover)로 정규화 + **샷별 색보정(`eq`/색온도 룩)** + **비트 펀치 줌/미세 켄번즈 모션** + **전환(`hard`, `flash`, `dissolve`, `dip_black`, `wipe`)** + **오프닝/엔딩 타이틀 카드** 합성.
  - 마스터 음원 트랙을 `-shortest`와 페이드아웃으로 정확히 정렬하고, 선택적 EBU R128 라우드니스(`-14 LUFS`) 정규화 적용.
  - **렌더 후 자동 QA (`qa_check`)**: `ffprobe`로 출력 파일 실측 길이·해상도·오디오 스트림 존재·파일 크기 검증 + 컷 경계 스틸 프레임 샘플링.

### 2.7 `exporters.py` — 프로 NLE 라운드트립 & 시각 리뷰 보드
- **OpenTimelineIO (`.otio`)**: 표준 JSON 직렬화(의존성 없이 스펙 준수 출력) — DaVinci Resolve, Premiere Pro, After Effects 호환.
- **Final Cut Pro XML (`.fcpxml` v1.9)**: Final Cut Pro & DaVinci Resolve 즉시 임포트.
- **CMX 3600 EDL (`.edl`)**: Premiere Pro, Avid, Resolve 범용 호환.
- **`preview.html`**: 브라우저에서 오디오 에너지 곡선, 섹션별 컷 타임라인 바, 각 샷의 썸네일/출처/비트 정렬 여부, 그리고 3종 디렉터 컷 MP4를 한눈에 비교하는 독립형 HTML 리뷰 보드.

---

## 3. Claude Code / Cross-Agent Skill 구조 (`skills/music-video-anything/`)

`skills.sh`와 Claude Code Plugin Marketplace 양쪽에 동시 호환되도록 패키징한다:
- `.claude-plugin/marketplace.json` & `.claude-plugin/plugin.json`
- `skills/music-video-anything/SKILL.md`: YAML frontmatter + 6단계 에이전트 런북(intake → `mva analyze-audio` & `mva analyze-ref` → `mva index-clips` + 컨택트 시트 열람 → 스토리보드/타임라인 커스터마이징 → `preview.html` 승인 게이트 → `mva render` + `mva export` + QA).
- `skills/music-video-anything/references/`: `editing-grammar.md`, `story-arcs.md`, `qa-checklist.md`.

---

## 4. "1-Cup MV" 웹앱 아키텍처 (`web/`)

- **스택**: **Bun** 풀스택 서버 (`server.ts`, zero-bloat REST API + 정적 프론트엔드 `public/`) — 로컬 개발 시 바로 `engine/`의 `mva` CLI를 자식 프로세스로 구동해 **100% 실제 FFmpeg 편집/렌더링**을 수행하며, 클라우드 배포 시 동일한 API 계약을 **Cloudflare R2 + Modal 워커**로 교체할 수 있게 어댑터 분리.
- **핵심 UX 흐름**:
  1. **샘플 1-클릭 체험 모드** ("데모 클립으로 바로 뽑아보기") + **내 영상/음원/레퍼런스 드래그&드롭 업로드**.
  2. **감독 스타일 선택 또는 레퍼런스 업로드** (사전 추출 5대 감독 프리셋 포함).
  3. **실시간 잡 진행률 표시** (음원 분석 → 레퍼런스 분해 → 클립 인덱싱 → 3종 디렉터 컷 생성 → 렌더).
  4. **3종 디렉터 컷 가챠 카드 비교 뷰어**: 3개 컷을 나란히 재생·타임라인 시각화 비교 + "감독 셔플(리롤)" 버튼.
  5. **커피값 단건 결제 모달** (한국 ₩3,900 토스 / 글로벌 $4.99 Paddle 선택 + 테스트 모드 즉시 잠금해제 → 풀버전 MP4 + `.fcpxml`/`.edl`/`.otio` 다운로드).
