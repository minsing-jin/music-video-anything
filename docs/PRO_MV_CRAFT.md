# 현업 뮤직비디오 편집 기술 핸드북 (Pro MV Editing Craft)

> 본 문서는 실제 K-Pop·힙합·팝·인디 뮤직비디오 편집자 워크플로(Walter Murch *Rule of Six*, Maxime Pozzi), ISMIR 2021 548편 공식 MV 데이터셋, ITU-R BT.1359 방송 심리음향 표준, 측정 기반 SFX/색보정 파이프라인을 종합해 **`mva-engine` 코드와 Agent Skill 런북에 직접 구현하는 실행 규격**이다.

---

## 1. 리듬 & 컷 타이밍 기술 (Psychoacoustic Timing)

### 1.1 프리비트 선행 컷팅 (Pre-Beat Anticipatory Cutting, ITU-R BT.1359)
- **원칙**: 컷은 절대 비트 *뒤에* 떨어지면 안 된다. **비트보다 1\~2프레임 앞서(`-35ms ~ -67ms`, 30fps 기준 `-2프레임 = -66.7ms`)** 화면이 바뀌어야 인간의 뇌가 "음악과 정확히 꽂혔다"고 느낀다.
- **근거**: [ITU-R BT.1359](https://www.itu.int/dms_pubrec/itu-r/rec/bt/R-REC-BT.1359-1-199811-I!!PDF-E.pdf) 심리음향 표준상 오디오가 영상보다 **\~45ms**만 빨라도 인간은 "싱크 밀림"을 감지하지만, 영상이 오디오보다 **\~125ms** 먼저 나오는 것은 자연스럽게 수용한다.
- **`mva-engine` 구현**: `director.py`의 `_snap_to_nearest_beat()`가 모든 비트 컷 경계에 `-0.050s` (`-1.5프레임` @ 30fps) 선행 오프셋을 적용.

### 1.2 구절 기반 완급 조절 (Anti-Metronome Rule, ISMIR 2021 548 OMVs)
- **원칙**: 곡 전체를 1비트마다 기계적으로 자르지 않는다. **85\~95%는 깨끗한 하드 컷**, 평소에는 **가사 구절 / 4비트 마디(1\~2바, 1.8\~4.5초)** 단위로 호흡하고, 빌드업·드롭에서만 컷 밀도를 올린다.
- **템포 옥타브 오류 방지**: 감지 BPM을 `[70, 150]` 범위로 정규화해 2배속/반배속 오판을 차단.
- **구간별 A-Plot(보컬/주인공) vs B-Plot(스토리/리액션/B-roll) 비율**:
  - **Intro**: B-Plot 70\~80% (분위기·공간 설정, 첫 보컬까지 호흡 유지)
  - **Verse**: A 40\~50% ↔ B 50\~60% (가사 전달 + 리액션 컷어웨이 교차)
  - **Pre-Chorus / Build**: A 60% / B 40% (점진 가속)
  - **Chorus / Drop**: A 75\~85% (주인공 댄스/퍼포먼스 클라이맥스 + 반복 후렴 비주얼 월드)
  - **Bridge**: B 70\~80% (시각적 환기·이완)
  - **Outro**: B 70% (도입부 모티프 회수, 반드시 마디 끝/다운비트에서 해소)

### 1.3 액션-온-비트 슬립 & 매치-온-액션 (Action-on-Beat Slip)
- 클립의 첫 프레임을 비트에 맞추지 말고, **클립 내 동작 피크(`peak_time`)가 비트에 정확히 꽂히도록 `src_in`을 2\~6프레임 앞당겨 슬립**한다.
- 같은 동작이 이어질 때는 2\~4프레임 앞당겨 스킵해야 버벅임 없이 매끄럽게 이어진다.

---

## 2. 샷 사이즈 대비 · Eye-Trace · Walter Murch 6법칙

### 2.1 Walter Murch *Rule of Six* (MV 가중치 적용)
1. **감정 (35%)** — 곡 구간 에너지/무드와 인물 표정·조명 일치
2. **스토리/가사 (20%)** — 보컬 구절엔 말하는/노래하는 샷, 간주엔 댄스·리액션
3. **리듬 (25%)** — 프리비트 정렬 + 가사 구절 호흡 유지
4. **Eye-Trace 시선 연속성 (10%)** — 연속 컷 간 피사체(얼굴/시선) 중심 좌표 거리 $\le 0.25$ 유지(빠른 컷에서도 어지럼증 방지)
5. **2D 평면 / 180° 방향성 (6%)** — 패닝/이동 방향 일관성
6. **3D 공간 / 샷 사이즈 대비 (4%)** — `Wide(0) ↔ Medium(1) ↔ Close-up(2)` 교차 (`|size_out - size_in| >= 1` 보너스, 동일 인물·동일 사이즈 연속 컷 페널티)

---

## 3. 분위기 · 색보정 페이싱 · 사운드 디자인

### 3.1 카메라 원칙: 기본 완전 고정 (`motion="none"`)
- 원본 영상이 스스로 움직이고 있는데 편집기가 억지로 줌/패닝을 걸면 싸구려 슬라이드쇼처럼 보인다.
- **기본값은 100% 카메라 고정.** 특정 인물을 의도적으로 강조할 때만 정적 스포트라이트 크롭(`1.08×`)을 드롭 첫 컷 등에 제한적으로 사용한다.

### 3.2 섹션별 색감·대비 페이싱 + 샷 매칭 (`renderer.py`)
- 아마추어/방송/폰 클립을 섞을 때는 **클립 간 노출(Luma) 편차를 중앙값 `0.48` 근처로 자동 보정(Shot Matching)**해 컷이 바뀔 때 화면이 번쩍거리지 않게 만든다.
- 그 위에 곡 구간별로 미세한 색감 페이싱을 얹어 코러스가 자연스럽게 살아나게 한다:
  - **Intro / Outro**: 부드러운 대비(`contrast=0.96`, `sat=0.90`)
  - **Verse**: 절제된 톤(`contrast=1.00`, `sat=0.95`)
  - **Build**: 미세 긴장 상승(`contrast=1.03`, `sat=1.00`)
  - **Chorus / Drop**: 펀치 있는 S-커브 대비 + 선명도(`contrast=1.09`, `sat=1.10`, `unsharp=5:5:0.30`)
  - **Bridge**: 분위기 전환(`contrast=0.96`, `sat=0.84`)
- **시네마 스타일 (`cut_02_cinema`, 16:9 전용)**: **2.39:1 아나모픽 시네마 레터박스** + 은은한 루마 가중 필름 그레인(9:16 세로에는 절대 적용 금지).
- **전환 절제 규칙**: 하드 컷 ≥85%, 플래시 프레임은 1\~3프레임(`<=0.10s`)으로 드롭 진입에만 최대 2\~4회(초당 3회 초과 금지 — WCAG 광과민 안전), 디졸브는 **절대 드롭/코러스에 쓰지 않고** 인트로·브릿지·아웃트로에만 사용.

---

## 출처
- ITU-R BT.1359 (Relative Timing of Sound and Vision for Broadcasting): https://www.itu.int/dms_pubrec/itu-r/rec/bt/R-REC-BT.1359-1-199811-I!!PDF-E.pdf
- Prétet, Richard & Peeters, *Cross-Modal Music-Video Recommendation / OMV Editing Analysis* (ISMIR 2021, 548 OMVs): https://arxiv.org/html/2108.00970v1
- Walter Murch, *In the Blink of an Eye* (Rule of Six): https://ccrma.stanford.edu/courses/155-winter-2012/resources/Walter%20Murch%20Blink.pdf
- Emrld Labs, *Why Beat-Synced Video Edits Feel Off*: https://emrldlabs.com/blog/why-beat-synced-video-edit-feels-off-downbeats
- SkyRoket Productions, *How to Cut a Music Video So Every Edit Lands on the Beat*: https://www.skyroketproductions.com/articles/cut-music-video-edit-lands-on-beat
- Refs.video, *15 Music Video Storyboard Analyses*: https://refs.video/blog/music-video-storyboard
- Muvora, *Music Video Transitions Timing Guide*: https://www.muvora.ai/guides/music-video-transitions
- Earshot Motion SFX Study: https://github.com/Leonxlnx/earshot/blob/main/docs/motion-sfx-study.md
- Viprasol-Tech FFmpeg Color/Halation/Grain Pipeline: https://github.com/Viprasol-Tech/claude-video-editing-skills/blob/main/plugins/video-studio/skills/video-studio-core/scripts/color.py
