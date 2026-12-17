# 5. Single 배포 — node0 (담당: 한예찬 · 입구는 김준영)

## 0. 이 워크북으로 만드는 것

node0(.244) 한 대에 겜누리 전체를 `docker compose` 로 띄우고, 그 앞에 **HAProxy + HTTPS + 구글 로그인** 을 붙인다.

| 항목 | 값 |
|---|---|
| VM | node0 · 8 vCPU · 14GB · Docker 29.10.1 · Compose v5 |
| 프로젝트 이름 | `gamenuri-compose` |
| 파일 | `deploy/docker-stack.yml` → `render.py compose` → `deploy/targets/compose.generated.yml` |
| 서비스 | 53개. 그중 일정 작업 11개(수집기 8 · `connect-apply` · `backend-alerts` · `backup`)는 `profiles: [jobs]` 라 `up -d` 로 켜지지 않고 cron 이 `run --rm` 으로 돌린다 |
| 입구 | `https://gamenuri.store` → HAProxy(80 · 443) → frontend · frontend2 |
| 비밀 | `deploy/.secrets-compose/` (root 전용, 36개) · 설정 `deploy/.env.compose` (600) |
| 데이터 | `/DATA/<이름>` 바인드 (11장) |

**왜 이렇게 했나**: stack 파일 하나만 사람이 고치고 Compose · Swarm 용은 만들어 쓴다. 두 환경이 같은 이미지 · 같은 설정에서 나오므로 "Single 에서 되는데 Swarm 에서 안 된다" 가 줄어든다.

## 1. 사전 확인 (읽기만)

```
kevin@node0:~$ hostname; ip -4 -br addr
> node0 … 192.168.0.244/24
kevin@node0:~$ free -h; nproc; df -h /
kevin@node0:~$ curl -I https://harbor.gamenuri.internal:8443
<- -k 없이 200
kevin@node0:~$ sysctl vm.max_map_count
> vm.max_map_count = 262144
<- Elasticsearch 가 요구한다
```

## 2. 레포 · 렌더링

```
# Gitea 는 내부 CA 서명이라 ca.crt 를 먼저 등록 (1장 4-2 와 같은 방법)
kevin@node0:~$ sudo apt install -y python3-venv
kevin@node0:~$ git clone https://git.gamenuri.internal:3000/gamenuri/docker-project.git ~/game-nuri && cd ~/game-nuri
kevin@node0:~/game-nuri$ python3 -m venv .venv && . .venv/bin/activate && pip install -r deploy/targets/requirements.txt
kevin@node0:~/game-nuri$ python3 deploy/targets/render.py compose
> … services
kevin@node0:~/game-nuri$ grep -n "8081\|8082" deploy/targets/compose.generated.yml
> 192.168.0.244:8081 · 192.168.0.244:8082
<- frontend 는 localhost 가 아니라 LAN 주소에만 열린다
```

## 3. 비밀 파일 · 설정 파일

```
kevin@node0:~/game-nuri/deploy$ sudo python3 targets/prepare-compose-secrets.py
> Secrets prepared; no values printed.
kevin@node0:~/game-nuri/deploy$ cp .env.example .env.compose && chmod 600 .env.compose
# 값 바꾸는 함수 (있으면 바꾸고 없으면 붙임)
kevin@node0:~/game-nuri/deploy$ s(){ if grep -q "^$1=" .env.compose; then sed -i "s|^$1=.*|$1=$2|" .env.compose; else echo "$1=$2" >> .env.compose; fi; }
kevin@node0:~/game-nuri/deploy$ s REGISTRY harbor.gamenuri.internal:8443
kevin@node0:~/game-nuri/deploy$ s HUB harbor.gamenuri.internal:8443/dockerhub
kevin@node0:~/game-nuri/deploy$ s TAG 1.0.0
kevin@node0:~/game-nuri/deploy$ s KAFKA_CLUSTER_ID "$(python3 -c 'import uuid,base64;print(base64.urlsafe_b64encode(uuid.uuid4().bytes).decode().rstrip("="))')"
kevin@node0:~/game-nuri/deploy$ grep -E '^[A-Z_]+=$' .env.compose | cut -d= -f1
<- 빈 항목 "이름" 만 본다. .env.compose 를 cat 하지 않는다 (비밀번호가 있다)
```
- `HUB` 는 Harbor 의 Docker Hub **프록시 캐시** 다. 공식 이미지도 Harbor 를 거쳐 받으므로 Docker Hub 횟수 제한에 걸리지 않고 Harbor 스캔을 받는다.
- 외부 API 키는 처음에 `local-dummy` 로 들어간다 → 수집기 · AI 만 실패하고 나머지는 뜬다.

## 4. 띄우기

```
# pull 전용 로봇으로 로그인 (비밀 폴더가 root 전용이라 compose 를 sudo 로 돌린다 → 로그인도 root)
kevin@node0:~/game-nuri$ sudo docker login harbor.gamenuri.internal:8443 -u 'robot$gamenuri+deploy'
kevin@node0:~/game-nuri$ C="sudo docker compose -p gamenuri-compose --env-file deploy/.env.compose -f deploy/targets/compose.generated.yml"
kevin@node0:~/game-nuri$ $C config --quiet; echo "config exit=$?"
> config exit=0
<- 'variable is not set' 경고는 Swarm 에서만 쓰는 변수라 무시
kevin@node0:~/game-nuri$ $C pull
<- 약 5분
kevin@node0:~/game-nuri$ $C up -d
<- 1분. 이 시점에 *-svc 5개가 unhealthy 인 것은 정상 (DB 계정이 아직 없다)
```

## 5. 초기화 (`post-deploy.sh`, 약 3분)

```
kevin@node0:~/game-nuri$ sudo COMPOSE=1 ./deploy/post-deploy.sh
```
| 단계 | 정상 출력 |
|---|---|
| 1. MongoDB | `rs0 초기화` · 계정 4개 |
| 2. MariaDB | `= 테이블 29개` |
| 3. Elasticsearch | `kibana_system` · 인덱스 생성 |
| 4. Kafka | `Created topic …` 29개 |
| 5. Connect | 커넥터 25개 등록 → 모두 `RUNNING` |
| 끝 | `✔ 완료.` |

<- 여러 번 실행해도 결과가 같다. 중간에 실패하면 다시 실행한다.

## 6. 입구: 도메인 · 인증서 (김준영)

1) 가비아 DNS: A 레코드 `@` → `192.168.0.244` (사설 주소라 같은 LAN 에서만 열린다)
2) 사설 주소라 80 포트 인증을 못 쓴다 → **DNS 인증**
```
kevin@node0:~$ sudo certbot certonly --manual --preferred-challenges dns -d gamenuri.store
<- 알려 준 TXT 값을 가비아에 _acme-challenge 로 넣고, 퍼진 것을 확인한 뒤에 Enter
kevin@node0:~$ dig +short TXT _acme-challenge.gamenuri.store
```
3) HAProxy 는 인증서 + 개인키를 **한 파일** 로 읽는다
```
kevin@node0:~/game-nuri$ sudo mkdir -p deploy/.tls
kevin@node0:~/game-nuri$ sudo sh -c 'umask 077; cat /etc/letsencrypt/live/gamenuri.store/fullchain.pem /etc/letsencrypt/live/gamenuri.store/privkey.pem > deploy/.tls/gamenuri.store.pem'
kevin@node0:~/game-nuri$ sudo chmod 644 deploy/.tls/gamenuri.store.pem && sudo chmod 700 deploy/.tls
<- 파일은 컨테이너 안 haproxy 사용자가 읽게, 폴더로 막는다. git 에는 안 올라간다
```
<- 인증서 만료 **2027-03-15**, 자동 갱신이 아니다 (수동 DNS 인증).

## 7. 입구: HAProxy 컨테이너 (김준영)

설정 `deploy/targets/haproxy.compose.cfg` (이미지 `haproxy:3.2-alpine`, `cap_drop ALL` · 메모리 64m)

| 설정 | 하는 일 |
|---|---|
| `bind :443 ssl crt …pem` · 최소 TLS 1.2 | HTTPS 를 여기서 풀고 뒤로는 HTTP |
| `redirect scheme https code 301 unless { ssl_fc }` | http → https |
| `X-Forwarded-For` · `X-Forwarded-Proto https` | 뒤의 backend 가 원래 사용자 IP · https 여부를 안다 (쿠키 `Secure`) |
| `balance roundrobin` | frontend 1 → 2 → 1 → 2 |
| `option httpchk GET /nginx-health` · `inter 2s fall 2 rise 2` | 2초마다 확인, 2번 실패면 빼고 2번 성공이면 넣는다 |
| `resolvers docker` | 컨테이너 이름을 Docker DNS 로 찾는다 |

```
# 먼저 VM 에 apt 로 깐 HAProxy 로 설정을 검증한 뒤 컨테이너로 옮겼다. 둘 다 80 · 443 을 쓰므로 VM 쪽을 끈다
kevin@node0:~/game-nuri$ sudo systemctl disable --now haproxy
kevin@node0:~/game-nuri$ $C up -d haproxy
kevin@node0:~$ for i in 1 2 3 4; do curl -sI https://gamenuri.store | grep -i x-served-by; done
> frontend1 · frontend2 · frontend1 · frontend2
kevin@node0:~$ curl -sI http://gamenuri.store | grep -iE 'HTTP/|location'
> HTTP/1.1 301 … location: https://gamenuri.store/
```

**시연: 한 대를 죽여도 산다**
```
kevin@node0:~/game-nuri$ $C stop frontend2
kevin@node0:~$ for i in 1 2 3 4; do curl -s -o /dev/null -w '%{http_code}\n' https://gamenuri.store; done
> 200 200 200 200
<- 5초쯤 뒤부터 전부 frontend1 이 답한다
kevin@node0:~/game-nuri$ $C start frontend2
```
<- 한계: HAProxy 자신은 한 대다(SPOF). keepalived · VIP 는 만들지 않았다 (IP 가 모자라고 게이트웨이 VM 을 뺐다).

## 8. 구글 로그인 (김준영)

1) Google Cloud Console → OAuth 동의 화면(외부 · 테스트 사용자 등록) → OAuth 클라이언트 ID(웹)
   - 승인된 리디렉션 URI: `https://gamenuri.store/api/auth/google/callback` (**한 글자도 다르면 안 된다**)
2) 값 넣기 — 화면 · 셸 기록에 남지 않게 프롬프트로
```
kevin@node0:~/game-nuri/deploy$ s PUBLIC_BASE_URL https://gamenuri.store
kevin@node0:~/game-nuri/deploy$ s COOKIE_SECURE true
kevin@node0:~/game-nuri/deploy$ read -rp "구글 Client ID: " CID; s GOOGLE_CLIENT_ID "$CID"; unset CID
kevin@node0:~/game-nuri/deploy$ read -rsp "구글 Client Secret: " CSEC; echo
kevin@node0:~/game-nuri/deploy$ sudo sh -c 'umask 022; printf %s "$0" > .secrets-compose/google_client_secret' "$CSEC"; unset CSEC
kevin@node0:~/game-nuri/deploy$ sudo wc -c .secrets-compose/google_client_secret
<- 값이 아니라 글자 수만 본다. printf %s 라 끝 줄바꿈이 안 들어간다
kevin@node0:~/game-nuri$ $C up -d --force-recreate user-svc
```
<- 로그인 세션은 Valkey 에 24시간, 브라우저에는 `Secure` · `HttpOnly` 쿠키 (7장 Valkey).

## 9. 확인

```
kevin@node0:~/game-nuri$ $C ps --format 'table {{.Service}}\t{{.Status}}' | grep -E 'starting|unhealthy|Restarting|Exit'
<- 비어 있어야 한다 (바로 하면 ES 가 starting)
kevin@node0:~$ B=http://192.168.0.244:8081/api
kevin@node0:~$ curl -s -o /dev/null -w '%{http_code}\n' $B/health
> 200
kevin@node0:~$ curl -s -o /dev/null -w '%{http_code}\n' https://gamenuri.store/api/games/popular
> 200
kevin@node0:~$ docker ps | wc -l
<- 컨테이너 약 49개 (리허설 12/17)
```

## 10. 내리기 · 다시 올리기 (Swarm 으로 바꿀 때)

```
kevin@node0:~/game-nuri/deploy/targets$ docker compose --project-name gamenuri-compose --env-file ../.env.compose -f compose.generated.yml down
<- -v 를 붙이지 않는다. 볼륨 · /DATA 는 남는다
kevin@node0:~$ sudo poweroff
# 다시 올릴 때 (Swarm 이 꺼져 있을 때만)
kevin@node0:~/game-nuri/deploy/targets$ docker compose --project-name gamenuri-compose --env-file ../.env.compose -f compose.generated.yml up -d
<- down 으로 내린 컨테이너는 부팅해도 저절로 안 뜬다. post-deploy.sh 는 다시 안 돌려도 된다 (28초, 1분 안에 healthy)
```

## 11. 체크리스트

- [x] `post-deploy.sh` 완료, 커넥터 25개(task 포함 상태 56개) RUNNING
- [x] `/api/health` 의 `db_write` · `db_read` · `valkey` · `es` 모두 ok
- [x] `https://gamenuri.store` 200 · http 301 · 번갈아 응답 · 한 대 죽여도 200
- [x] 구글 로그인 · 쿠키 `Secure`
- [x] 백업 복원 리허설 (MariaDB games 1,000 · price_history 728,929 · MongoDB reviews 462,069)

## 12. 막힐 때

| 증상 | 원인 | 조치 |
|---|---|---|
| `git clone` 이 `certificate signer not trusted` | node0 에 내부 CA 없음 | `ca.crt` 등록 |
| `Password for 'https://%E3…'` | 한글 입력 상태로 아이디 | 영문으로 |
| `post-deploy.sh` 가 mongosh 에서 멈춤 | `docker exec -i` 가 터미널 입력을 기다림 | 스크립트 수정됨 (그냥 실행) |
| haproxy `address already in use` (80) | VM 에 깐 `haproxy.service` 가 부팅 때 먼저 잡음 | `systemctl disable --now haproxy` |
| haproxy `Restarting`, `no SSL certificate specified` | pem 파일이 없어 **Docker 가 같은 이름의 빈 폴더를 만듦** | 빈 폴더 `rmdir` → pem 을 만들고 `up -d --force-recreate haproxy` |
| 구글 `redirect_uri_mismatch` | 콘솔의 URI 와 `PUBLIC_BASE_URL` 이 다름 | 둘을 똑같이 |
| 로그인 뒤 다시 로그아웃 상태 | `COOKIE_SECURE=true` 인데 http 로 접속 | https 로 접속 |

> 더 자세한 원본: [`../한예찬/WORKBOOK-node0-배포.md`](../workbook/한예찬/WORKBOOK-node0-배포.md) · [`../김준영/WORKBOOK-HAProxy.md`](../workbook/김준영/WORKBOOK-HAProxy.md) · [`../김준영/WORKBOOK-도메인-HTTPS.md`](../workbook/김준영/WORKBOOK-도메인-HTTPS.md) · [`../김준영/WORKBOOK-구글-로그인.md`](../workbook/김준영/WORKBOOK-구글-로그인.md)
