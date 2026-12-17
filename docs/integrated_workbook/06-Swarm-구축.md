# 6. Swarm 구축 (담당: 한예찬)

## 0. 이 워크북으로 만드는 것

node0 을 내리고 **VM 9대 Docker Swarm** 으로 같은 서비스를 옮긴다 (12/16).

| 노드 | IP | 역할 | 상태 |
|---|---|---|---|
| mgr1 | .241 | manager — **Leader** · 배포 · cron · 자동 배포 | active |
| mgr2 · mgr3 | .242 · .243 | manager | drain (일을 받지 않음) |
| app1 | .244 | 앱 · **사용자 입구 HAProxy(VM)** | worker |
| app2 | .245 | 앱 | worker |
| data1 · data2 · data3 | .246 ~ .248 | DB · Kafka · 검색 · 백업(data3) | worker |
| mon1 | .249 | 모니터링 · NOC | worker |

- 스택 `gamenuri`, 서비스 52개, secret 29개, ingress `10.11.254.0/24`.
- 사용자 → app1 HAProxy(80 · 443) → app1 · app2 `:8080` (frontend).

**왜 이렇게 했나**
| 결정 | 이유 |
|---|---|
| 매니저 3대 | Raft 과반: 3대면 1대가 죽어도 2/3 로 계속 관리된다 (2대면 1대만 죽어도 멈춤) |
| mgr2 · mgr3 drain, **mgr1 은 active** | 매니저(1.5GB)에 앱을 올리지 않는다. 단 socket-proxy 는 manager 에서만 task 목록을 물을 수 있어 mgr1 은 남겼다 |
| DB · Kafka · ES 는 노드 **고정**(라벨) | 데이터가 노드 디스크(`/DATA`)에 있다. 다른 노드로 옮겨 뜨면 빈 DB 가 된다 |
| 정제기는 data3 고정 | 상태 파일이 백업(data3)과 같은 노드여야 함께 백업된다 |
| 입구 HAProxy 는 app1 **VM 에 apt 설치** | 입구가 Swarm 에 들어 있으면 스택을 내릴 때 입구도 같이 내려간다 |

## 1. Swarm 만들기

> 1 · 2절의 init · join · clone 명령은 기록에 남지 않아 결과(노드 목록 · 경로)에 맞춰 다시 적었다 (재구성).

```
kevin@mgr1:~$ docker swarm init --advertise-addr 192.168.0.241
> docker swarm join --token SWMTKN-1-… 192.168.0.241:2377
# 매니저 토큰은 따로 받는다
kevin@mgr1:~$ docker swarm join-token manager
kevin@mgr2:~$ docker swarm join --token <매니저 토큰> 192.168.0.241:2377
kevin@app1:~$ docker swarm join --token <워커 토큰> 192.168.0.241:2377
<- 토큰은 화면 · 채팅에 남기지 않는다
kevin@mgr1:~$ docker node update --availability drain mgr2
kevin@mgr1:~$ docker node update --availability drain mgr3
kevin@mgr1:~$ docker node ls
<- 9대 Ready, mgr1 Leader · mgr2 · mgr3 Reachable
```
ingress 는 강의실 대역과 겹치지 않는 `10.11.254.0/24` 로 다시 만들었다.

## 2. mgr1 준비 · 라벨 · secret

```
kevin@mgr1:~$ git clone https://git.gamenuri.internal:3000/gamenuri/docker-project.git /opt/game-nuri/repo
kevin@mgr1:/opt/game-nuri/repo/deploy$ cp .env.example .env && chmod 600 .env
# 노드 라벨 + secret 만들기 (비밀값은 프롬프트로 입력)
kevin@mgr1:/opt/game-nuri/repo/deploy$ bash setup-swarm.sh
kevin@mgr1:~$ docker node inspect data1 --format '{{.Spec.Labels}}'
```
- mgr1 에서 다른 노드로 SSH 키를 배포해 둔다 (폴더 준비 · 백업 확인 · 자동 배포에 쓴다).

## 3. 데이터 폴더 · 배포

```
kevin@mgr1:/opt/game-nuri/repo$ python deploy/targets/render.py swarm
kevin@mgr1:/opt/game-nuri/repo$ bash deploy/targets/prepare-data-dirs.sh swarm
<- 노드마다 ssh + root 컨테이너로 /DATA/<이름> 폴더를 만든다 (노드에서 sudo 불필요)
kevin@mgr1:/opt/game-nuri/repo/deploy$ TARGET_V2=1 bash deploy.sh 1.0.0
<- docker stack deploy 를 직접 쓰지 않는다. deploy.sh 가 render 결과 · 이미지별 태그 · --with-registry-auth 를 처리한다
kevin@mgr1:/opt/game-nuri/repo/deploy$ TARGET_V2=1 bash post-deploy.sh
<- DB 계정 · ES 인덱스 · Kafka 토픽 · 커넥터 (5장 5절과 같은 단계)
```

| 서비스 | 노드 | 데이터 |
|---|---|---|
| mariadb-pr · mongodb-pr · valkey · kafka1 | data1 | `/DATA/mariadb-pr` · `/DATA/mongodb-pr` |
| mongo-se1 · elasticsearch · monstache · kafka2 | data2 | `/DATA/mongo-se1` |
| mariadb-re · mongo-se2 · refiner · kafka3 · backup | data3 | `/DATA/mariadb-re` · `/DATA/mongo-se2` · `/DATA/refiner-state` |
| kafka4 · kafka5 (controller 전용) | app1 · app2 | Docker 볼륨 |

## 4. 데이터 옮기기 (node0 백업 → Swarm)

```
# node0 의 마지막 백업 폴더를 그대로 되살린다 (11장)
kevin@mgr1:/opt/game-nuri/repo/deploy$ bash restore.sh --live <백업 폴더>
```
결과 (80초): games 1,000 · price_history 857,973 · player_counts 513,000 · reviews 465,261 · users 12 · wishlists 18.

## 5. 입구 · cron · 자동 배포

1) app1 VM 에 HAProxy (apt). 서버는 `app1:8080` · `app2:8080`, 인증서는 node0 과 같은 pem.
2) mgr1 root crontab 에 `swarm.generated.cron` 10줄 (수집기 · 백업 · 알림 job). 로그 `/var/log/gamenuri-swarm.log`, 시간대 `Asia/Seoul`.
3) mgr1 에 `gamenuri-auto-deploy`, Gitea 변수 `SWARM_DEPLOY_HOST` · `SWARM_DEPLOY_USER` · `SWARM_ZAP_TARGET`.

```
kevin@mgr1:~$ docker stack services gamenuri --format '{{.Name}} {{.Replicas}}' | awk '{split($2,a,"/"); if (a[1]!=a[2]) print}'
<- 비어 있어야 한다. 0/0 은 cron 이 띄우는 job 이라 정상
kevin@mgr1:~$ for i in 1 2 3 4; do curl -s https://gamenuri.store/api/health -o /dev/null -w '%{http_code}\n'; done
> 200 … (app1 · app2 가 번갈아 답한다)
```

## 6. 롤링 업데이트 · 장애 시험

```
# 자동 배포가 backend 1.0.3 → 1.0.5 로 backend 계열 서비스 6개를 하나씩 교체
kevin@mgr1:~$ watch -n1 "docker service ps gamenuri_frontend --format '{{.Name}} {{.Image}} {{.CurrentState}}' | head -6"
# 매니저 장애
kevin@mgr1:~$ sudo poweroff
kevin@mgr2:~$ docker node ls
> mgr1 Unreachable · mgr2 Leader
<- 서비스는 n/n 그대로. Leader 는 원래 노드로 돌아가지 않는다 (어느 매니저에서 명령해도 된다)
```

## 7. 체크리스트

- [x] 9대 Ready, Leader mgr1
- [x] 서비스 n/n, 커넥터 상태 56개 RUNNING, ES green
- [x] `https://gamenuri.store` app1 · app2 번갈아
- [x] 01:30 백업 (data3) · devops 02:10 당겨 가기 — 12/17 첫 예약 실행 확인
- [x] 자동 배포 · 롤링 업데이트 · 매니저 장애 자동 전환
- [ ] Swarm app 노드 포트 방화벽 (node0 에만 설치됨)

## 8. 막힐 때 (실제로 겪은 것)

| 증상 | 원인 | 조치 |
|---|---|---|
| mgr2 · mgr3 가 worker 로 들어감 | worker 용 join 명령을 씀 | `docker node promote mgr2 mgr3` |
| `prepare-data-dirs.sh` 가 이미지 이름을 잘못 읽음 | `.env` 값 뒤의 `# 설명` 까지 읽음 | 줄 뒤 주석 제거 (#177) |
| `backend:1.0.2` 배포 불가 | Harbor 가 취약 이미지 pull 차단 | `backend/1.0.3` 새 릴리스 |
| `post-deploy.sh` 뒤 테이블 0개 · ES 400 | 첫 `ssh` 가 표준 입력(SQL · JSON)을 먼저 읽음 | `ssh -n` (#180) |
| ES `yellow` · 한글 분석기 없음 | `games` 인덱스가 매핑 없이 자동 생성됨 | Monstache 끄고 인덱스 다시 만든 뒤 켬 → green (#190) |
| app1 이 Down 인 채 배포 | 무상태 서비스가 app2 에 몰림 | app1 Ready 를 기다린 뒤 배포 |
| `backend-alerts` 실패 | `SMTP_USER` 비어 있음 | 메일 설정 필요 (남은 일) |

> 더 자세한 원본: [`../한예찬/WORKBOOK-swarm-구축.md`](../workbook/한예찬/WORKBOOK-swarm-구축.md) · [`../../../deploy/README.md`](../../deploy/README.md) · [`../../../deploy/targets/README.md`](../../deploy/targets/README.md)
