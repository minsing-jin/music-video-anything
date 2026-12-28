# 100만~8,000만 뷰 리에딧 MV 딥리서치 & v4 아키텍처 (Viral MV Gap Analysis)

> 작성일: 2026-12-28 | 기반: 100만~8,020만 뷰 유튜브 리에딧 MV 12편 역설계

## 1. 왜 v3(98점)도 "느낌이 덜 살았는가" — 7대 지각적 격차

대표 벤치마크: *Old Movie Stars Dance to Uptown Funk* (8,020만 뷰), *Zero Two 2 Phut Hon* (3,100만 뷰), *Darth Bully Maguire* (2,190만 뷰), *JoJo MAD Medley* (2,140만 뷰), *100 Movies Dance Mashup* (2,000만 뷰), *Into The Labyrinth AMV* (1,100만 뷰), *Toca Toca Anime MV* (690만 뷰), *마이콜 - 힙합은 안 멋져*, *전설의 댄스 쇼츠*.

| # | 1,000만 뷰 히트작의 기교 | v3 한계 | **v4 구현 해법** |
|---|---|---|---|
| 1 | **컷 내부 위상 락 (Phase-Lock)** — 발 디딤·팔 뻗기·고개 꺾임 프레임을 드럼 비트에 1프레임 단위 정렬 | 4fps 샘플링, 컷 경계만 비트 정렬 | **15fps 모션-비트(속도 반전/가속 피크) 추출** → `motion_beats[0]`가 정확히 `target_beat - 33ms`에 꽂히도록 `src_in` 위상 정렬 |
| 2 | **가사-장면 쿨레쇼프 펀치라인** — 가사의 감정/단어에 직역 또는 아이러니(병맛) 대비 매칭 | 가사 텍스트를 자막으로만 사용 | **톤 모드(`cinematic` / `ironic_meme` / `dance_hype`)** + 가사 구절 에너지/감정/키워드 ↔ 클립 의미/감정/표정 매칭 (+ 선택적 VLM 컨택트 시트 JSON 연동) |
| 3 | **후렴 히어로 모티프 반복** — 후렴마다 시그니처 댄스/표정 컷으로 귀환 (*Toca Toca*, *마이콜*) | 재사용 시 `-2.6` 감점 | **Chorus Hero Motif Bank**: 사용자 지정(`--hero-clip`) 또는 최고 `dance_rhythm` 윈도우 2개를 예약해 후렴/드롭마다 의도적 귀환 보너스 |
| 4 | **2비트 핑퐁 / 마이크로 루프** — 짧은 찰떡 동작을 비트에 맞춰 왕복 바운스 (*Zero Two*, *Oto-MAD*) | 짧은 컷 감점, 루프 미지원 | `loop_mode` (`none` / `ping_pong` / `forward_loop`) + FFmpeg `split+reverse+concat` 2비트 바운스 합성 |
| 5 | **원음 펀치인 + 음악 자동 덕킹** — 드롭 직전 1초 원본 대사/웃음 살리고 `-12dB` 덕킹 후 폭발 (*Bully Maguire*) | 모든 클립 `-an` 전면 음소거 | 인덱서가 **원음 훅(말/웃음/함성 피크)** 자동 감지 → 드롭 직전/브릿지 1~2개 컷에 원음 펀치인 + 음악 자동 덕킹(`volume` + `amix`) |
| 6 | **모션 벡터 매치컷 + 예능 자막 클러터 감점** — 직전 컷 움직임 방향을 다음 컷이 이어받음 + 지저분한 방송 자막 컷 회피 | 독립 샷 채점, 사이드바만 크롭 | `entry_flow_xy` / `exit_flow_xy` 방향 내적 연속성 보너스 + **하단 예능 자막/고밀도 텍스트 클러터 점수(`clutter_score`)**로 깨끗한 컷 우선 선택 |
| 7 | **30초 디렉터 인터뷰 (암묵지 추출)** — 톤·후렴 대표 컷·원음 사용 의도를 짧게 끌어냄 | 사용자가 뭘 넣어야 할지 모름 | 스킬(`SKILL.md`) 4문항 디렉터 인터뷰 + 웹앱 3개 경량 칩(`톤` / `원음 살리기` / `후렴 고정 컷`) |

## 2. 구현 모듈 매핑
- `engine/src/mva/models.py`: `ToneMode`, `LoopMode`, `motion_beats`, `entry_flow_xy`, `exit_flow_xy`, `clutter_score`, `audio_hook_score`, `semantic_tags`, `punch_in_audio`, `hero_motif`
- `engine/src/mva/indexer.py`: 15fps 모션-비트 + 2D 광학흐름(상관 변위) + 하단 자막 클러터 감지기 + 원음 훅(음성/웃음 피크) 감지기 + 자동 의미 태그
- `engine/src/mva/director.py`: Phase-Lock 정렬, Chorus Hero Bank, 톤별 Kuleshov/아이러니 가사 매칭, 2비트 핑퐁 활성화, 원음 펀치인 선택, 플로우 매치컷 연속성
- `engine/src/mva/renderer.py`: `ping_pong` / `forward_loop` 필터 + 원음 펀치인 + 음악 `-12dB` 덕킹 오디오 믹서
- `engine/src/mva/critic.py`: v4 5축 검증(위상 락·클러터 회피·모티프·원음 펀치인·가사 싱크 반영)
- `web/server.ts` + `web/public/*`: 톤/원음/후렴모티프 경량 디렉터 UX (Claude Sonnet 5.5)
