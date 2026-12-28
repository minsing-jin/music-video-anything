# 제품 기획서 (Product Plan): music-video-anything

## 1. 문제 정의 & 제품 비전

### 1.1 핵심 문제
1. **음악은 이미 누구나 1분 만에 만든다.** Suno, Udio, Google Lyria 등으로 완성도 높은 곡을 뽑거나 인디 아티스트가 곡을 녹음하는 장벽은 사라졌다.
2. **그러나 보유 영상으로 뮤직비디오를 편집하는 도구는 비어 있다.**
   - 여행·일상·브이로그·촬영본·공연 멀티테이크·매드무비 소스는 넘치지만, 이를 **음원의 기승전결에 맞춰 스토리 있게 편집**하려면 Premiere/DaVinci에서 수 시간~수 일이 걸린다.
   - 기존 AI 편집 툴은 **① 기계적 비트 스냅 몽타주**(CapCut AutoCut, Onset Engine, Rotor — 서사·취향 부재)와 **② 대사 기반 말편집**(Cutback, Descript, OpusClip — 음악 구조 무시)으로 양분돼 있다.
   - AI 영상 생성(디퓨전) 기반 MV 툴은 3분 1편에 **$16~$125+**가 들고 캐릭터 드리프트·"AI 슬롭" 반발이 크다.
3. **"이 영상처럼 편집해줘"를 해주는 도구가 없다.**
   - 론칭 비디오 영역에서는 `promo-video-skill`·`motion-graphic-skill`·`launchvideo.dev`가 *"레퍼런스 영상을 보고 문법을 문서화한 뒤 내 자산으로 재조립"*하는 패턴의 압도적 완성도를 증명했다.
   - 이를 **기존 영상 클립 → 뮤직비디오 편집**에 적용하면 저작권·원가·AI 슬롭 문제를 모두 피하면서 "내 취향대로 편집된 MV"를 만들 수 있다.

### 1.2 제품 한 줄 정의
> **내 영상 클립들 + 음원 + (선택) 레퍼런스 영상 → 레퍼런스의 편집 문법을 학습해 기승전결이 있는 뮤직비디오 3종 디렉터 컷(MP4 + FCPXML/EDL/OTIO)으로 자동 편집해주는 AI 에이전트.**

---

## 2. 타깃 페르소나 & 지원 영상 유형

| 페르소나 | 보유 소스 | 핵심 니즈 | 주력 표면 |
|---|---|---|---|
| **A. 일상·여행·AI 음악 크리에이터** | 스마트폰 영상 10~40개 + Suno/좋아하는 곡 | 편집 프로그램 열기 귀찮음. 커피값으로 재미있게 내 영상 MV 3가지 버전 뽑아 쇼츠/릴스 공유 | **Phase 2 웹앱 ("1-Cup MV")** |
| **B. 인디 뮤지션·영상 편집자·바이브코더** | 4K 촬영본·공연/립싱크 멀티테이크 수십 GB + 마스터 음원 | 클라우드 업로드 불가(용량/미발매 음원 보안), 레퍼런스 MV 리듬 복제 후 Premiere/Resolve에서 미세 수정 | **Phase 1 Claude Code / Agent Skill (`mva` CLI)** |
| **C. 팬메이드·매드무비(AMV/FMV) 제작자** | 영화·애니·게임 클립 + 좋아하는 곡 | 비트·드롭에 칼같이 맞춘 고에너지 컷·플래시·줌·스피드램프 | **스킬 + 웹앱 모두** |

### 지원 영상 유형별 인덱싱 우선순위
1. **1순위 (범용 일상·여행·매드무비)**: 샷 경계(`PySceneDetect`/프레임 차이), 광학 흐름/움직임 에너지, 선명도(블러 컷 제외), 노출·색온도·대표 팔레트, 구도/피사체 존재, 4×4 컨택트 시트.
2. **2순위 (인물·퍼포먼스/립싱크 테이크)**: 얼굴 감지 비율, 클로즈업/미디엄/와이드 샷 크기 추정, 보컬 구간 우선 배치를 위한 정면 인물 스코어링.

---

## 3. 사용자 여정 (User Journey)

### 3.1 표면 A: Claude Code / Cross-Agent Skill (Phase 1)
```text
사용자: "/music-video-anything ./clips ./song.mp3 --ref https://youtube.com/...
        '여름밤 도쿄를 떠나며 그리워하는 분위기'로 60초 MV 만들어줘"

Step 1 [Audio]      mva analyze-audio   → BPM, 비트 그리드, 드롭, Verse/Chorus/Bridge 에너지 곡선
Step 2 [Reference]  mva analyze-ref     → Edit AST + 패턴 추론 + MV_DIRECTION.md 작성
Step 3 [Index]      mva index-clips     → 클립 1회 로컬 인덱싱 + 4×4 컨택트 시트 (토큰 6~18× 절감)
Step 4 [Direct]     Agent + mva plan    → STORYBOARD.md & 3종 디렉터 컷 타임라인 IR (.otio/.json)
                                          + 결정론적 스키마 검증 (환각 타임코드 0건)
Step 5 [Gate]       preview.html        → 사용자에게 콘티·샷 배치·예상 리듬 확인/수정 요청
Step 6 [Render+QA]  mva render + export → 16:9 / 9:16 MP4 + FCPXML/EDL/OTIO + 자동 QA 리포트
```

### 3.2 표면 B: "1-Cup MV" 커피값 웹앱 (Phase 2)
```text
1. [Drop]     폰 영상 5~30개 + 노래(MP3/WAV) + 레퍼런스 영상 또는 감독 프리셋 선택 (로그인 불필요)
2. [Analyze]  브라우저/서버 경량 분석 (10~30초) → 곡 하이라이트 구간 자동 감지
3. [Gacha]    "무료 15초 맛보기" + 3가지 디렉터 스타일 카드 뽑기
              (예: Cut A 'Reference Clone' / Cut B 'Cinematic Slow-Burn' / Cut C 'Hype Drop Flash')
4. [Unlock]   마음에 든 스타일 선택 → 커피값 1회 결제 (₩3,900 / $4.99)
              → 풀 3분 1080p MP4 3종 모두 다운로드 + 무료 리롤 2회 + FCPXML/EDL 내보내기 해금
```

---

## 4. 2단계 로드맵 & GO/NO-GO 게이트

| 단계 | 기간 | 핵심 산출물 | 다음 단계 진입 게이트 (Exit Criteria) |
|---|---|---|---|
| **Phase 1: 공유 코어 + Agent Skill** | 1~3주차 | `mva-engine` CLI, `SKILL.md`, `.claude-plugin`, `preview.html`, FCPXML/EDL/OTIO 내보내기, 자동 테스트 | ① 실제 클립 세트 5편 이상 완주 ② 타임코드/클립 범위 오류 **0건** ③ `skills.sh` 등록 및 초기 데모 쇼케이스 공개 |
| **Phase 2: "1-Cup MV" 커피값 웹앱** | 4~6주차 | 웹 스튜디오(로컬/클라우드 워커 공용), 3종 디렉터 컷 뽑기 뷰어, 토스페이먼츠(KR)/Paddle(Global) 체크아웃, R2 7일 TTL 자동 파기 | ① 30초~3분 건당 실측 COGS **≤$0.25** ② 무료 프리뷰→결제 전환율 **≥10%** ③ 건당 매출총이익률 **≥80%** |
| **Phase 3: 프로 & 생태계 확장 (후속)** | 7주차+ | MCP 서버(`mva mcp`), HyperFrames 고급 키네틱 가사 팩, DaVinci/Premiere 직접 브리지, 커스텀 스타일 팩 마켓 | 별도 프리플라이트로 범위 승인 후 진행 |

---

## 5. 비목표 (Non-Goals — 지금 만들지 않는 것)
- **AI 디퓨전 영상 생성(Veo/Kling/Seedance 래핑)**: 원가 폭증($16~$125)과 AI 슬롭 반발을 유발하므로 코어 범위에서 제외.
- **무거운 네이티브 데스크톱 NLE(Premiere/CapCut 복제)**: GoPro Quik Desktop처럼 유지보수 함정에 빠지지 않고, 대신 **FCPXML/EDL/OTIO**로 기존 NLE와 연결한다.
- **월정액 구독 강요**: Rotor Videos·Magisto의 간헐적 사용 이탈을 반복하지 않는다.
