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
    A1[audio.py\n템포·비트·구간·분위기]
    A2[reference.py\n샷·반복 장면 그룹·색\n→ MV_DIRECTION.md]
    A3[indexer.py\n원본 컷 분리·장면 묶음\n동작 곡선·크롭]
  end

  subgraph L2[Layer 2: 디렉터 & 검증기]
    D[director.py\n레퍼런스 장면별 배역\n동작을 비트에 배치\n3종 컷]
    V[validator.py\n소스 구간만 수정\n컷 시각은 고정]
  end

  subgraph L3[Layer 3: 렌더 & 프로 내보내기]
    FF[renderer.py\n프레임 단위 렌더\n레퍼런스 색 매칭·자막\ncritic.py 실측]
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

### 2.1 `audio.py`: 박자, 구간, 분위기
- **템포**: 온셋 신호의 위상을 곡 전체에서 맞춰 0.01 BPM 단위로 찾는다. 자기상관 템포는 약 3 BPM 단위로 끊겨 1분이면 한 박 이상 밀린다(실측: 실제 126.0인 곡을 129.2로 판정).
- **비트**: 찾은 템포로 추적한 뒤 이웃 17박에 직선을 맞춰 프레임 단위 흔들림을 없앤다.
- **구간**: 마디별 화성·음색·음량이 함께 바뀌는 지점에서 나누고 음량 변화로 이름을 붙인다.
- **분위기**: 템포·타격감·음량으로 에너지, 장단조·템포·밝기로 밝음/어두움을 잰다.
- **`find_song_offset`**: 노래와 레퍼런스가 같은 음원인지 온셋 상관으로 판정하고 시작 차이를 구한다.

### 2.2 `shots.py`, `vision.py`: 공통 부품
- **`shots.py`**: 주변 프레임보다 튀는 변화만 컷으로 본다. 레퍼런스와 사용자 클립 양쪽에 쓴다.
- **`vision.py`**: SigLIP2(이미지·텍스트 임베딩, Apache-2.0)와 YuNet(얼굴)을 ONNX로 CPU에서 돌린다. 첫 실행 때 약 380MB를 한 번 내려받고 커밋 해시로 고정한다. 클라우드로 영상을 보내지 않는다.

### 2.3 `reference.py`: 레퍼런스 읽기
- 30fps로 컷을 찾고, 거의 같은 두 화면 사이의 변화(저프레임 애니메이션, 조명 플래시)는 한 샷으로 합친다.
- 샷마다 움직임, 에너지, 밝음, 클로즈업 정도, 얼굴 크기, 색(평균·대비·채도), 보컬 유무를 잰다.
- 임베딩을 묶어 **반복해서 돌아오는 장면(그룹 A, B, C…)**을 찾는다. 이 그룹이 배역이다.
- 픽셀과 오디오는 결과물에 들어가지 않는다. 출력은 `reference_ast.json`과 `MV_DIRECTION.md`.

### 2.4 `indexer.py`: 내 클립 읽기
- 클립을 원본의 실제 컷에서 나눈 뒤 최대 2초짜리 순간으로 쪼갠다. 원본에 이미 있던 컷을 걸치지 않으므로 의도하지 않은 화면 전환이 끼지 않는다.
- 검은 띠, 채팅창, 구석의 웹캠 화면을 잘라낼 영역을 정한다.
- 프레임 단위 움직임 곡선과 동작이 **멈추거나 꺾이는 순간**(`accent_curve`)을 저장한다.
- 움직이는 화면 위에 고정된 글자 모양 표시(방송사 로고)를 찾아 `logos`에 저장한다. 배경도 멈춰 있는 반투명 로고는 찾지 못한다.

### 2.5 `director.py`: 배역과 배치
1. **슬롯**: 레퍼런스가 같은 음원이면 컷 시각을 프레임 그대로 옮긴다. 다른 음원이면 곡 구간마다 에너지가 비슷한 레퍼런스 구간을 골라, 샷 길이를 박 수로 환산해 반 박 격자에 놓는다.
2. **배역**: 레퍼런스 그룹마다 내 장면 하나를 배정한다(헝가리안 할당). 움직임·에너지·밝기·클로즈업은 각 영상 안의 순위로 비교한다. 애니메이션과 실사처럼 절대값이 다른 소스를 비교하기 위해서다.
3. **배치**: 배정된 장면 안에서 동작이 비트에 떨어지는 시점을 고른다. 속도는 0.92~1.08배 안에서만 바꾼다. 레퍼런스가 같은 짧은 화면을 반복하면 내 영상도 같은 순간을 반복한다.
   - 박마다 동작 속도를 맞추는 재타이밍은 시도했지만 넣지 않았다. 춤 클립에서 픽셀 변화와 관절 꺾임(MoveNet) 모두 원곡 박에 맞는 정도가 우연의 약 1.3배에 그쳐 개별 동작 위치를 믿을 수 없었고, 완성 영상에서 재본 `movement_on_beat_x`는 한 곡이 1.00→0.88로 나빠졌고, 다른 곡은 0.73→0.94로 올랐지만 우연 수준(1.0)을 넘지 못했다.
4. **화면**: 레퍼런스 얼굴 크기에 맞춰 최대 1.7배까지 당겨 자른다. 샷 안에서 카메라를 움직이지 않는다.

| 컷 | 구성 |
|---|---|
| `cut_01_reference` | 레퍼런스 순서·길이·색 그대로 |
| `cut_02_recast` | 같은 구성, 다른 배역 |
| `cut_03_song` | 노래 구절과 박자 우선 |

### 2.6 `validator.py`
타임라인 위치는 음악이 정한다. 검증기는 소스 구간만 고치고 컷 시각은 건드리지 않는다. 이전 버전은 짧은 소스에 맞춰 컷을 당겨 뒤의 모든 컷이 비트에서 밀렸다(Toca 결과물의 32%가 80ms 넘게 어긋남).

### 2.7 `renderer.py`, `lyrics.py`, `critic.py`
- 세그먼트마다 정확한 프레임 수로 인코딩해 이어 붙인다.
- 색은 샷별로 레퍼런스 샷의 평균색·대비·채도 쪽으로 45%만 옮긴다. 찾은 로고는 크롭 전에 `delogo`로 지운다.
- **자막**: Whisper 단어 시각으로 숨 쉬는 지점에서 짧게 끊는다. 사용자가 가사를 붙여넣으면 들린 글자와 순서대로 맞춰 그 시각에 올리고, 부르지 않은 줄은 뺀다. 부른 단어는 밝게, 남은 단어는 흐리게 보인다.
- `critic.py`는 완성 MP4의 프레임을 다시 읽어 컷 밀림, 비트 일치, 레퍼런스와의 움직임 상관, 색 차이를 잰다. **종합 점수는 없다.** 이전 버전은 디렉터가 스스로 붙인 라벨을 채점해 어색한 결과에 98점을 줬다. 느낌은 사람이 보고 판단한다.

### 2.8 `exporters.py`: NLE 내보내기와 리뷰 보드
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
- **UX 흐름**:
  1. **입력**: 레퍼런스(가장 크게), 내 클립, 노래. 레퍼런스와 노래는 파일 또는 유튜브 링크. 레퍼런스가 없을 때만 스타일·분위기 선택이 나온다.
  2. **진행**: 엔진이 stderr로 내보내는 `@@mva {"stage","pct","detail"}`를 서버가 실시간으로 읽어 실제 단계와 퍼센트를 보여준다.
  3. **결과**: 큰 플레이어, 3종 컷 전환(재생 위치 유지), 레퍼런스 동기 비교, 곡 에너지 위의 장면 타임라인, 레퍼런스 장면 ↔ 내 클립 배역표.
  4. **다시 뽑기**: 시드만 바꾼다. 분석 결과는 재사용한다(`out/_analysis.json`).
  5. **결제 모달**은 시뮬레이션이다(실결제 미연동). 해금하면 1080p로 다시 렌더하고 `.fcpxml`/`.edl`/`.otio`를 연다.
