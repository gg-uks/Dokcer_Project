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
