# 겜누리: Compose / Swarm 운영 후보 (Network & DevSecOps)

상태: 설계 및 설정 초안. 기존 main 배포 경로는 유지한다. 실제 VM에서 검증 후 전환한다.
기존 서비스 카탈로그를 그대로 사용하고 `render.py`가 배포 대상별 설정을 생성한다.
새 주소/노드 설계는 `../../docs/container-network-security.md` 참고.

## Single · Swarm 동시 운영 — 주소가 겹치지 않게
| 구분 | Single (Compose · node0) | Swarm (9대) |
|---|---|---|
| 입구 (강의실 LAN) | **192.168.0.244** (gw-b 보조 주소) | **192.168.0.243** (gw-b) |
| VM 주소 | 192.168.56.138 | 192.168.56.11 · .22 · .31 · .41 (PC-A) / .139 · .140 · .149 · .159 · .160 (PC-B) |
| 컨테이너 망 | bridge 172.20.0~5.0/24 (node0 안에서만) | overlay 10.11.0~5.0/24 · ingress 10.11.254.0/24 · docker_gwbridge 172.18.0.0/16 |
| 프로젝트 / 스택 이름 | `gamenuri-compose` | `gamenuri` |
| Prometheus 대상 | node0 만 | Swarm 노드 + gw · devops · backup |
| 백업 저장 위치 (backup VM) | `/BACKUP/single/` (제안) | `/BACKUP/swarm/` (제안) |
- node0 은 Swarm 에 join 하지 않는다 (두 환경의 DB · Kafka · ES 는 서로 독립).
- 호스트 cron 은 node0 · mgr1 에 따로 있다 → 수집기는 **한쪽만** 켠다 (외부 API 호출 한도 · 중복 수집 방지).
- 구글 로그인 리디렉션 주소는 두 입구 모두 등록 (`https://192.168.0.243/...` · `https://192.168.0.244/...` 또는 도메인 2개).

## 공통 준비
- Ubuntu 26.04 VM, Docker Engine iptables backend, Compose v2, Python venv, openssl.
- 물리망/VM/NIC 주소 및 정적 라우팅은 팀 승인 후 구성. 기존 Rocky Linux용 node.sh/gateway.sh를 새 주소에 그대로 실행하지 않는다.
- 별도 테스트 VM에서 `sudo sysctl -w vm.max_map_count=262144` 설정.
- 기존 Dockerfile의 이미지 8개를 동일 TAG로 빌드하거나 Harbor에서 pull. 기존 `deploy/local/local-up.sh`의 빌드 목록 참고 (스크립트 전체를 실행하면 Swarm이 생성됨).
- 생성 파일은 Git에서 제외. `python3 -m venv .venv; . .venv/bin/activate; pip install -r deploy/targets/requirements.txt` 후:

```sh
python deploy/targets/render.py compose
python deploy/targets/render.py swarm
python -m unittest discover -s deploy/targets -p 'test_*.py'
```

## Compose (node0: 192.168.0.244 · app1 과 같은 IP — 둘 중 하나만 켠다)
처음 확인(12/14): Ubuntu 26.04, Docker 29.10.1, Compose v5.8.1, 8 vCPU · 12GiB, `vm.max_map_count=262144`, Harbor 인증서 · hosts 등록됨.
호스트 지표: `prometheus-node-exporter` 를 **egress-net 게이트웨이(172.20.5.1:9100)에만** 열어 설치한다 (LAN 에 9100 노출 안 함, Prometheus 대상도 render.py 가 같은 주소로 만든다). 설치 순서는 PR 본문 · 아래 런북.
HTTPS 입구는 **haproxy 컨테이너**(compose 서비스 `haproxy`, 설정 `haproxy.compose.cfg`)가 맡는다 → `https://gamenuri.store`. 인증서 넣는 법은 아래 "HTTPS 입구".
실제로 띄운 기록 · 겪은 문제: `../../docs/workbook/한예찬/WORKBOOK-node0-배포.md`. 처음이면 내부 CA 등록(Gitea clone)과 `python3-venv` 설치가 먼저다.

```sh
# 0. 레포 · 렌더링 (node0 에서)
git clone https://git.gamenuri.internal:3000/gamenuri/docker-project.git ~/game-nuri && cd ~/game-nuri
python3 -m venv .venv && . .venv/bin/activate && pip install -r deploy/targets/requirements.txt
python3 deploy/targets/render.py compose          # → deploy/targets/compose.generated.yml (git 에서 제외)

# 1. deploy/.env.compose — deploy/.env.example 을 복사해 채운다. 최소한:
#    REGISTRY=harbor.gamenuri.internal:8443   HUB=harbor.gamenuri.internal:8443/dockerhub
#    TAG=sha-<main 빌드 7자리>   ES_VERSION=8.19.26   KAFKA_CLUSTER_ID=<kafka-storage random-uuid>
#    (CADVISOR_IMAGE 는 더 이상 안 쓴다 — Harbor gamenuri/cadvisor:${TAG})
#    이미지별 태그(선택): BACKEND_TAG=1.0.1 처럼 <이미지>_TAG 를 두면 그 이미지만 그 태그, 없으면 TAG.
#    한 번만 바꿔 띄울 때는 sudo BACKEND_TAG=1.0.1 docker compose … up -d backend 처럼 앞에 붙인다 (명령줄이 .env.compose 보다 우선)

# 2. 비밀 파일 26개 + Harbor 로그인 (pull 전용 robot$gamenuri+deploy)
sudo python3 deploy/targets/prepare-compose-secrets.py
sudo docker login harbor.gamenuri.internal:8443   # 비밀 폴더가 root 전용이라 compose 도 sudo 로 → 로그인도 root 로

# 3. 띄우기
sudo docker compose -p gamenuri-compose --env-file deploy/.env.compose -f deploy/targets/compose.generated.yml config --quiet
sudo docker compose -p gamenuri-compose --env-file deploy/.env.compose -f deploy/targets/compose.generated.yml pull
sudo docker compose -p gamenuri-compose --env-file deploy/.env.compose -f deploy/targets/compose.generated.yml up -d
sudo COMPOSE=1 ./deploy/post-deploy.sh
```

### HTTPS 입구 (haproxy 컨테이너 · Compose 전용)
사용자 → `haproxy`(192.168.0.244:80·443) → `frontend` · `frontend2`(nginx) → `*-svc`. 80 은 443 으로 301, 응답 헤더 `X-Served-By` 로 어느 frontend 가 답했는지 보인다.
```sh
# 1. 인증서: certbot 이 만든 fullchain + privkey 를 이어 붙여 deploy/.tls/ 에 둔다 (*.pem 은 git 제외)
sudo mkdir -p deploy/.tls
sudo sh -c 'umask 077; cat /etc/letsencrypt/live/gamenuri.store/fullchain.pem /etc/letsencrypt/live/gamenuri.store/privkey.pem > deploy/.tls/gamenuri.store.pem'
sudo chmod 644 deploy/.tls/gamenuri.store.pem   # 컨테이너의 haproxy 사용자(uid 99)가 읽는다. 폴더는 0700 으로 막는다
sudo chmod 700 deploy/.tls

# 2. VM 에 직접 설치한 haproxy 가 있으면 먼저 멈춘다 (같은 80 · 443)
sudo systemctl disable --now haproxy

# 3. 렌더링 후 띄우기
python3 deploy/targets/render.py compose
sudo docker compose -p gamenuri-compose --env-file deploy/.env.compose -f deploy/targets/compose.generated.yml up -d haproxy
curl -sI https://gamenuri.store | grep -iE 'HTTP/|x-served-by'
```
- 인증서는 90일이고 `--manual` 발급이라 자동 갱신되지 않는다. 같은 `certbot certonly --manual …` 를 다시 하고 1번을 반복한 뒤 `docker compose … restart haproxy`.
- 인증서 파일이 없으면 haproxy 가 뜨지 않는다 (frontend 는 영향 없음 — 8081·8082 로 직접 접속 가능).
- Swarm(app1)에서 쓰려면 같은 설정에서 `server` 두 줄만 `app1:8080` · `app2:8080` 으로 바꾼다 (아직 서비스로 넣지 않았다).

비밀 생성: `sudo python3 deploy/targets/prepare-compose-secrets.py` (PyYAML 불필요). `deploy/.secrets-compose/` 아래에 기존 `deploy/setup-swarm.sh`가 정의하는 같은 이름의 비밀 파일 26개와 초기화 계정 비밀번호를 준비한다. Compose는 Swarm secret과 달리 호스트 파일 bind mount이므로 호스트 디스크 암호화 및 파일 ACL이 필요하다. 일반 secret은 컨테이너의 비root 사용자도 읽을 수 있게 모드 0444, 상위 디렉터리는 0700. Mongo keyfile 복제본 `mongo_keyfile_restricted`은 UID:GID 999:999 / 0400, ES 비밀번호 복제본 `es_elastic_password_restricted`은 1000:0 / 0400. 원본 `mongo_keyfile` 및 ES 원본은 초기화 및 다른 서비스에 필요. 사용자 namespace remap 환경은 UID 매핑 검증 필요. `prepare-compose-secrets.py` 참고. 비밀을 CLI/로그에 출력하지 않는다. 기존 post-deploy.sh 및 exporter 환경변수의 자격증명 노출 가능성은 후속 개선 대상.
- frontend 2개는 8081/8082; HAProxy만 접근 허용. Grafana/Kibana는 루프백 포트 + SSH 터널.
- 기존 Compose 프로젝트와 이름이 겹치지 않게 별도 project name/volume 사용.
- 새로 설치할 때 첫 `up -d` 전에 `./deploy/targets/prepare-data-dirs.sh compose` (`/DATA/<이름>` 7개, node0 은 12/16 에 `infra/backup/node0-bind-migrate.sh` 로 옮겼다).
- backup-store 볼륨에 .backup-store 표식 생성 후 백업 실행 및 별도 서버로 전송.
- 운영 초기화 성공 이후에만 생성된 cron을 root 또는 승인된 Docker 운영 계정의 crontab에 등록 (Compose 비밀 경로는 root 전용). 수집기 및 백업은 `run-job.sh compose <service>`로 수동 검증.

## Swarm (Manager 3 / Worker 6)
- 새 설치에서만 `docker swarm init --advertise-addr 192.168.56.139 --default-addr-pool 10.11.0.0/16 --default-addr-pool-mask-length 24` (ingress 주소가 서비스망과 겹치지 않도록 서비스 배포 전 확인/재생성: 10.11.254.0/24).
- Manager: mgr1, mgr2, mgr3. Worker: app1/app2/data1/data2/data3/mon1. 노드 hostname 일치 필요.
- manager 는 mgr2·mgr3 drain · mgr1 active(`socket-proxy` 가 manager 에서만 돈다), app1/app2에 role=app, 각각 zone=b/a 라벨 설정. 나머지는 hostname 배치 고정. 새 클러스터에서 `TARGET_V2=1 ./deploy/setup-swarm.sh` 실행 (mgr2·3 drain 및 app 라벨 설정, secrets 생성). 기존 방식으로 실행하면 구 토폴로지 라벨을 사용하므로 주의.
- Swarm secrets 29개는 위 TARGET_V2 모드로 준비. 비밀 원본 보관은 manager 전용, mode 0600. `deploy/.env` 값을 새 주소에 맞춰 검토.
- data3에서 /srv/gamenuri/backup 생성 및 .backup-store 표식, 디스크 마운트 확인. 호스트 rsync는 별도 제한된 SSH 계정으로 backup VM에 전송. NFS 사용하지 않음.
- 생성된 cron은 mgr1 등 단 하나의 manager 호스트에서 실행한다. manager drain 상태에서도 호스트의 Docker CLI는 동작한다. scheduler 장애 시 중복 실행 금지, 수동 전환. task timeout 1시간.
- **첫 배포 전에** DB · 정제기 데이터 폴더 `/DATA/<이름>` 을 노드별로 만든다 (bind 볼륨은 폴더가 없으면 task 가 뜨지 않는다): `python deploy/targets/render.py swarm && ./deploy/targets/prepare-data-dirs.sh swarm` — manager 에서, 노드마다 ssh (data1: mariadb-pr · mongodb-pr, data2: mongo-se1, data3: mariadb-re · mongo-se2 · refiner-state). 여러 번 돌려도 같다. `infra/backup/README.md` 3장
- `TARGET_V2=1 ./deploy/deploy.sh <sha-7자>`는 준비된 환경에서만 실행. 초기화: `TARGET_V2=1 ./deploy/post-deploy.sh`.
- **지금 구성(게이트웨이 VM 없음)의 입구는 app1 의 HAProxy 다** — 아래 "Swarm 입구". targets/haproxy.cfg 는 게이트웨이를 둘 때의 후보.
- (게이트웨이를 둘 때) HAProxy는 targets/haproxy.cfg 후보 사용. Single(Compose)과 Swarm을 **동시에** 운영: 입구 IP를 나눈다 (Swarm https://192.168.0.243 · Single https://192.168.0.244, gw-b enp0s3에 두 주소). 기존 gateway 설정 자동 수정하지 않음.
- manager drain으로 cAdvisor는 worker에서만 실행; manager node-exporter는 호스트에서 제공.

### Swarm 입구 (app1 의 HAProxy)

```sh
# mgr1 에서 설정 · 인증서를 app1 으로 보낸다 (인증서 내용은 화면에 내지 않는다)
cd /opt/game-nuri/repo/deploy
scp targets/haproxy.app1.cfg .tls/gamenuri.store.pem app1:/tmp/

# app1 에서
grep -q ' app2$' /etc/hosts || echo '192.168.0.245 app2' | sudo tee -a /etc/hosts
grep -q ' app1$' /etc/hosts || echo '192.168.0.244 app1' | sudo tee -a /etc/hosts
sudo apt-get install -y haproxy
sudo install -d -m 700 /etc/haproxy/certs
sudo install -m 600 /tmp/gamenuri.store.pem /etc/haproxy/certs/ && rm /tmp/gamenuri.store.pem
sudo install -m 644 /tmp/haproxy.app1.cfg /etc/haproxy/haproxy.cfg
sudo haproxy -c -f /etc/haproxy/haproxy.cfg && sudo systemctl enable haproxy && sudo systemctl restart haproxy
curl -sk -o /dev/null -w '%{http_code}\n' --resolve gamenuri.store:443:192.168.0.244 https://gamenuri.store/api/health   # 200
```

## 전환 금지 조건
CIDR 충돌, 실제 포트 차단 실패, Mongo/ES secret 접근 오류, DB 초기화 실패, 리소스 부족, 스케줄러 중복 실행, 백업 복원 미검증 시 main 배포 금지. 이 후보는 운영과 동시에 같은 호스트에서 올리지 않는다. Swarm stack 이름은 기존과 동일하므로 기존 환경에 적용하면 서비스 변경이 발생한다. 빈 클러스터에서 먼저 검증한다.
