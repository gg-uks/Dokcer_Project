# 내 PC 에서 띄워 보기 (로컬 테스트)

운영과 **같은 스택 · 같은 이미지 · 같은 초기화 스크립트**를 PC 1대(Docker Desktop, 단일 노드 swarm)에 올리고 자동 점검까지 한다.
운영과 다른 점은 `make-local.py` 가 바꾸는 것뿐이다: 노드 고정 라벨 제거 · replicas 1 · 메모리/힙 축소 · 백업 NFS → 로컬 볼륨 · 공식 이미지는 Docker Hub 에서 직접.

## 준비
| 항목 | 값 |
|---|---|
| Docker Desktop | Settings > Resources > Memory **10GB 이상** (LITE 는 8GB), 디스크 30GB 여유 |
| Windows | **WSL2 터미널(Ubuntu)** 에서 실행 (Git Bash 아님). 레포는 WSL 안(`~/game-nuri`)에 clone 하면 빌드가 빠르다 |
| Mac (Apple Silicon) | 그대로 된다. Kafka · ES 는 arm64 이미지가 있다 |
| 처음 실행 시간 | 이미지 받기 · 빌드 10~20분, 이후 2~3분 |

## 실행
```bash
cd game-nuri
./deploy/local/local-up.sh              # 전체 45개 서비스
LITE=1 ./deploy/local/local-up.sh       # Kibana · Grafana · DB exporter · cAdvisor 빼고 39개
```
실제 키를 넣으면 수집기 · AI 도 진짜로 돈다 (안 넣으면 가짜 값 → 그 기능만 실패):
```bash
GEMINI_API_KEY=... AI_MODEL=gemini-... SLACK_WEBHOOK=https://hooks.slack.com/services/... \
STEAM_KEY=... ITAD_KEY=... TWITCH_CLIENT_ID=... TWITCH_CLIENT_SECRET=... ./deploy/local/local-up.sh
```

`local-up.sh` 가 하는 일: ① swarm 생성(overlay 풀 10.20.0.0/16) ② 이미지 8개 빌드(CI 와 같은 Dockerfile) ③ secret 26개(무작위) ④ 스택 배포 ⑤ DB 기동 대기 ⑥ `post-deploy.sh`(rs0 · 계정 · ES · 토픽 · 커넥터) ⑦ `smoke-test.sh`

## 자동 점검 (`smoke-test.sh`, 따로 다시 돌려도 됨)
| 묶음 | 확인하는 것 |
|---|---|
| 서비스 | 상시 서비스 replicas 가 전부 n/n |
| 진입점 | `localhost/nginx-health` · `/api/health` · React 화면 · `/metrics` 가 밖에 안 보이는지 |
| 저장소 | MariaDB 복제(re ← pr) · MongoDB rs0 3대 · Valkey 인증 · ES + nori |
| 파이프라인 | Kafka 투표자 5 · 토픽 · Connect 플러그인 · 커넥터 RUNNING · **clickstream 메시지가 Kafka → Connect → ES 까지 실제로 들어가는지** |
| 모니터링 | Prometheus 가 backend · kafka · connect 를 수집 · 시험 경보가 ai-monitor 에 도착 |
| 자가 복구 | backend 컨테이너를 강제로 죽이면 swarm 이 새로 띄우는지 |

## 직접 해 볼 것
```bash
docker stack services gamenuri                          # 전체 상태
open http://localhost                                   # 서비스 (Windows: 브라우저에 입력)
docker service scale gamenuri_collector-steam-players=1 # 수집기 1번 실행 (STEAM_KEY 필요) → 로그 확인
docker service logs -f gamenuri_ai-monitor              # 경보가 오면 AI 해석 결과가 여기 (Slack 없으면)
docker service update --image local/gamenuri/backend:dev --force gamenuri_price-svc  # 한 도메인만 무중단 재배포 연습
curl -sI http://localhost/api/games/1/prices | grep -i x-api-service   # → price-svc
docker kill $(docker ps -qf name=gamenuri_kafka2)       # 브로커 1대 장애 → 서비스 계속 · 경보 확인
```

## 데이터 넣기 (화면에 게임 · 가격이 보이게)
처음 띄우면 DB 가 비어 있다. 수집기는 스케줄(KST 03:00 등)에만 돌고, 실제 API 키가 있어야 데이터를 받는다.

**1) 키 넣기** — 키는 각자 발급한다. 레포에는 키가 없다 (이름과 발급처만 `keys.env.example` 에 있음)
```bash
cp deploy/local/keys.env.example deploy/local/keys.env   # keys.env 는 .gitignore → 커밋 안 됨
nano deploy/local/keys.env                               # 발급처를 보고 값 채우기 (빈 키는 그 기능만 꺼짐)
./deploy/local/use-keys.sh deploy/local/keys.env         # 스택 내림 → 키를 Docker secret 으로 → 다시 올림 → 바로 수집
rm deploy/local/keys.env                                 # (선택) 키는 이미 secret 안에 있다
```
키 이름 · 발급처 표는 레포 첫 화면 README 6-1. 키 값은 화면 · 로그에 찍히지 않는다.

**2) 지금 바로 수집 (게임 30개)**
```bash
./deploy/local/collect-now.sh            # igdb → itad 가격 → steam 상세 · 동접 · 리뷰 · 리뷰요약
LIMIT=100 ./deploy/local/collect-now.sh  # 더 많이
```
끝에 MariaDB 테이블별 건수가 나온다 → 브라우저 새로고침. 다나와(2~3시간)는 `SOURCES=danawa` 로 따로.

## 정리
```bash
./deploy/local/local-down.sh            # 스택만 내림 (데이터 유지)
PURGE=1 ./deploy/local/local-down.sh    # 볼륨 · secret · 이미지까지 삭제
docker swarm leave --force              # swarm 모드 해제
```

## 문제 해결
| 증상 | 원인 · 조치 |
|---|---|
| `elasticsearch` 가 계속 재시작 · 로그에 `max virtual memory areas` | WSL: `wsl -d docker-desktop sysctl -w vm.max_map_count=262144` 후 `docker service update --force gamenuri_elasticsearch` |
| 서비스가 `0/1` · `docker service ps` 에 `insufficient resources` / OOM | Docker Desktop 메모리를 늘리거나 `LITE=1` |
| `cadvisor` 만 실패 | Docker Desktop 환경 차이 — 테스트에는 영향 없음 (`LITE=1` 은 제외) |
| `/api/health` 가 degraded | 어떤 저장소가 안 붙었는지 응답 JSON 에 나온다 → 그 서비스 로그 |
| 스택 파일을 고쳤다 | 운영 `deploy/docker-stack.yml` 을 고치고 `python3 deploy/local/make-local.py` (로컬 파일은 생성물) |
