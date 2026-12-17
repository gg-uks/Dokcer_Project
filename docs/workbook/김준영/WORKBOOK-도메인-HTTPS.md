# 도메인 · HTTPS(인증서) 워크북 (2026-12-15, 12-18 갱신)

`gamenuri.store` 를 강의실 LAN의 입구 주소(192.168.0.244)에 연결하고, Let's Encrypt 인증서로 HTTPS를 켠 과정이다.
처음부터 따라 하면 같은 결과가 나오도록 정리했다. 입구(HAProxy) 설정은 `WORKBOOK-HAProxy.md`, 구글 로그인은 `WORKBOOK-구글-로그인.md`.

## 0. 완성된 모습

- 도메인 `gamenuri.store` (가비아) → A 레코드 `192.168.0.244` (사설 주소라 같은 LAN 안에서만 열린다).
- 인증서: Let's Encrypt, CN `gamenuri.store`, **만료 2027-03-15**. 90일짜리이고 **자동 갱신되지 않는다** (수동 발급).
- `https://gamenuri.store` 200, `http://` 는 301 로 https 로 이동.
- 구글 로그인은 HTTPS 가 있어야 켤 수 있어서 이 작업이 먼저다.

| 무엇 | 어디 |
|---|---|
| 인증서 원본 (certbot) | `/etc/letsencrypt/live/gamenuri.store/` (node0 VM) |
| HAProxy 가 읽는 파일 | `deploy/.tls/gamenuri.store.pem` (인증서 + 개인키를 이어 붙인 것, **git 제외**) |
| 설정 | `deploy/targets/haproxy.compose.cfg` |

## 1. 준비물

- 가비아 도메인 관리 권한 (DNS 레코드 수정).
- node0 VM 에 `certbot` 설치, 80 · 443 포트를 쓸 수 있는 상태.
- 사설 주소(192.168.x.x)라서 **HTTP 방식 인증(80 포트로 확인)은 못 쓴다.** 밖에서 우리 서버로 들어올 수 없기 때문이다 → **DNS 방식**을 쓴다.

## 2. 도메인 연결 (가비아)

1. 가비아 → 도메인 → DNS 관리 → `gamenuri.store`.
2. A 레코드: 호스트 `@`, 값 `192.168.0.244`. (이미 있으면 값만 바꾼다. 같은 호스트에 A 가 두 개면 지운다.)
3. 확인 (수 분 걸릴 수 있다):
```bash
dig +short gamenuri.store        # 192.168.0.244
```
- 같은 LAN 이 아닌 PC 에서는 이 주소로 열리지 않는다. 발표장에서도 같은 LAN 에 있어야 한다.
- Swarm 으로 바꿀 때도 같은 주소(.244 = app1)를 쓴다. **node0 과 app1 은 동시에 못 켠다.**

## 3. 인증서 발급 (DNS 수동 인증)

```bash
sudo certbot certonly --manual --preferred-challenges dns -d gamenuri.store
```

1. certbot 이 `_acme-challenge.gamenuri.store` 에 넣을 **TXT 값**을 알려 주고 멈춘다. **Enter 를 누르지 말고** 기다린다.
2. 가비아 DNS 에 TXT 레코드를 추가한다: 호스트 `_acme-challenge`, 값은 certbot 이 보여준 문자열.
3. 퍼졌는지 확인한 뒤 Enter:
```bash
dig +short TXT _acme-challenge.gamenuri.store    # 방금 넣은 값이 보이면 된다
```
4. `Successfully received certificate` 가 나오면 끝. 만료일이 함께 표시된다.
- 이전 TXT 값이 남아 있으면 인증이 실패한다. 오래된 `_acme-challenge` 레코드는 지운다.
- 값이 안 보이는데 Enter 를 치면 실패한다. 조금 더 기다린다.

## 4. HAProxy 용 파일 만들기

HAProxy 는 **인증서 + 개인키를 한 파일로** 읽는다.
```bash
cd ~/game-nuri
sudo mkdir -p deploy/.tls
sudo sh -c 'umask 077; cat /etc/letsencrypt/live/gamenuri.store/fullchain.pem /etc/letsencrypt/live/gamenuri.store/privkey.pem > deploy/.tls/gamenuri.store.pem'
sudo chmod 644 deploy/.tls/gamenuri.store.pem    # 컨테이너 안 haproxy 사용자(uid 99)가 읽는다
sudo chmod 700 deploy/.tls                       # 폴더로 막는다
```
- 이 파일에는 **개인키가 들어 있다.** 출력하지 않고, 메신저·문서·git 에 올리지 않는다 (`*.pem` 은 git 제외).
- 인증서 파일이 없으면 haproxy 컨테이너가 뜨지 않는다. frontend 는 영향이 없어서 8081 · 8082 로 직접 열 수 있다.

## 5. 적용

HAProxy 띄우기는 `WORKBOOK-HAProxy.md` 3장. 인증서만 바꿀 때는 컨테이너만 다시 시작한다:
```bash
sudo docker compose -p gamenuri-compose --env-file deploy/.env.compose \
  -f deploy/targets/compose.generated.yml restart haproxy
```

## 6. 확인

```bash
curl -sI https://gamenuri.store | head -3                   # HTTP/2 200
curl -sI http://gamenuri.store  | grep -i location          # https://gamenuri.store/ (301)
echo | openssl s_client -connect gamenuri.store:443 -servername gamenuri.store 2>/dev/null \
  | openssl x509 -noout -subject -issuer -enddate           # CN=gamenuri.store, Let's Encrypt, 만료일
```
브라우저 자물쇠에 경고가 없어야 한다.

## 7. 갱신 (**2027-03-15 전에**)

자동 갱신이 아니라서 사람이 해야 한다. 3 → 4 → 5 를 그대로 반복한다.
- 갱신 안 하면 만료일에 브라우저가 경고를 띄우고, 구글 로그인도 안 된다.
- 운영 경보 문서(`docs/runbooks/alerts.md`)에 인증서 만료 경보의 조치 절차가 있다.
- 자동화하려면 DNS 플러그인(가비아는 공식 플러그인이 없다)이나 도메인을 다른 DNS 로 옮기는 방법이 필요하다 → 지금은 **한계로 둔다.**

## 8. 겪은 문제

| 증상 | 원인 | 해결 |
|---|---|---|
| certbot 이 인증 실패 | 예전 `_acme-challenge` TXT 가 남아 있거나 아직 안 퍼졌다 | 오래된 레코드 삭제, `dig` 로 새 값이 보인 뒤 Enter |
| haproxy 컨테이너가 안 뜸 | `deploy/.tls/gamenuri.store.pem` 이 없다 | 4장 다시 |
| haproxy 가 80 · 443 을 못 잡음 | VM 에 직접 설치한 haproxy 가 같은 포트를 쓰고 있다 | `sudo systemctl disable --now haproxy` 후 컨테이너 기동 |
| 다른 PC 에서 안 열림 | 사설 주소 | 같은 LAN 에서만 열린다 (정상) |

## 9. 남은 일

- 2027-03-15 전 갱신 (달력에 표시). 갱신하면 **node0 과 app1 두 곳**의 pem 을 같이 바꾼다.
- ~~Swarm 입구를 app1 로 옮길 때 같은 pem 을 app1 에 둔다~~ → 12/16 완료 (`/etc/haproxy/certs/gamenuri.store.pem`, `WORKBOOK-HAProxy.md` 7장).
