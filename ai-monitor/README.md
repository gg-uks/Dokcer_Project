# ai-monitor — AI 모니터링

경보가 울리면 **지표를 붙이고 AI 해석을 더해서** Slack 으로 보낸다. 하루 1번 운영 리포트도 보낸다.

```
Prometheus 경보 규칙 ──▶ Alertmanager ──webhook──▶ ai-monitor ──▶ Slack
                                                     │  ├─ Prometheus 에서 관련 지표 조회
                                                     │  └─ Gemini: 원인 · 영향 · 확인 명령 · 조치 (JSON)
                                                     └─ AI 실패 · 키 없음 → 지표만 붙여서 그대로 전송
```

- AI 에 보내는 것은 **경보 이름·라벨·숫자 지표뿐**이다. 로그 원문·사용자 데이터는 보내지 않는다 (CLAUDE.md AI 원칙).
- 같은 경보는 `AI_COOLDOWN_MIN`(30분) 안에 AI 를 다시 부르지 않는다. 해결(resolved) 알림은 AI 없이 보낸다.
- ai-monitor 가 죽으면 Alertmanager 가 `AiMonitorDown` 을 Slack 으로 **직접** 보낸다.

| 환경 변수 | 설명 |
|---|---|
| `PROMETHEUS_URL` | 기본 `http://prometheus:9090` |
| `SLACK_WEBHOOK_URL` | docker secret 으로 넣는다 |
| `GEMINI_API_KEY`, `AI_MODEL` | shared Settings 와 같은 이름 (backend 와 같은 키) |
| `AI_COOLDOWN_MIN` | 기본 30 |
| `DAILY_REPORT_HOUR_KST` | 기본 9, `-1` 이면 리포트 끔 |

로컬 실행: `pip install -e ../shared -r requirements.txt && uvicorn ai_monitor.main:app --port 8000`
시험 경보: `curl -XPOST localhost:8000/alerts -d @tests/sample-alert.json -H 'content-type: application/json'`

## Slack 체크박스로 조치하기 (Socket Mode)

경보 메시지에 **AI 가 추천한 조치를 체크박스로** 붙이고, 사람이 고른 뒤 **[선택한 조치 실행]** 을 누르면 실행한다.

```
경보 ─▶ ai-monitor ─ AI: 허용 목록 안에서 (조치, 대상) 추천 + 경보 라벨 기본 조치
                  └▶ Slack: 본문 + ☐ api 재시작  ☐ jdbc-sink-games 실패 작업 재시작 + [실행] [무시]
사람 체크 → [실행] → 확인 창 → ai-monitor 가 다시 검사 → 실행 → 스레드에 결과 · 버튼 사라짐
```

- **AI 가 만든 명령은 실행하지 않는다.** `actions.py` 의 조치(`restart` · `scale_up` · `connect_restart`)만,
  `ACTION_SERVICES` 에 있는 서비스에만 실행한다. DB · Kafka 브로커 · 삭제 · 초기화는 없다.
- [실행] 은 `SLACK_ACTION_USERS` 에 있는 사람만 누를 수 있다. 실행 기록은 로그 `[action] user=… → 결과` 로 남는다.
- 경보별 기본 버튼 (AI 가 없어도 뜬다, `actions.from_alert`):

  | 경보 | 버튼 |
  |---|---|
  | `BackendServiceDown` · `BackendDegraded` · `BackendSlow` · `BackendHigh5xx` · `ContainerOOMKilled` | 그 서비스 **재실행**(swarm: 0개면 마지막 정상 개수로 다시 켬, 떠 있으면 새로 교체) · **재시작**(Single) |
  | `KafkaConnectTaskFailed` | 그 커넥터 실패 작업 재시작 |
  | `KafkaConsumerLagHigh` | `refiner` → refiner 재시작 / `connect-<커넥터>` → 커넥터 · kafka-connect 재시작 |
  | `KafkaServiceNotActive` | kafka-connect 재시작 (브로커는 버튼 없음) |
- 같은 경보가 해결(resolved)되면 처음 경보 메시지의 **스레드에 ✅ 답글**을 단다 (채널에도 표시).
- 공인 주소가 필요 없다 (ai-monitor 가 Slack 으로 먼저 연결). 토큰이 없으면 예전처럼 웹훅으로만 보낸다.

| 환경 변수 | 설명 |
|---|---|
| `SLACK_BOT_TOKEN` | `xoxb-…` (OAuth & Permissions → Bot Token, 권한 `chat:write`) |
| `SLACK_APP_TOKEN` | `xapp-…` (Basic Information → App-Level Tokens, 권한 `connections:write`) |
| `SLACK_CHANNEL` | 경보 채널 ID `C0…` (채널 이름 클릭 → 맨 아래) |
| `SLACK_ACTION_USERS` | 실행 가능한 멤버 ID `U0…` 쉼표 구분 (프로필 → ⋮ → 멤버 ID 복사) |
| `ACTION_MODE` | `off`(기본) · `compose`(개발: 프로젝트 컨테이너 재시작) · `swarm`(운영: 강제 재배포 · +1) |
| `ACTION_SERVICES` | 조치 허용 서비스 목록 |
| `ACTION_SCALE_MAX` | `scale_up` 상한 (기본 4) |

Slack 앱(Gamenuri Alert) 설정 순서 — https://api.slack.com/apps
1. **Socket Mode** → Enable → 토큰 이름 입력 → `xapp-…` 복사 (`SLACK_APP_TOKEN`)
2. **Interactivity & Shortcuts** → On 인지 확인 (Socket Mode 면 Request URL 불필요)
3. **OAuth & Permissions** → Bot Token Scopes 에 `chat:write` → **Reinstall to Workspace** → `xoxb-…` 복사
4. Slack 경보 채널에서 `/invite @Gamenuri Alert`

`ACTION_MODE=swarm` 은 Docker 소켓이 필요해서 ai-monitor 를 **manager 노드**에 두고
`/var/run/docker.sock` 을 마운트해야 한다. 운영 stack(`deploy/docker-stack.yml`)은 아직 `off` 그대로다.

## 종합 점검 — "지금 괜찮은가"를 사람이 읽게 (`diagnose.py` · `report.py`)

경보가 오면, 그리고 [🔄 다시 점검] · `STATUS_REPORT_MIN` · `/status/report` 때마다 전체를 점검해서
**결론 → 판단 → 4대 리소스 → 경로 → 추천 조치** 순서로 Slack 에 보낸다.

```
🟢 겜누리 정상 작동 중                         🔴 경보 BackendSlow · 이상 감지 — 메모리, 디스크
판단: 모든 항목이 기준 안에 있습니다           판단: 1. 메모리 부족: 최대 93% (data2). 가장 많이 쓰는 컨테이너 elasticsearch 2.1GB
                                                     2. 디스크 부족: 최대 86% (data1) · 24시간 안에 가득 찰 추세
CPU 🟢 | 메모리 🟢 | 디스크 🟢 | 네트워크 🟢  AI 해석 · 영향 · 권장 조치
요청 경로 🟢 프론트 → 🟢 백엔드 → 🟢 MariaDB…  ☐ elasticsearch 재시작  ☐ dev-vm 디스크 정리  [실행] [무시] [🔄 다시 점검]
```

| 항목 | 보는 것 | 출처 | 기준 (🟡 / 🔴) |
|---|---|---|---|
| CPU | 노드별 사용률 (5분) | node_exporter | 75% / 90% |
| 메모리 | 노드별 사용률 (MemAvailable 기준) | node_exporter | 80% / 90% |
| 디스크 | `/` · `/var/lib/docker` · `/BACKUP*` 사용률 + 24시간 뒤 가득 찰 추세 | node_exporter | 80% / 90% |
| 네트워크 | NIC 오류 · 드롭(초당), 처리량 | node_exporter | 오류 > 0.1/초 / > 10/초 |
| 컨테이너 | 메모리 · CPU 상위 3개, 30분 안 OOM | cadvisor | OOM 있으면 🟡 |
| 요청 경로 | 프론트 nginx → 백엔드 `/api/health` → MariaDB 쓰기·읽기 · Valkey · ES | HTTP 직접 | 응답 없음 🔴 |
| 데이터 경로 | Kafka 브로커 수 → consumer 밀림 → Connect 실패 작업 | kafka · connect exporter | 1만 건 / 10만 건 |

문제별 추천 조치 (모두 사람이 체크해야 실행):
- 메모리 → 가장 많이 쓰는 서비스 재시작 · CPU → 개수 +1(swarm) 또는 재시작
- 디스크 → **디스크 정리** (dangling 이미지 · 빌드 캐시만. ai-monitor 가 도는 노드 `ACTION_LOCAL_NODE` 만)
- 프론트 · 백엔드 무응답 → 그 서비스 재시작 · Consumer 밀림 / Connect 실패 → refiner · 커넥터 재시작
- DB · Valkey · ES 연결 실패 · 네트워크 오류 → 버튼 없음, 먼저 확인할 명령만 보여 준다

| 환경 변수 | 설명 |
|---|---|
| `STATUS_REPORT_MIN` | 이 간격(분)마다 상태 보고. 0 = 끔 |
| `PATH_FRONT_URL` | 프론트 확인 주소. 운영은 ai-monitor 가 front-net 에 없어서 비워 둔다 |
| `PATH_BACKENDS` · `PATH_BACKEND_PORT` | `/api/health` 를 부를 백엔드 (mon-net 으로 닿는다) |
| `PATH_KAFKA_BROKERS` | 정상 브로커 수 (운영 3) |
| `ACTION_LOCAL_NODE` | ai-monitor 가 도는 노드의 node_exporter instance 이름 |

Slack 에서 바로 부르기: 앱 설정 **Slash Commands** 에 `/gamenuri-status` 를 만들면 (Socket Mode 라 URL 불필요)
채널에서 `/gamenuri-status` 로 종합 점검을 받는다. AI 는 이상이 있을 때만 부른다 (정상이면 숫자만).

## 자동 감시 (`watch.py`) — 사람이 안 눌러도 이상이 생기면 바로 알림

```
매 WATCH_INTERVAL_SEC(15초) 종합 점검
  정상 ─────────────────────────────────── (조용히)
  이상이 WATCH_CONFIRM(2)번 연속 ─────────▶ 🔴/🟡 알림 + 조치 체크박스      (약 1~2분 안)
  새 항목 추가 · 🟡→🔴 악화 ──────────────▶ 다시 알림
  같은 이상 계속 ────── WATCH_REMIND_MIN(30분)마다 '아직 이상' 알림
  정상으로 돌아옴 ─────────────────────────▶ 처음 알림 스레드에 ✅ 정상 복구
```
- Prometheus 경보 규칙(Alertmanager)은 그대로 따로 돈다. 규칙이 없는 항목(디스크 24시간 예측 · 요청 경로 등)도 감시가 잡는다.
- AI 는 알림을 보낼 때만, 같은 이상 조합은 `AI_COOLDOWN_MIN` 안에 한 번만 부른다.
- 정상일 때 주기 보고도 받고 싶으면 `STATUS_REPORT_MIN` (예: 60 → 1시간마다 🟢 정상 작동 중).

## AI 추가 기능 ①~⑥

모두 **숫자 지표 · 가린 오류 줄만** AI 에 보내고, 응답은 JSON, AI 가 없거나 실패해도 규칙만으로 동작한다.
하루 AI 호출은 `AI_DAILY_LIMIT`(200)까지.

| # | 기능 | 언제 | 결과 | 끄기 |
|---|---|---|---|---|
| ① | **장애 보고서** | 감지(경보 · 자동 감시) → 조치 → 복구까지 타임라인을 모으고, 복구되면 | 처음 경보 스레드에 📝 보고서 (요약 · 원인 · 영향 · 타임라인 · 재발 방지 · 후속 확인) + `/state/incidents/<id>.md`, `GET /incidents` | `INCIDENT_REPORT=false` |
| ② | **로그 원인 분석** | 경보 · 자동 감시 알림 때 | 문제 서비스의 최근 15분 **오류 줄 30줄**(이메일 · IP · 토큰 · 비밀번호 · 긴 숫자 가림, 같은 줄 ×N)을 AI 에 함께 → 원인 정확도 ↑ | `AI_LOGS=false` |
| ③ | **데이터 파이프라인 이상** | 30분마다 | 수집(raw.* 어제 같은 시간 대비 급감 · 멈춤) → 정제(refined 0 · 매칭 실패 급증) → 저장(가격이 직전의 10% 미만 · 3배 초과 · 0원)을 찾고, AI 가 "수집기 문제 / 정제 문제 / 실제 세일" 판단. 수집기 · refiner 재시작 버튼 | `PIPELINE_CHECK_MIN=0` |
| ④ | **Slack 질문** | `@Gamenuri Alert 어제 밤에 왜 느렸어?` | AI 가 정해진 질의 목록에서 고름 → ai-monitor 가 실행 → 조회 값만 근거로 답 (스레드) | `QA_DAILY_LIMIT=0` |
| ⑤ | **배포 전후 비교** | CI 가 `POST /deploys` 를 보내면 10분 뒤 | p95 · 5xx · 요청 · 메모리 · CPU · OOM 전→후 표 + AI "괜찮음 / 지켜보기 / 롤백 검토" | 호출 안 하면 없음 |
| ⑥ | **주간 용량 보고** | 매주 월 09:05 KST | 디스크 가득까지 남은 일수 · 메모리/CPU 7일 최대 · 메모리 많이 는 컨테이너 + AI 증설 · 정리 계획 | `CAPACITY_REPORT_WEEKDAY=-1` |

바로 시험 (VM, `dev/scripts/ai.sh`):
```bash
./dev/scripts/ai.sh incidents                      # ① 장애 기록 목록 (incident <id> 로 보고서)
./dev/scripts/ai.sh pipeline                       # ③ 파이프라인 점검 (화면) · pipeline-report 는 Slack
./dev/scripts/ai.sh ask "지금 메모리 제일 많이 쓰는 게 뭐야?"   # ④
./dev/scripts/ai.sh deploy api test                # ⑤ 10분 뒤 Slack 에 전후 비교
./dev/scripts/ai.sh capacity                       # ⑥ 주간 용량 보고 → Slack
```

Slack 앱(Gamenuri Alert) 추가 설정 — ④ 질문 응답:
1. **OAuth & Permissions** → Bot Token Scopes 에 `app_mentions:read` 추가 → **Reinstall to Workspace**
2. **Event Subscriptions** → On → *Subscribe to bot events* 에 `app_mention` 추가 → Save (Socket Mode 라 URL 없음)

CI 에서 ⑤ 쓰기 (배포 job 끝에): `curl -fsS -X POST http://ai-monitor:8000/deploys -H 'Content-Type: application/json' -d '{"service":"price-svc","version":"'$CI_COMMIT_SHA'"}' || true`
(CI 설정은 devops 담당 파일이라 ai-monitor 쪽에서는 고치지 않는다.)
