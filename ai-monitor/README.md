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
  | `BackendServiceDown` · `BackendHigh5xx` · `ContainerOOMKilled` | 그 서비스 재시작 |
  | `BackendDegraded` · `BackendSlow` | 재시작 · 개수 +1 (swarm) |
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
