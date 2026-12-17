# HAProxy(입구 로드밸런서) 워크북 (2026-12-15, 12-18 갱신)

사용자가 처음 만나는 입구다. 80 은 443 으로 보내고, HTTPS 를 풀어서 frontend 2대에 번갈아 보낸다.
인증서는 `WORKBOOK-도메인-HTTPS.md` 에서 만든다.

## 0. 완성된 모습

```
사용자 ─ HTTPS ─▶ haproxy (80 · 443) ─▶ frontend  (nginx :80) ─┐
                                      └▶ frontend2 (nginx :80) ─┴▶ *-svc (backend)
```
- 이미지 `library/haproxy:3.2.28-alpine` (3.2 LTS, 2030 까지 지원). Trivy HIGH/CRITICAL 0건 확인.
- 80 → 443 으로 **301**. 응답 헤더 `X-Served-By` 로 어느 frontend 가 답했는지 보인다.
- 서버가 죽으면 2초 간격 건강 검사(`/nginx-health`)로 빼고, 살아나면 다시 넣는다.
- 컨테이너 보안: `cap_drop: ALL`, `no-new-privileges`, 메모리 64m.

| 무엇 | 어디 |
|---|---|
| 설정 | `deploy/targets/haproxy.compose.cfg` |
| 서비스 정의 | `deploy/targets/render.py` (compose 를 렌더링하면 `haproxy` 가 추가된다) |
| 인증서 | `deploy/.tls/gamenuri.store.pem` (git 제외) |

## 1. 처음에는 VM 에 직접 설치했다 (apt)

먼저 VM 에 apt 로 설치해 설정을 검증했고, 그 뒤 같은 설정을 **컨테이너로 옮겼다.**

| | VM 설치 (apt) | 컨테이너 (지금) |
|---|---|---|
| 관리 | `systemctl` | `docker compose` |
| 설정 위치 | `/etc/haproxy/haproxy.cfg` | `deploy/targets/haproxy.compose.cfg` (git 으로 관리) |
| 서버 주소 | `127.0.0.1:8081`, `:8082` (published 포트) | `frontend:80`, `frontend2:80` (Docker 내장 DNS) |
| 장점 | 단순 | 나머지 서비스와 같은 방식으로 배포 · 버전이 설정과 함께 남는다 |

- 둘이 같은 80 · 443 을 쓰므로 **동시에 못 켠다.** 컨테이너로 옮길 때 `sudo systemctl disable --now haproxy` 를 먼저 한다.

## 2. 설정 읽기 (`haproxy.compose.cfg`)

| 부분 | 하는 일 |
|---|---|
| `resolvers docker` | 컨테이너 이름을 Docker 내장 DNS(127.0.0.11)로 찾는다. `init-addr … none` 이라 frontend 가 아직 없어도 HAProxy 는 뜬다 |
| `bind :443 ssl crt …pem` | HTTPS 를 여기서 풀어서(TLS 종료) 뒤로는 HTTP 로 보낸다. 최소 TLS 1.2 |
| `redirect scheme https code 301 unless { ssl_fc }` | http 로 들어오면 https 로 보낸다 |
| `X-Forwarded-For` · `X-Forwarded-Proto https` | 뒤의 backend 가 원래 사용자 IP 와 https 여부를 알게 한다 (로그인 쿠키 `Secure` 판단에 필요) |
| `del-header Forwarded` | 사용자가 보낸 위조 헤더를 지운다 |
| `balance roundrobin` | frontend 1 → 2 → 1 → 2 로 번갈아 |
| `option httpchk GET /nginx-health` · `check inter 2s fall 2 rise 2` | 2초마다 확인, 2번 실패하면 제외, 2번 성공하면 복귀 |
| `add-header X-Served-By` | 응답에 서버 이름을 붙인다 (시연용) |

- 통계 페이지(stats)는 일부러 뺐다. 외부에 노출할 이유가 없다.

## 3. 띄우기 (node0)

```bash
cd ~/game-nuri
python3 deploy/targets/render.py compose      # haproxy 서비스가 들어간 compose.generated.yml 생성
sudo systemctl disable --now haproxy          # VM 에 직접 설치한 게 있으면 먼저 멈춘다
sudo docker compose -p gamenuri-compose --env-file deploy/.env.compose \
  -f deploy/targets/compose.generated.yml up -d haproxy
sudo docker compose -p gamenuri-compose --env-file deploy/.env.compose \
  -f deploy/targets/compose.generated.yml ps haproxy
```

## 4. 확인

```bash
curl -sI https://gamenuri.store | grep -iE 'HTTP/|x-served-by'
for i in 1 2 3 4; do curl -sI https://gamenuri.store | grep -i x-served-by; done   # frontend1, frontend2 번갈아
curl -sI http://gamenuri.store | grep -iE 'HTTP/|location'                         # 301 → https
```

## 5. 시연: 한 대를 죽여도 서비스는 산다 (강사님 요청)

```bash
# 1) 번갈아 답하는 걸 보여 준다
for i in 1 2 3 4; do curl -sI https://gamenuri.store | grep -i x-served-by; done
# 2) frontend 한 대를 멈춘다
sudo docker compose -p gamenuri-compose --env-file deploy/.env.compose \
  -f deploy/targets/compose.generated.yml stop frontend2
# 3) 5초쯤 뒤: 계속 200, 전부 frontend1 이 답한다
for i in 1 2 3 4; do curl -s -o /dev/null -w '%{http_code}\n' https://gamenuri.store; done
for i in 1 2 3 4; do curl -sI https://gamenuri.store | grep -i x-served-by; done
# 4) 되살린다 → 다시 번갈아 답한다
sudo docker compose -p gamenuri-compose --env-file deploy/.env.compose \
  -f deploy/targets/compose.generated.yml start frontend2
```
- 건강 검사가 2번 연속 실패해야 빼므로(2초 × 2) **멈춘 직후 몇 초는** 오류가 날 수 있다. 시연 때 미리 말해 둔다.
- HAProxy 자체는 한 대다. 이것이 입구의 **단일 장애점**이다 (아래 한계).

## 6. 인증서 바꿀 때

pem 을 새로 만든 뒤 컨테이너만 재시작한다 (`WORKBOOK-도메인-HTTPS.md` 7장).

## 7. Swarm 의 입구 (app1, 12/16 구축)

Swarm 에서는 HAProxy 를 **컨테이너가 아니라 app1 VM 에 apt 로 설치**했다 (systemd 서비스).

| | Single (node0) | Swarm (app1) |
|---|---|---|
| 설치 | Compose 서비스 `haproxy` (컨테이너) | `apt install haproxy` (VM) |
| 설정 | `deploy/targets/haproxy.compose.cfg` | `deploy/targets/haproxy.app1.cfg` → `/etc/haproxy/haproxy.cfg` |
| 뒤쪽 서버 | `frontend:80`, `frontend2:80` (Docker DNS) | `app1:8080`, `app2:8080` (VM 의 호스트 모드 포트) |
| 인증서 | `deploy/.tls/gamenuri.store.pem` | 같은 pem 을 `/etc/haproxy/certs/` 에 (0600) |
| 관리 | `docker compose … restart haproxy` | `sudo systemctl restart haproxy` |

- 왜 VM 에 깔았나: Swarm 서비스로 80 · 443 을 열면 ingress 가 **9대 모두**의 80 · 443 을 잡는다. 입구는 app1 한 곳이면 되므로 VM 에 둔다.
- frontend 가 각 app 노드에서 8080 을 직접 열어야 하므로 Swarm 배포는 `TARGET_V2=1` 로 한다.
- 설치 명령은 `deploy/targets/README.md` 의 "Swarm 입구", 실제 구축 기록은 `../한예찬/WORKBOOK-swarm-구축.md` 1장 9단계.
- 12/16 확인: `https://gamenuri.store/api/health` 200, 응답이 app1 · app2 번갈아.

## 8. 한계 (발표에서 숨기지 않는다)

- **HAProxy 가 1대**라서 입구가 단일 장애점이다. 이중화(keepalived + VIP)는 남는 IP 가 없어서 못 한다.
- node0 과 app1 이 같은 IP 라서 둘을 동시에 못 켠다. 시연을 바꿀 때는 VM 을 꺼야 한다 (컨테이너만 멈추는 걸로는 안 된다).

## 9. 겪은 문제

| 증상 | 원인 | 해결 |
|---|---|---|
| 컨테이너가 안 뜨고 바로 종료 | pem 파일 없음 · 권한 | `WORKBOOK-도메인-HTTPS.md` 4장 |
| 80 · 443 이 이미 사용 중 | VM 의 haproxy 서비스 | `systemctl disable --now haproxy` |
| `503 Service Unavailable` | frontend 두 대 모두 건강 검사 실패 | `docker compose ps`, `curl http://192.168.0.244:8081/nginx-health` (frontend 포트는 LAN 주소에만 열려 있어 `localhost` 로는 안 된다) |
| 로그인 후 바로 풀림 | `COOKIE_SECURE=true` 인데 HTTP 로 접속 | https 로 접속 · `X-Forwarded-Proto` 확인 |
