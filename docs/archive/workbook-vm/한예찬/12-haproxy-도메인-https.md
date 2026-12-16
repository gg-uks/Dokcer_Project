# 12. 도메인 · HTTPS · HAProxy (proxy)

사용자가 `https://gamenuri.store`로 들어오면 proxy의 HAProxy가 frontend1·2로 번갈아 보냅니다.
설정 파일은 `infra/haproxy/haproxy.cfg`, 도메인·인증서 기록은 `docs/network.md`가 기준입니다.

> <- **왜 도메인과 HTTPS가 필요한가**: 구글 OAuth는 IP 주소나 HTTP 주소를 redirect URI로 받지 않습니다(`docs/decisions.md` 2026-11-19). 그래서 로그인 기능(16장)의 선행 작업입니다.

## 12-1. 구상
| 결정 | 이유 |
|---|---|
| 도메인은 `gamenuri.store` (가비아 구입) | 구글 로그인에 도메인이 필요 |
| A 레코드 `@ → 192.168.0.222` (proxy의 **사설** IP) | 공유기 포트포워딩이 불가능하고 강의실 LAN 안에서만 접속하기 때문 |
| 인증서는 Let's Encrypt **DNS-01** (TXT 레코드 수동 입력) | 사설 IP라 외부에서 80포트 검증(HTTP-01)이 안 된다 |
| HAProxy가 TLS를 끝낸다(종단) | 뒤쪽 frontend·backend는 평문 HTTP로 단순하게 유지 |
| 80 → 443 301 리다이렉트 (2026-11-29) | 80이 평문으로 서비스되고 있어서 |
| 로드밸런싱은 라운드로빈 + `/api/health` 검사 | 한쪽이 죽으면 자동으로 빠지게 |

## 12-2. 도메인 연결 (가비아)
1. 가비아에서 도메인(`gamenuri.store`)을 구입합니다. 네임서버는 기본값을 씁니다.
2. DNS 관리에서 A 레코드를 추가합니다.

| 타입 | 호스트 | 값 |
|---|---|---|
| A | `@` | `192.168.0.222` (proxy가 강의실 LAN에서 받은 브리지 IP) |

3. 강의실 PC에서 확인합니다.
```
[PC] nslookup gamenuri.store
> Address: 192.168.0.222
```
> <- 학교·공유기 DNS가 "공개 이름이 사설 IP를 가리키는 응답"을 막는(rebinding 차단) 경우가 있습니다. 주소가 안 나오면 다른 DNS(8.8.8.8)로 다시 확인합니다.

## 12-3. HAProxy 설치와 인증서 발급 (proxy)
```
# 서버 확인
[admind@proxy ~]$ hostname

# HAProxy 와 certbot 설치
[admind@proxy ~]$ sudo dnf install -y haproxy certbot
```
```
# DNS-01 방식으로 인증서를 발급한다. 화면에 나오는 TXT 값을 가비아에 넣고 Enter
[admind@proxy ~]$ sudo certbot certonly --manual --preferred-challenges dns -d gamenuri.store
> Please deploy a DNS TXT record under the name _acme-challenge.gamenuri.store with the following value: <화면에 나온 값>
```
- 가비아 DNS 관리에 TXT 레코드를 추가합니다: 호스트 `_acme-challenge`, 값은 certbot이 보여 준 문자열.
- 추가 후 반영될 때까지 잠시 기다린 뒤 Enter를 누릅니다. 아래 명령으로 먼저 확인하면 실패를 줄입니다.
```
[PC] nslookup -type=TXT _acme-challenge.gamenuri.store 8.8.8.8
```
> <- 2026-11-20에 발급, 만료 2027-02-18. 원본은 `/etc/letsencrypt/live/gamenuri.store/`에 생깁니다.

HAProxy는 인증서와 개인 키를 **한 파일(PEM)** 로 합쳐서 읽습니다.
```
# 폴더를 만들고 fullchain + privkey 를 이어 붙인다
[admind@proxy ~]$ sudo mkdir -p /etc/haproxy/certs
[admind@proxy ~]$ sudo sh -c 'cat /etc/letsencrypt/live/gamenuri.store/fullchain.pem /etc/letsencrypt/live/gamenuri.store/privkey.pem > /etc/haproxy/certs/gamenuri.store.pem'
[admind@proxy ~]$ sudo chown root:haproxy /etc/haproxy/certs/gamenuri.store.pem
[admind@proxy ~]$ sudo chmod 640 /etc/haproxy/certs/gamenuri.store.pem
```
> <- 최종 권한은 `root:haproxy 640`입니다. 이 PEM에는 **개인 키가 들어 있어** 레포에 넣거나 메신저로 보내지 않습니다.

## 12-4. HAProxy 설정 (`/etc/haproxy/haproxy.cfg`)
레포의 `infra/haproxy/haproxy.cfg`를 그대로 씁니다. 부분별 의미는 다음과 같습니다.
```
frontend web
    bind *:80
    bind *:443 ssl crt /etc/haproxy/certs/gamenuri.store.pem
    http-request redirect scheme https code 301 unless { ssl_fc }
    http-request set-header X-Forwarded-Proto https if { ssl_fc }
    default_backend frontends

backend frontends
    balance roundrobin
    option httpchk GET /api/health
    server frontend1 frontend1:80 check
    server frontend2 frontend2:80 check

listen stats
    bind 10.0.1.1:8404
    stats enable
    stats uri /
```
| 줄 | 하는 일 |
|---|---|
| `bind *:443 ssl crt ...` | 443에서 TLS를 받아 PEM 인증서로 응답 |
| `redirect scheme https code 301 unless { ssl_fc }` | TLS가 아닌 요청(80)은 https로 보낸다 |
| `set-header X-Forwarded-Proto https` | 뒤쪽 서버가 원래 https였음을 알게 한다 |
| `balance roundrobin` | frontend1·2에 번갈아 보낸다 |
| `option httpchk GET /api/health` | frontend(nginx)가 Backend까지 이어져 있는지까지 검사 |
| `listen stats` | 내부망(10.0.1.1:8404)에서 상태 화면. 외부에는 열지 않는다 |

Kibana(`elk:5601`)를 같은 인증서로 여는 `frontend kibana` 블록도 같은 파일에 있습니다(남현식 요청, 발표용). 필요 없으면 뺍니다.

> <- 호스트 이름 `frontend1`, `frontend2`, `elk`는 `/etc/hosts`(`infra/hosts`)로 풀립니다. 먼저 `getent hosts frontend1`로 확인합니다.

```
# 설정 검사 (오류가 없어야 한다)
[admind@proxy ~]$ sudo haproxy -c -f /etc/haproxy/haproxy.cfg

# SELinux: 5601 처럼 기본 목록에 없는 포트를 쓸 때만 필요 (infra/elk/README.md 5장 참고)
[admind@proxy ~]$ sudo semanage port -a -t http_port_t -p tcp 5601

# 시작과 자동 시작
[admind@proxy ~]$ sudo systemctl enable --now haproxy
```
설정을 바꾼 뒤에는 검사 → 적용 순서입니다.
```
[admind@proxy ~]$ sudo haproxy -c -f /etc/haproxy/haproxy.cfg && sudo systemctl reload haproxy
```

## 12-5. 방화벽
proxy는 게이트웨이이므로 `iptables-nft-services`를 씁니다(`infra/network/gateway.sh`, 팀 워크북 01장). 내부 VM은 firewalld를 끕니다.
443·80이 외부(강의실 LAN)에서 들어올 수 있어야 합니다. 규칙은 게이트웨이 스크립트의 것을 따릅니다. `sudo iptables -L -n | grep -E '80|443'`로 확인합니다.

## 12-6. 확인
```
# 80 → 443 리다이렉트
[PC] curl -sI http://gamenuri.store | head -3
> HTTP/1.1 301 Moved Permanently
> location: https://gamenuri.store/

# 인증서와 응답
[PC] curl -s https://gamenuri.store/api/health
> {"status":"ok","server":"backend1", ...}

# 여러 번 호출하면 server 가 backend1·backend2 로 번갈아 나온다 (라운드로빈)
[PC] for i in 1 2 3 4; do curl -s https://gamenuri.store/api/health | grep -o '"server":"[a-z0-9]*"'; done
```
> <- 2026-11-26에 `server`가 backend1·2로 번갈아 나오는 것을 확인했습니다. 브라우저에서 자물쇠가 정상이어야 합니다(주소는 반드시 도메인, IP로 접속하면 인증서 경고).
> <- 한쪽 frontend를 끄면(`sudo systemctl stop nginx`) stats 화면에서 빨갛게 바뀌고 나머지로만 응답합니다. 이중 구성 장애 시험은 팀 일정(리허설)에서 따로 합니다.

## 12-7. 인증서 갱신 (⚠ 자동이 아님)
`--manual` 방식이라 자동 갱신이 되지 않습니다. **만료 2027-02-18 전에** 다시 합니다.
```
[admind@proxy ~]$ sudo certbot certonly --manual --preferred-challenges dns -d gamenuri.store
# TXT 값을 가비아에 넣고 Enter → 위 12-3 의 PEM 만들기 명령을 다시 실행
[admind@proxy ~]$ sudo systemctl reload haproxy
```

## 12-8. 겪은 문제와 주의
| 증상 | 원인 / 해결 |
|---|---|
| 도메인 접속이 안 됨 | 공유기 DNS의 rebinding 차단일 수 있다. 다른 DNS로 `nslookup` 확인 |
| HAProxy 시작 실패 | PEM 권한(`root:haproxy 640`)·경로 오타. `haproxy -c`와 `journalctl -u haproxy` |
| 80으로 접속하면 평문 서비스 | 리다이렉트 줄이 없을 때. 11/29에 추가 |
| Kibana 5601이 평문 http | 같은 인증서로 TLS 종단하도록 수정(11/29) |
| 로그인 쿠키가 안 붙음 | 쿠키가 `Secure`라 **https로만** 동작한다(16장). http로 접속하면 로그인이 풀린다 |
