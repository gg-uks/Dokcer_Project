# 겜누리 경보 대응 절차 (런북)

> Slack 경보의 **📖 대응 절차** 링크가 이 문서의 해당 절로 온다 (`RUNBOOK_BASE_URL#경보이름`).
> 담당: 김남국 (인프라 · 모니터링). 경보 규칙: `deploy/config/prometheus/rules/*.yml`, `deploy/config/loki/logs.rules.yml`.

## 공통 순서

1. **영향부터** — 사용자가 지금 못 쓰나? `08 서비스 수준` 의 가용성 · `00 관제 현황판` 배너
2. **최근 변경** — 그래프의 세로선(배포 · 재시작) 직후에 시작했으면 그 배포부터 의심 → 되돌리기 검토
3. **Slack 메시지** — AI 해석 · 점검 결과(요청 경로 ① ② ③ / 데이터 경로 / 자원 4가지) · 조치 체크박스
4. **조치** — 체크박스(재시작 · 디스크 정리 · Connect 재시작)로 되는 것은 거기서, 아니면 아래 절차
5. **작업 중 경보가 쏟아지면** — Slack **[🔕 60분 조용히]** (끝나면 저절로 다시 울림)
6. **끝나면** — 복구 알림 스레드의 **장애 보고서**에 원인 · 재발 방지를 덧붙인다

| 표시 | 뜻 | 대응 |
|---|---|---|
| 🚨 critical | 사용자 영향 있거나 곧 생김 | 바로 |
| ⚠️ warning | 아직 영향 없음, 방치하면 생김 | 근무 시간 안에 |

공통 명령 (manager 노드):

```bash
docker service ls | grep gamenuri                    # 원하는 수 / 실행 중
docker service ps gamenuri_<서비스> --no-trunc       # 실패 이유 (placement · 이미지 · OOM)
docker service logs --tail 100 gamenuri_<서비스>
```

---

## 감시 시스템

### Watchdog
- **뜻**: 늘 울리는 경보(심장 박동). Alertmanager 가 1~2분마다 ai-monitor `/heartbeat` 로 보낸다 (5분 끊기면 알림). **정상이면 아무 일도 없다.**
- **이 링크로 왔다면**: ai-monitor 가 "🚨 감시 시스템 응답 없음" 을 보낸 것 → **Prometheus 나 Alertmanager 가 멈춰서 다른 경보도 오지 않는 상태**
- **확인**: `docker service ps gamenuri_prometheus gamenuri_alertmanager` · Prometheus `/-/ready` · Alertmanager 설정의 `alertname="Watchdog"` 경로
- **조치**: 멈춘 쪽 `docker service update --force gamenuri_<그것>`. 설정 오류면 직전 config 로 되돌림
- **넘길 곳**: 김남국

### WatchAutoCheck
- **뜻**: ai-monitor 자동 점검(5~15초 + 1초 빠른 확인)이 본 이상. 경보 규칙이 아니라 점검 결과라 **원인 쪽(요청 경로 · 자원)** 이 메시지에 적혀 있다
- **확인**: 메시지의 🔴/🟡 줄 — 요청 경로 ① 프론트 ② 백엔드 ③ DB / 데이터 경로 / CPU · 메모리 · 디스크 · 네트워크
- **조치**: 체크박스(재시작 등). 프론트 · 백엔드가 응답 없으면 재시작 → 그래도 안 되면 `docker service ps` 로 실패 이유
- **넘길 곳**: 요청 경로 = 김준영(백엔드) · 한예찬(프론트), 데이터 경로 = 이고은 · 김남국

### AiMonitorDown
- **뜻**: ai-monitor 가 응답 없음. 경보는 **AI 해석 없이 Slack 으로 직접** 간다 (Alertmanager `route=direct`)
- **확인**: `docker service logs --tail 50 gamenuri_ai-monitor` (Gemini 키 · Slack 토큰 · 메모리)
- **조치**: `docker service update --force gamenuri_ai-monitor`
- **넘길 곳**: 김남국

### AiMonitorAiFailing
- **뜻**: AI(Gemini) 해석 실패가 잦다 — 경보는 규칙 판단만으로 계속 간다
- **확인**: ai-monitor 로그의 `[llm]` 줄 (429 한도 · 503 · 키 만료) · `AI_DAILY_LIMIT`
- **조치**: 키 확인 · 한도면 내일 자동 회복. 급하면 `AI_MODEL` 을 가벼운 모델로
- **넘길 곳**: 김남국

### AlertmanagerToAiMonitorFailing
- **뜻**: Alertmanager 가 ai-monitor 로 경보를 못 보냄
- **확인**: ai-monitor 생존 · mon-net 망 · `curl http://ai-monitor:8000/health` (Alertmanager 컨테이너 안에서)
- **조치**: ai-monitor 재시작. 그동안 경보는 Alertmanager UI(`:9093`)에서 본다
- **넘길 곳**: 김남국

---

## 서비스 수준 (SLO)

### SLOAvailabilityBurnFast
- **뜻**: 사용자 요청 오류율이 이 속도면 **오류 예산(0.5%)을 이틀 만에** 다 쓴다. 지금 사용자가 실패를 겪는 중
- **확인**: `08 서비스 수준` → 서비스별 가용성 → 어느 서비스 / `05 로그 · 에러` → 그 서비스 에러 / 세로선(배포)
- **조치**: 배포 직후면 **되돌리기**가 1순위. 아니면 그 서비스 재시작 · DB · 캐시 확인
- **넘길 곳**: 김준영 (백엔드)

### SLOAvailabilityBurnSlow
- **뜻**: 6시간 기준 오류율이 예산의 6배 속도 — 당장 급하진 않지만 5일이면 목표를 못 지킨다
- **조치**: 근무 시간에 원인 찾기. 남은 오류 예산이 25% 밑이면 새 기능 배포를 멈추고 안정화

### SLOLatencyBurnFast
- **뜻**: 1초 넘게 걸리는 요청이 많다 (목표: 95% 가 1초 안)
- **확인**: `07 데이터베이스`(연결 수 · 느린 쿼리 · Valkey 적중률) · `03 노드`(CPU) · 서비스별 p95(`01`)
- **조치**: 캐시 장애면 Valkey 복구, DB 면 느린 쿼리 확인, CPU 면 서비스 늘리기(scale)
- **넘길 곳**: 김준영 · 이고은(쿼리)

### SLOLatencyBurnSlow
- **뜻**: 6시간 기준으로 느린 요청이 예산의 6배 속도
- **조치**: 근무 시간에 느린 API · 쿼리 찾기 (`06 웹 접속 로그` 의 느린 요청)

---

## 백엔드 · 웹

### BackendServiceDown
- **뜻**: `<service>-svc` 의 정상 task 가 0개 — **그 기능(사용자 · 게임 · 가격 · 리뷰 · 이벤트)이 안 된다**
- **확인**: `docker service ps gamenuri_<service>-svc --no-trunc` (OOM · 이미지 pull 실패 · DB 연결)
- **조치**: Slack 체크박스 **재시작**. 계속 죽으면 `docker service logs` 의 마지막 오류 → 배포 되돌리기
- **넘길 곳**: 김준영

### BackendDegraded
- **뜻**: 정상 task 가 2개보다 적다 (1개로 버티는 중). 하나 더 죽으면 서비스 다운
- **조치**: 재시작 또는 **개수 +1**(scale_up). 노드 자원 부족이면 `03 노드`

### BackendHigh5xx
- **뜻**: 5xx 비율 5% 초과
- **확인**: `05 로그 · 에러` 그 서비스 · DB/캐시 경보가 같이 떴는지
- **조치**: 의존(DB · Valkey · ES)이 원인이면 그쪽부터. 배포 직후면 되돌리기

### BackendSlow
- **뜻**: p95 응답 1.5초 초과 10분
- **조치**: SLOLatencyBurn* 과 같은 순서

### WebHigh5xx
- **뜻**: nginx(frontend) 접속 로그에 5xx 급증 — 사용자에게 오류 화면
- **확인**: `06 웹 접속 로그` 에서 어떤 경로 · 502(백엔드 죽음)/504(느림)
- **넘길 곳**: 한예찬 (frontend) · 김준영 (백엔드)

### EntryDown
- **뜻**: 게이트웨이(HAProxy)에 도메인으로 HTTPS 접속이 실패 — **안은 멀쩡해도 사용자는 못 들어온다**
- **확인**: 게이트웨이 VM `systemctl status haproxy` · keepalived VIP · 인증서 · `curl -vk https://<게이트웨이 IP> -H 'Host: gamenuri.store'`
- **조치**: HAProxy 재시작 · VIP 넘기기. 인증서 문제면 CertExpiring* 절차
- **넘길 곳**: 한예찬 (HAProxy · 도메인)

### FrontDown
- **뜻**: 프론트 nginx(frontend 컨테이너)가 `/nginx-health` 에 응답 없음. 2대 중 1대면 HAProxy 가 다른 쪽으로 보내 사용자는 계속 들어오지만 여유가 없다. 2대 다면 EntryDown 도 같이 울린다
- **확인**: Single: node0 `docker ps --filter name=frontend` · `curl -s http://192.168.0.244:8081/nginx-health` (8082 도) / Swarm: `docker service ps gamenuri_frontend` · 컨테이너 로그
- **조치**: frontend 재시작 · 최근 배포 뒤라면 이전 버전으로 (`sudo gamenuri-auto-deploy frontend <이전 버전>`) · 8081/8082 를 막는 방화벽이 blackbox 대역(egress-net)까지 막지 않았는지
- **넘길 곳**: 한예찬 (Frontend · HAProxy)

### ApiRouteDown
- **뜻**: 프론트 nginx 는 살아 있는데 `/api/health` 가 실패 — nginx 가 `/api` 요청을 백엔드로 못 넘긴다. 화면은 뜨지만 데이터가 안 나온다
- **확인**: 같이 울린 경보부터 (BackendServiceDown 이면 백엔드 문제) · `curl -s http://192.168.0.244:8081/api/health` · frontend 로그의 `upstream` 오류 · nginx `/api/` 설정 (`deploy/config/nginx/default.conf`)
- **조치**: 백엔드가 정상이면 frontend 재시작 (백엔드 주소를 다시 찾음) · nginx 설정을 최근에 바꿨으면 되돌림
- **넘길 곳**: 한예찬 (nginx) · 김준영 (Backend)

### EntryVipDown
- **뜻**: 사용자가 실제로 들어오는 **VIP**(Swarm `.243` · Single `.244`, keepalived)로 HTTPS 접속이 실패. gw 두 대 각각은 살아 있어도(EntryDown 없음) VIP 가 어느 쪽에도 안 붙었을 수 있다
- **확인**: gw-a · gw-b 에서 `ip -br a | grep 192.168.0.24` (VIP 가 어디 있나) · keepalived 컨테이너 로그 · `curl -vk https://192.168.0.243 -H 'Host: gamenuri.store'`
- **조치**: keepalived 재시작 (MASTER 쪽) · VRRP 가 방화벽에 막혔는지
- **넘길 곳**: 한예찬 (HAProxy · keepalived)

### DevopsServiceDown
- **뜻**: devops VM 의 Gitea 또는 Harbor 가 응답 없음 — 서비스는 계속 돌지만 **배포 · 이미지 pull · 새 노드 시작**이 안 된다
- **확인**: devops VM `docker compose ps` (Gitea) · Harbor `docker compose ps` · 디스크 `df -h`
- **조치**: 해당 compose 재시작. 확인 주소가 틀렸으면 `deploy/targets/render.py` 의 `DEVOPS_PROBES`
- **넘길 곳**: 김준영 (인프라 · CI/CD)

### ServiceDownSingle
- **뜻**: Single(node0)에서 그 서비스 컨테이너가 하나도 안 떠 있다 (멈춤 · 재시작 반복 · 지워짐)
- **확인**: node0 `docker ps -a --filter name=gamenuri-compose-<서비스>` · `docker logs --tail 50 <컨테이너>` (종료 이유)
- **조치**: 원인을 본 뒤 `docker compose ... up -d --no-deps <서비스>` · 반복해서 죽으면 최근 배포 버전을 되돌림
- **넘길 곳**: 그 서비스 담당 (CLAUDE.md 담당표)

### TargetDown
- **뜻**: Prometheus 가 지표를 가져오는 대상(exporter · 탐침 · cAdvisor)이 응답 없음 — 그 대상이 주던 지표와 경보가 멈춘다
- **확인**: 경보의 job · instance → 해당 exporter 컨테이너 상태 · 로그 · 대상 DB 비밀번호가 바뀌지 않았는지
- **조치**: exporter 재시작 · 연결 설정 확인
- **넘길 곳**: 남현식 (모니터링)

### JobMissed
- **뜻**: 정해진 때만 도는 작업(수집기 8 · backup · backend-alerts)이 예정 간격의 1.5배 + 15분이 지나도 안 돌았다. 간격은 `docker-stack.yml` 의 cron 에서 `gen_replicas.py` 가 계산
- **확인**: 실행 담당 호스트(mgr1) `crontab -l` · `/opt/game-nuri/repo/deploy/targets/run-job.sh swarm <작업>` 을 손으로 한 번 · `docker service ps gamenuri_<작업>`
- **조치**: cron 다시 설치 · 작업 이미지 · 비밀값 확인. 수집기면 RawTopicNoData 도 같이 볼 것
- **mgr1 이 죽었을 때**: 일정은 자동으로 옮겨 가지 않는다(`swarm-cronjob` 은 배포에서 뺐고 mgr2 · mgr3 는 drain). `docker node ls` 로 mgr1 이 정말 `Down` 인지 본 뒤 mgr2 로 손으로 옮긴다 → `deploy/README.md` "mgr1 장애 시 일정 옮기기". 실행 기록은 `/var/log/gamenuri-swarm.log`
- **넘길 곳**: 수집기 → 한예찬 · backup → 김준영 · backend-alerts → 김준영

### CertExpiringSoon
- **뜻**: HTTPS 인증서가 14일 안에 끝남
- **조치**: certbot 갱신 → `fullchain + privkey` 를 `/etc/haproxy/certs/gamenuri.store.pem` 으로 합침 → `systemctl reload haproxy` (게이트웨이 2대 모두)
- **넘길 곳**: 한예찬

### CertExpiringCritical
- **뜻**: 3일 안에 끝남 — 지금 갱신. 끝나면 브라우저가 접속을 막는다

---

## 데이터베이스 · 백업

### MariaDBDown
- **뜻**: MariaDB 응답 없음. Primary 면 **가격 · 게임 · 사용자 저장/조회가 안 된다**, Replica 면 백업 · 읽기 분산만 영향
- **확인**: `07 데이터베이스` 의 역할 표 — 어느 쪽인지 / `docker service logs gamenuri_mariadb-pr`
- **조치**: 데이터 디스크 · 메모리 확인 후 재시작. **Primary 를 함부로 지우거나 초기화하지 않는다**
- **넘길 곳**: 이고은 (MariaDB) · 김준영

### MariaDBReplicationBroken
- **뜻**: Replica 가 Primary 를 따라가지 못함 (IO 또는 SQL 멈춤) — 백업이 낡은 데이터가 된다
- **확인**: Replica 에서 `SHOW SLAVE STATUS\G` 의 `Last_IO_Error` · `Last_SQL_Error`
- **조치**: 원인에 따라 `START SLAVE`. 데이터 불일치면 Replica 재구성 (`infra/mariadb/README.md`)
- **넘길 곳**: 이고은

### MariaDBReplicationLag
- **뜻**: Replica 가 60초 넘게 늦음
- **조치**: Primary 의 대량 쓰기(정제 배치 등)면 기다림. 계속 늘면 Replica 자원 확인

### MariaDBConnectionsHigh
- **뜻**: 연결 수가 최대의 80% 초과 — 곧 새 연결이 거절된다
- **확인**: `SHOW PROCESSLIST` 의 오래 걸린 연결 · 서비스별 연결 풀 × task 수
- **조치**: 막힌 쿼리 종료 · 풀 크기 조정

### MongoDBDown
- **뜻**: MongoDB 응답 없음 — 원본 JSON · 리뷰 저장이 멈춤 (Kafka Connect 가 다시 시도하며 쌓아 둠)
- **확인**: `mongosh` 로 `rs.status()` · 디스크
- **넘길 곳**: 김준영 (MongoDB)

### MongoReplicaSetUnhealthy
- **뜻**: rs0 정상 멤버가 3대보다 적음. 2대면 쓰기는 계속, 1대면 쓰기 멈춤
- **조치**: 멈춘 멤버 재시작. PRIMARY 가 바뀌었으면 `07` 역할 표로 확인

### ElasticsearchDown
- **뜻**: ES 응답 없음 — **게임 검색 · 리뷰 키워드가 안 된다**
- **확인**: `docker service logs gamenuri_elasticsearch` (힙 OOM · 디스크 95% 읽기 전용)
- **조치**: 재시작. 디스크면 ElasticsearchDiskHigh 절차
- **넘길 곳**: 김남국 (ES)

### ElasticsearchClusterRed
- **뜻**: 일부 샤드를 읽을 수 없음
- **확인**: `GET _cluster/allocation/explain`
- **조치**: 디스크 · 노드 복구 후 `POST _cluster/reroute?retry_failed=true`. 인덱스는 Monstache 가 MongoDB 에서 다시 채울 수 있다

### ElasticsearchHeapHigh
- **뜻**: JVM 힙 90% 초과 5분 — GC 로 검색이 느려짐
- **조치**: 무거운 집계 쿼리 확인 · `ES_JAVA_OPTS` 힙 · 노드 메모리

### ElasticsearchDiskHigh
- **뜻**: 85% 에서 새 샤드 거부, 95% 에서 **색인이 막혀 읽기 전용**
- **조치**: 오래된 인덱스 삭제(확인 후) · 디스크 확장. 막힌 뒤엔 `index.blocks.read_only_allow_delete: null`

### MonstacheSyncGap
- **뜻**: MongoDB 게임 수보다 ES 검색 문서가 100개 넘게 적음 — 새 게임이 검색에 안 나온다
- **확인**: `docker service logs gamenuri_monstache` (ES 연결 · 권한)
- **조치**: `docker service update --force gamenuri_monstache` (direct-read 로 전체를 다시 맞춘다)
- **넘길 곳**: 김남국

### ValkeyDown
- **뜻**: 캐시 · 세션 응답 없음 — 로그인 유지가 안 되고 백엔드가 DB 로 바로 가서 느려진다
- **확인**: `docker service logs gamenuri_valkey`
- **조치**: 재시작 (캐시라 데이터 손실 영향 작음 — 사용자는 다시 로그인)
- **넘길 곳**: 김준영 (Valkey)

### ValkeyMemoryHigh
- **뜻**: 한도의 90% — 오래된 키부터 지워져 적중률이 떨어짐 (멈추진 않음)
- **조치**: 큰 키 확인(`--bigkeys`) · `--maxmemory` 검토

### BackupFailed
- **뜻**: 마지막 백업이 실패. **복구할 수 있는 최신 시점이 오래돼 간다**
- **확인**: `docker service logs gamenuri_backup` — NFS 표식(`.backup-store`) · DB 계정 · SSL(`ERROR 2026`)
- **조치**: 원인 고친 뒤 `docker service update --force gamenuri_backup` 로 한 번 실행 → 07 의 백업 칸이 성공으로
- **넘길 곳**: 김준영 (백업)

### BackupStale
- **뜻**: 26시간 넘게 백업 성공이 없음 (매일 01:30 KST)
- **확인**: mgr1 의 root crontab 이 실행했는지 `sudo crontab -l` · `/var/log/gamenuri-swarm.log` · `docker service ps gamenuri_backup`
- **조치**: mgr1 이 죽었으면 일정을 mgr2 로 손으로 옮긴다 → `deploy/README.md` "mgr1 장애 시 일정 옮기기"

### BackupNeverReported
- **뜻**: 운영에서 백업 결과가 한 번도 들어오지 않음 — cron 이 아예 안 돌거나 Pushgateway 로 못 보냄
- **확인**: mgr1 의 root crontab(`sudo crontab -l`) · `PUSHGATEWAY_URL` · backup 이 mon-net 에 있는지

---

## 노드 · 컨테이너

### NodeDown
- **뜻**: 노드 응답 없음 — 그 위 서비스는 Swarm 이 다른 노드로 옮긴다 (자리가 있으면)
- **확인**: VM 콘솔 · `docker node ls`
- **넘길 곳**: 김준영 (인프라)

### NodeMemoryLow
- **뜻**: 남은 메모리 10% 미만 — 곧 OOM
- **확인**: `03 노드 · 컨테이너` 의 메모리 많이 쓰는 컨테이너

### NodeCpuHigh
- **뜻**: CPU 90% 초과 10분
- **확인**: `03` CPU 많이 쓰는 컨테이너 · 방금 시작한 배치(수집 · 정제)

### NodeDiskLow
- **뜻**: 디스크 85% 초과
- **조치**: Slack **디스크 정리**(안 쓰는 이미지 · 빌드 캐시) · `docker system df` · 로그 · 백업 보관 기간

### NodeDiskCritical
- **뜻**: 95% 초과 — DB · Kafka 가 쓰기를 멈출 수 있다. **지금** 정리

### ContainerOOMKilled
- **뜻**: 메모리 한도를 넘어 재시작됨
- **조치**: 반복되면 `deploy.resources.limits.memory` 를 올리거나 메모리 누수 확인

### ContainerCrashLog
- **뜻**: Traceback · panic · OOM 로그 — 프로그램이 비정상 종료
- **확인**: `05 로그 · 에러` 에서 그 서비스의 Traceback 전체 (ai-monitor 가 Slack 에 요약)
- **조치**: 재시작 체크박스 → 원인 코드는 담당 파트로

### ErrorLogSpike
- **뜻**: 1분에 에러 로그 10줄 초과 30초
- **확인**: `05 로그 · 에러` — 같은 줄이 반복이면 한 원인. 다른 경보(DB · Kafka)와 같이 떴는지
- **참고**: 정보 로그가 에러로 잘못 분류되면 `deploy/config/alloy/config.alloy` 의 레벨 규칙 확인

### ServiceReplicasMissing
- **뜻**: `docker-stack.yml` 의 replicas 보다 적게 떠 있다
- **확인**: `docker service ps gamenuri_<service> --no-trunc` — no suitable node(자원 · placement) · 이미지 pull
- **참고**: replicas 를 바꾸면 `python3 deploy/config/prometheus/gen_replicas.py` 를 다시 실행

---

## Kafka · 수집 · 정제

### KafkaBrokerDown
- **뜻**: 3대 중 일부만 살아 있음. 2대면 계속 동작, 1대면 쓰기 막힘(min.insync=2)
- **확인**: `docker service ps gamenuri_kafka1 gamenuri_kafka2 gamenuri_kafka3`
- **넘길 곳**: 김남국

### KafkaUnderReplicatedPartitions
- **뜻**: 복사본이 부족한 파티션 — 브로커 하나가 늦거나 죽음
- **조치**: KafkaBrokerDown 확인. 브로커가 돌아오면 저절로 따라잡는다

### KafkaWritesBlocked
- **뜻**: 동기화 복사본이 2개 미만이라 그 파티션에 **쓰기가 막힘** — 수집 · 정제가 멈춘다
- **조치**: 죽은 브로커 복구가 유일한 해결

### KafkaExporterDown
- **뜻**: Kafka 지표를 못 모음 (Kafka 자체는 멀쩡할 수 있다)
- **조치**: `docker service update --force gamenuri_kafka-exporter`

### KafkaServiceNotActive
- **뜻**: Kafka 관련 컨테이너(브로커 · Connect)가 1분 넘게 안 보임
- **조치**: `docker service ps` 로 실패 이유 → 재시작 체크박스

### KafkaHostDiskLow
- **뜻**: Kafka 노드 디스크 15% 미만 — 꽉 차면 브로커가 멈춘다
- **조치**: 보관 기간(`retention.ms`) 확인 · 디스크 정리

### KafkaConsumerLagHigh
- **뜻**: 정제(refiner) 또는 Connect 가 메시지를 못 따라잡음 — 화면 데이터가 늦어진다
- **조치**: Slack 체크박스(refiner 재시작 · Connect 재시작). 수집이 몰린 시간이면 기다림
- **넘길 곳**: 이고은 (refiner) · 김남국 (Connect)

### KafkaConnectTaskFailed
- **뜻**: Connect 커넥터 작업 실패 — DB 로 저장이 멈춤
- **확인**: `curl connect:8083/connectors/<이름>/status` 의 trace
- **조치**: Slack **Connect 작업 재시작** 체크박스. DB 쪽 오류면 DB 먼저
- **넘길 곳**: 김남국

### KafkaConnectStatusStale
- **뜻**: Connect 상태 수집(connect-exporter)이 5분 넘게 멈춤
- **조치**: `docker service update --force gamenuri_connect-exporter`

### RawTopicNoData
- **뜻**: 그 raw 토픽에 26시간 동안 새 데이터 없음 — **그 수집기가 조용히 멈춤**
- **확인**: `docker service ps gamenuri_collector-<출처>` · 로그의 API 오류(키 만료 · 차단 · 429)
- **조치**: 키 갱신 · 수집기 수동 실행 `docker service update --force gamenuri_collector-<출처>`
- **넘길 곳**: 한예찬 (수집)

### RawTopicNoDataWeekly
- **뜻**: 주 1회 수집(가격 이력, 일요일 02시)이 8일 동안 없음 — RawTopicNoData 와 같은 절차
