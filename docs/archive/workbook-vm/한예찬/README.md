# 한예찬 워크북: HAProxy · 수집 · Frontend · 로그인 · AI (12~17)

팀 구축 워크북(`docs/archive/workbook-vm/김준영/01~07`, 이고은 `docs/archive/workbook-vm/이고은/08~11`)에 **이어서 읽는** 문서입니다.
"이렇게 구상했고, 이 순서로 하면 그대로 만들 수 있다"를 목표로 했습니다.
레포의 코드·설정 파일과 기존 기록(`infra/collector/`, `infra/frontend/`, `collector/docs/`, `docs/network.md`)을 근거로 썼고,
화면 이름이나 패키지 버전은 시간이 지나면 달라질 수 있습니다. 비밀번호·키 값은 어디에도 적지 않습니다.

## 목차
| 순서 | 문서 | 서버 | 내용 |
|---|---|---|---|
| 12 | [12-haproxy-도메인-https.md](12-haproxy-도메인-https.md) | proxy | 도메인 연결, Let's Encrypt 인증서, HAProxy 로드밸런싱·HTTPS |
| 13 | [13-수집기-공통과-API.md](13-수집기-공통과-API.md) | proxy | 수집기 공통 구조, Kafka 전송, ITAD·IGDB·Steam 수집 |
| 14 | [14-다나와-크롤링과-스케줄.md](14-다나와-크롤링과-스케줄.md) | proxy | 다나와 크롤러, systemd 타이머로 주기 실행 |
| 15 | [15-프론트엔드.md](15-프론트엔드.md) | frontend1, frontend2 | React 화면, 빌드, nginx 배포 |
| 16 | [16-구글로그인.md](16-구글로그인.md) | backend1, backend2 (+ 구글 콘솔) | OAuth 설정, 세션, 두 서버 맞추기 |
| 17 | [17-AI기능.md](17-AI기능.md) | proxy(⑤), backend1·2(⑥) | ⑤ 리뷰 요약 배치, ⑥ PC 사양 판정 |

> <- 묶은 이유: 13·14는 같은 수집 서버·같은 코드(`collector/`)지만 API 수집과 크롤링은 지켜야 할 규칙이 달라 둘로 나눴습니다.
> 16(구글 로그인)과 17(AI)은 코드가 Backend 안에서 돌아서 서버 준비는 `docs/archive/workbook-vm/김준영/05-backend.md`가 먼저입니다.

## 읽는 순서와 의존
```
(팀 워크북 01 공통준비: 호스트 이름·네트워크)
  └─ 12 proxy: 도메인·HTTPS·HAProxy ──┐
  └─ (Kafka 토픽 raw.* 가 있어야 함: infra/kafka) ─ 13 → 14 수집기
  └─ (Backend 가 떠 있어야 함: 팀 워크북 05) ─ 15 프론트엔드 → 16 구글 로그인 → 17 AI
```
- 12는 16의 **선행 조건**입니다. 구글 OAuth는 IP·HTTP 주소를 받지 않아 도메인과 HTTPS가 먼저 필요합니다.
- 13·14의 수집기는 Kafka 토픽(`infra/kafka/create-topics.sh`)과 게임 목록 CSV(`analysis/game_list/games_1000.csv`)가 있어야 합니다.
- 17의 ⑤는 Elasticsearch `reviews` 인덱스(남현식 파트)에 리뷰가 들어 있어야 합니다.

## 표기 방법 (팀 워크북과 같음)
```
# 회색 줄 : 바로 아래 명령이 하는 일
[admind@서버이름 ~]$ 실제로 입력하는 명령
> 설정 내용, 명령 결과, 입력하지 않는 줄
```
> <- 인용 줄은 성공 기준, 이유, 주의할 점
- 명령 앞의 `[admind@서버이름 ~]$`에서 **서버 이름을 꼭 확인**합니다. 실행 전에 `hostname`을 먼저 입력합니다.
- `<꺾쇠>` 값은 환경에 맞게 바꿔 입력합니다. 비밀번호·키는 파일에 직접 쓰고 화면·채팅·커밋에 남기지 않습니다.
- 삭제·초기화 명령은 `⚠ 되돌릴 수 없음`으로 표시합니다. 실행 전에 팀장 확인을 받습니다.
- 서버를 건드리기 전에 VirtualBox 스냅샷을 찍습니다.

## 한눈에 보는 내 파트
```
외부 API (ITAD·IGDB·Steam) ─┐
다나와 (크롤링) ────────────┴─ 수집기(proxy) ──raw.*──▶ Kafka   ← 13·14
                                   ⑤ 리뷰 요약 배치(ES 키워드 → Gemini → refined.review_summary) ← 17

사용자 ─HTTPS─▶ HAProxy(proxy, gamenuri.store)                    ← 12
                  └─▶ frontend1·2 (nginx, React 빌드) ─/api─▶ backend1·2   ← 15
                                              └ 구글 로그인(세션은 Valkey)    ← 16
                                              └ ⑥ 사양 판정(Gemini, 결과는 Valkey에 저장)  ← 17
```

## 만들어진 결과물 (확인 기준)
| 항목 | 최종 상태 | 근거 |
|---|---|---|
| 접속 주소 | `https://gamenuri.store` (80은 443으로 301) | `docs/network.md`, `infra/haproxy/haproxy.cfg` |
| HAProxy | frontend1·2 라운드로빈, `/api/health`로 상태 확인 | 12장 |
| 수집 | 8종 타이머(ITAD 가격·이력, IGDB, Steam 4종, 다나와) | `infra/collector/` |
| 프론트엔드 | 메인·검색·상세·로그인·마이페이지 | `frontend/src/` |
| 로그인 | 구글 OAuth → Valkey 세션, 두 Backend가 같은 `SESSION_SECRET` | 16장 |
| AI | ⑤ 리뷰 요약(배치, 저장), ⑥ 사양 판정(처음 1번만 호출, 저장 재사용) | 17장 |
