# 글로벌 시장·오픈소스·실패 사례 리서치 (Market Research)

> 작성일: 2026-12-28 | 기반: 7개 권역 현지어 검색 + GitHub/GitLab/npm/PyPI + 실패 포스트모템 79+ 출처

## 1. 핵심 시장 발견 (Executive Summary)

1. **"AI 영상 생성" vs "기존 영상 편집"의 구조적 격차**
   - 생성형 AI MV 시장(Suno Visuals, Neural Frames, Kaiber, Tapemoon)은 3분 1편에 `$12.50~$60+`가 들고, 사용자 불만의 31.9%\~75%가 **실패 재시도 크레딧 소진**과 **구독 함정**에서 발생한다.
   - 반면 **기존 보유 영상 → 스토리형 MV 자동 편집**은 API 원가가 **\~$0.04\~$0.25(₩55\~₩350)**로 100\~400배 저렴하면서도, 실제 촬영본/폰 영상/매드무비 소스를 쓰므로 "AI 슬롭" 반발과 디퓨전 저작권 소송에서 자유롭다.
2. **전 세계 7개 권역에 상용 승자가 비어 있는 정확한 화이트스페이스**
   - 상용 시장은 **기계적 비트 스냅(CapCut AutoCut, Onset Engine, Rotor Videos)**과 **말편집 전용(Cutback, Descript, OpusClip, Eddie AI)**으로 양분돼 있다.
   - **"레퍼런스 영상의 편집 문법 추출 + 내 클립 의미 이해 + 기승전결 스토리 MV 자동 편집 + NLE 타임라인 내보내기"**를 끝까지 통합한 상용 제품은 북미·유럽·한국·일본·중국·인도/동남아·남미/중동/아프리카 어디에도 지배적 승자가 없다.
3. **오픈소스 생태계는 2026년 하반기 폭발 직전**
   - `eisencut`(0★, 63커밋), `editast`(19★), `EditDNA`, `vidx`(1★), `onbeat-skill`, `cut-by-example` 등 핵심 아이디어들이 개별 조각으로 검증되고 있으나, 이를 **스토리 디렉팅 + 결정론적 검증 + 크로스 에이전트 스킬 + 대중용 커피값 웹앱**으로 완성한 프로젝트는 아직 없다.

---

## 2. 지역별 경쟁 현황 요약

| 지역 | 대표 서비스/도구 | 강점 | 공백(우리의 기회) |
|---|---|---|---|
| **북미** | Onset Engine ($79), CapCut AutoCut, GoPro Quik, Filmora, Eddie AI, OpusClip ($50M+ ARR), Descript ($55M ARR), aimusicvideoeditor ($1.32\~$1.80) | 비트 컷(Onset)과 대사 러프컷(Eddie/OpusClip)이 성숙 | 두 진영이 분리됨; 레퍼런스 문법 기반 스토리 MV 편집기 부재 |
| **유럽** | Rotor Videos (영국, 100만+ 아티스트, $6.3M 투자 후 파산→LyricFind $1.64M 매각), VEED, Videobolt, Renderforest | 음악 전용 포지셔닝(Rotor) 및 템플릿 규모 | 고정 스타일·템플릿 의존, NLE 내보내기 부재, 월구독 이탈 문제 |
| **한국** | Cutback & Selects (Claude/Codex 공식 MCP 연동), Vrew, Shoplive Clip Maker | 한국어 말편집·MCP 에이전트 연동 선도 | **기존 클립→MV 전용 한국 자체 도구 부재** |
| **일본** | **Versegen** (무료 로컬 Apple Silicon Mac 앱), Claude Code + Suno MCP + HyperFrames 音ハメ 워크플로 | 로컬 보안(미발매 음원 보호), 립싱크 입모양 감지, FCPXML/EDL | Mac 전용, 레퍼런스 영상 문법 복제·스토리 아크·웹 경험 부재 |
| **중국** | 剪映(Jianying), 快影(Kuaiying), 必剪(Bcut — 양축 비트 정렬 `疯狂踩点`) | 압도적 모바일 비트 스냅·속도램프 생태계 | 현지 분석에서도 **L3 서사/감정 아크 편집과 불량 테이크 선별 한계** 지적 |
| **인도·동남아** | mAst Lite (인도 5천만+ DL), VibeCut (Rust+MCP) | 모바일 템플릿 대중성 | 고정 슬롯 템플릿 전용, 레퍼런스 역설계 없음 |
| **남미·중동·아프리카** | **TONTRIA Motion Studio** (우루과이 인디 레이블 출신, \~$23/MV, FCPXML/OTIO) | 실제 촬영본 기반 MV 편집 + 립싱크 + NLE 출력 최강 | 고정 4종 스타일(레퍼런스 복제 없음), 건당 \~$23로 진입장벽 높음; 중동/아프리카 자체 SaaS 부재 |

---

## 3. 벤치마킹 대상 최고 오픈소스 플레이어

| 프로젝트 | 스타 / 라이선스 | 차용할 핵심 설계 |
|---|---|---|
| [`Pranav-Conova/video-reverse-engineer` (`editast`)](https://github.com/Pranav-Conova/video-reverse-engineer) | 19★ / MIT | 레퍼런스 영상 → JSON Edit AST + 규칙 추론(`cut_every_n_beats`, `pacing_accelerates_at_drop`) + `--fit` 비트 맞춤 |
| [`renjithrrkj/vidx`](https://github.com/renjithrrkj/vidx) | 1★ / MIT | 로컬 1회 인덱싱 + 4×4 타임스탬프 컨택트 시트(`peek`)로 에이전트 토큰 **6\~18× 절감** + 샷 단위 캐싱 |
| [`dhia-eddine-mahdaoui/eisencut`](https://github.com/dhia-eddine-mahdaoui/eisencut) | 0★ (63커밋) / MIT | 음원(`song.py`) + 샷 품질(`study`) + 감독(`director.py`) + 보정(`polish.py`) + 자동 검수(`review.py`) 5단계 파이프라인 |
| [`aariz51/promo-video-skill`](https://github.com/aariz51/promo-video-skill) & [`VoMinhKhoii/motion-graphic-skill`](https://github.com/VoMinhKhoii/motion-graphic-skill) | MIT | `CREATIVE_DIRECTION.md`로 레퍼런스 추론을 문서화하고, 렌더 전 스토리보드 승인 게이트를 두는 Agent Skill UX |
| [`heygen-com/hyperframes`](https://github.com/heygen-com/hyperframes) | 115k★ / Apache-2.0 | 상업 라이선스 제약 없는 결정론적 HTML/CSS/FFmpeg 타이틀·가사 오버레이 전략 |
| [`kajisho5/ffmpeg-skill`](https://github.com/kajisho5/ffmpeg-skill) & [`WyattBlue/auto-editor`](https://github.com/WyattBlue/auto-editor) | 19k★ MIT / 6.6k★ Unlicense | 단일 패스 필터그래프, 브라우저 HTML 리뷰 리포트, 다중 NLE(FCPXML/EDL/Premiere/Resolve) 내보내기 |

---

## 4. 실패 사례에서 도출한 5대 설계 제약

1. **Magisto (Vimeo, 2024-12 연동 종료) & Vimeo 10-K**: 클라우드 원본 업로드·트랜스코딩·CDN이 최대 원가 → 로컬 실행 우선 + 웹은 720p 프록시 + Cloudflare R2(`$0` egress, 7일 TTL).
2. **Rotor Videos (파산 → $1.64M 매각)**: 간헐적 MV 제작 수요에 월구독은 맞지 않음 → 무구독 커피값 단건/팩 + 오픈 스킬 유입.
3. **GoPro Quik Desktop (출시 10개월 만에 종료)**: 네이티브 데스크톱 NLE 유지보수 비용 과다 → CLI/스킬 + 경량 웹 + FCPXML/EDL/OTIO 내보내기.
4. **Videoworks 6주 AI Rough Cut 보류 포스트모템**: 독립 샷 매칭은 서사 기억이 없고 같은 클립만 반복("Known Clip Trap") → 곡 전체 기승전결 계획 + 중복 사용 페널티 + 3종 디렉터 컷 변주.
5. **Cutback 벤치마크(Claude Opus 11/11 문장 절단·재생시간 2배 환각) & TimeBolt & `video-use`**: LLM의 직접 타임코드 생성 금지 → 결정론적 타임라인 IR(`.otio`) + 엄격한 사전 검증기(`validator.py`).
