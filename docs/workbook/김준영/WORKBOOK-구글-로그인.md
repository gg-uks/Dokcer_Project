# 구글 로그인 워크북 (2026-12-15, 12-18 갱신)

구글 OAuth 로 로그인하게 만든 과정이다. 로그인은 **도메인 + HTTPS 가 있어야** 한다 (`WORKBOOK-도메인-HTTPS.md`, `WORKBOOK-HAProxy.md` 를 먼저).
**Client ID · Client Secret 값은 이 문서에 적지 않는다.** 이름과 넣는 법만 적는다.

## 0. 완성된 모습

- 화면의 "구글로 로그인" → 구글 → 다시 `https://gamenuri.store` 로 돌아와 로그인 상태.
- 세션은 Valkey 에 **24시간** (12/16 에 7일 → 24시간, 이유는 `WORKBOOK-Valkey.md` 2절), 브라우저에는 `Secure` · `HttpOnly` 쿠키.
- 코드는 `backend/app/api/auth.py` 의 `/api/auth/google/login` · `/api/auth/google/callback` (API 명세 `docs/contracts/api.md`).

```
브라우저 ─▶ /api/auth/google/login ─▶ 구글 로그인 화면
구글 ─ code + state ─▶ /api/auth/google/callback ─▶ 세션 쿠키 발급 ─▶ /
```

## 1. 구글 클라우드 콘솔에서 만들기

1. Google Cloud Console → 프로젝트 → **API 및 서비스 → OAuth 동의 화면**
   - 앱 이름, 지원 이메일. 사용자 유형은 **외부**. 게시 상태가 "테스트"면 **테스트 사용자**에 발표 때 쓸 계정을 넣는다 (안 넣으면 `access_denied`).
2. **사용자 인증 정보 → 사용자 인증 정보 만들기 → OAuth 클라이언트 ID** → 유형 **웹 애플리케이션**
   - **승인된 자바스크립트 원본**: `https://gamenuri.store`
   - **승인된 리디렉션 URI**: `https://gamenuri.store/api/auth/google/callback`
3. 만들면 **클라이언트 ID** 와 **클라이언트 보안 비밀번호**가 나온다. 보안 비밀번호는 `GOCSPX-` 로 시작한다. 창을 닫기 전에 옮겨 둔다.

> 리디렉션 URI 는 **한 글자도 다르면 안 된다** (`http` vs `https`, 끝의 `/`, 포트). 코드는 `PUBLIC_BASE_URL + /api/auth/google/callback` 으로 만든다.

## 2. 우리 쪽 설정 이름

| 이름 | 어디에 | 값 |
|---|---|---|
| `PUBLIC_BASE_URL` | `.env.compose` | `https://gamenuri.store` (리디렉션 URI 의 앞부분이 된다) |
| `COOKIE_SECURE` | `.env.compose` | `true` (HTTPS 에서만 쿠키) |
| `GOOGLE_CLIENT_ID` | `.env.compose` | 클라이언트 ID (비밀은 아니지만 값은 문서에 안 적는다) |
| `google_client_secret` | **비밀 파일** `deploy/.secrets-compose/google_client_secret` (Swarm 은 Docker secret) | 보안 비밀번호 |

`GOOGLE_REDIRECT_URI` 는 `PUBLIC_BASE_URL` 에서 자동으로 만들어진다 (`deploy/docker-stack.yml`).

## 3. 값 넣기 (node0)

화면에 값이 남지 않게 **프롬프트로 입력**한다. 값을 명령줄에 직접 쓰면 셸 기록에 남는다.
```bash
cd ~/game-nuri/deploy
s(){ if grep -q "^$1=" .env.compose; then sed -i "s|^$1=.*|$1=$2|" .env.compose; else echo "$1=$2" >> .env.compose; fi; }

s PUBLIC_BASE_URL https://gamenuri.store
s COOKIE_SECURE true

read -rp  "구글 Client ID: " CID;       s GOOGLE_CLIENT_ID "$CID";  unset CID
read -rsp "구글 Client Secret: " CSEC; echo
sudo sh -c 'umask 022; printf %s "$0" > .secrets-compose/google_client_secret' "$CSEC"; unset CSEC
```
- **질문 문구에 값을 넣거나 값에 따옴표를 붙이지 않는다.** 따옴표 안에 ID 를 넣고 붙여 넣으면 명령이 깨진다 (실제로 겪음).
- 끝 줄바꿈이 비밀 파일에 들어가면 안 된다 → `printf %s` 를 쓴다.
- 확인은 **글자 수만** 본다 (값은 출력하지 않는다):
```bash
sudo wc -c .secrets-compose/google_client_secret      # 35 (GOCSPX- 로 시작하는 보통 길이)
grep -c '^GOOGLE_CLIENT_ID=.' .env.compose            # 1
```

## 4. 적용

user-svc 가 비밀을 읽으므로 다시 만든다.
```bash
cd ~/game-nuri
sudo docker compose -p gamenuri-compose --env-file deploy/.env.compose \
  -f deploy/targets/compose.generated.yml up -d --force-recreate user-svc
```

## 5. 확인

1. `https://gamenuri.store/login` → "Google 로 계속하기".
2. 구글 로그인 후 `https://gamenuri.store` 로 돌아와 상단에 로그인 상태가 보인다.
3. 개발자 도구 → Application → Cookies: 세션 쿠키에 `Secure`, `HttpOnly` 가 있다.
4. 서버 로그에 개인정보·토큰이 없어야 한다 (코드 규칙).

## 6. 겪은 문제

| 증상 | 원인 | 해결 |
|---|---|---|
| 구글 화면에서 `redirect_uri_mismatch` | 콘솔의 리디렉션 URI 와 `PUBLIC_BASE_URL` 이 다르다 (http/https, 끝 `/`) | 콘솔 값을 위 1장 그대로 |
| `access_denied` / "앱이 확인되지 않음" | 동의 화면이 "테스트" 상태이고 계정이 테스트 사용자가 아니다 | 테스트 사용자에 추가 |
| 로그인 버튼이 눌러도 안 됨 · 503 | 설정 3개(ID · secret · redirect) 중 하나가 비어 있다 (`auth.py` 가 하나라도 비면 막는다) | `.env.compose` 빈 값 확인 (이름만): `grep -E '^[A-Z_]+=$' .env.compose \| cut -d= -f1` |
| 로그인했는데 바로 풀림 | `COOKIE_SECURE=true` 인데 http 로 접속했다 | https 로 접속 |
| 명령이 이상하게 실행됨 | `read -rp` 질문 문구 안에 ID 를 붙여 넣었다 | 3장처럼 변수로 받는다 |
| Steam 로그인 오류 | `steam_key` 가 `local-dummy` | 실제 키로 교체 후 user-svc 다시 만들기 (구글과 별개) |

## 7. 보안 메모

- Client Secret 이 노출됐다면 콘솔에서 **새 비밀번호를 만들고 이전 것을 삭제**한다 (채팅·문서·git 에 붙여 넣은 적이 있으면).
- `.env.compose` 와 `.secrets-compose/` 는 git 에 올리지 않는다 · `cat` 하지 않는다.
- 사용자 비밀번호는 저장하지 않는다 (구글이 인증). 우리는 구글이 준 이메일 · 이름만 users 에 둔다.

## 8. 남은 일

- Swarm: `deploy/setup-swarm.sh` 가 `google_client_secret` 을 프롬프트로 받아 **Docker secret** 으로 넣고, `deploy/.env` 에 `PUBLIC_BASE_URL=https://gamenuri.store` 를 둔다.
  입구가 같은 주소(.244 = app1)라 구글 콘솔의 리디렉션 URI 는 **바꿀 필요가 없다**. 구축 순서는 `../한예찬/WORKBOOK-swarm-구축.md`.
- 동의 화면을 "프로덕션"으로 올릴 필요는 없다 (발표는 테스트 사용자로 충분).
