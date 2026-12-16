# 겜누리 Harbor push / pull 지침 (팀원용)

> 2026-12-08 기준. 이름·태그 규칙의 근거는 `containerization/naming-convention.md`, 설치 과정은 `WORKBOOK-harbor-구축.md`.
> **(제안)** 표시는 아직 팀이 확정하지 않은 내용이다. 확정되면 표시를 지운다.

## 한 장 요약

| | 값 |
|---|---|
| 주소 | `harbor.gamenuri.internal:8443` (웹: `https://harbor.gamenuri.internal:8443`) |
| 프로젝트 | `gamenuri` 하나 (비공개, push 하면 자동 취약점 스캔) |
| 이미지 이름 | `harbor.gamenuri.internal:8443/gamenuri/<서비스>:<태그>` 예) `.../gamenuri/backend:1.3.0` |
| 사람이 push 해도 되는 태그 | `dev-<짧은설명>` 만 |
| 릴리스·커밋 태그 (`1.3.0`, `sha-xxxxxxx`) | CI가 `ci` 로봇으로만 올린다 |
| 배포·시연 PC의 pull | `deploy` 로봇 |
| 절대 안 함 | `latest` 태그, 올린 버전 덮어쓰기, admin 계정으로 push, 비밀번호·시크릿을 Git·채팅에 올리기 |

---

## 1. 처음 한 번: 내 PC에서 Harbor 접속 준비

### Windows (Docker Desktop)
1. `harbor.crt`를 받는다: 팀 공유 파일 또는 `scp kevin@192.168.0.240:/opt/harbor/cert/harbor.crt .`
2. `harbor.crt` 더블클릭 → **인증서 설치** → **로컬 컴퓨터** → **모든 인증서를 다음 저장소에 저장** → **신뢰할 수 있는 루트 인증 기관** → 마침.
3. **관리자 권한** 메모장으로 `C:\Windows\System32\drivers\etc\hosts`를 열고 한 줄 추가:
   ```
   192.168.0.240 harbor.gamenuri.internal
   ```
4. 브라우저를 다시 열고 `https://harbor.gamenuri.internal:8443` → **경고 없이** 열리면 OK.
5. Docker Desktop을 쓰면 **Docker Desktop 재시작** (인증서를 시작할 때 읽는다).

### Linux (VM·노드)
```bash
scp kevin@192.168.0.240:/opt/harbor/cert/harbor.crt .
echo '192.168.0.240 harbor.gamenuri.internal' | sudo tee -a /etc/hosts
sudo mkdir -p /etc/docker/certs.d/harbor.gamenuri.internal:8443
sudo cp harbor.crt /etc/docker/certs.d/harbor.gamenuri.internal:8443/ca.crt
sudo cp harbor.crt /usr/local/share/ca-certificates/harbor.gamenuri.internal.crt
sudo update-ca-certificates
sudo systemctl restart docker      # Docker 29는 이걸 안 하면 push 때 x509 오류
curl https://harbor.gamenuri.internal:8443/api/v2.0/ping              # Pong
```

## 2. 계정: 사람 계정과 로봇 계정

Harbor에는 계정이 두 종류다. **사람은 사람 계정, 프로그램은 로봇 계정**을 쓴다.

### 2-1. 사람 계정 (각자 가입)
웹에서 **가입(Sign up)** → 한예찬에게 아이디를 알려 주면 `gamenuri` 멤버로 추가한다.

| 아이디 | `gamenuri` 역할 | 할 수 있는 것 |
|---|---|---|
| `hahnka` (한예찬) | 프로젝트 관리자 | 전부 (멤버 관리, 정책, 삭제) |
| `namguk` (보안 담당) | 프로젝트 관리자 | 스캔 정책·취약 이미지 차단 설정 |
| `junyoung`, `skxorud` | 개발자 | pull, push, 스캔 결과 보기. **삭제는 못 함** |

- `admin`은 시스템 설정(GC, 사용자 관리)에만 쓴다. 평소 작업은 한예찬의 `hahnka` 계정.
- `docker login`은 사람 계정 아이디·비밀번호로 한다 (§3).

### 2-2. 로봇 계정이란
로봇 계정은 **사람이 아니라 프로그램(CI, 서버)이 쓰는 Harbor 전용 계정**이다. 웹 로그인은 안 되고 `docker login`과 API만 된다. 한 프로젝트(`gamenuri`)에 묶여 있고, 정해 둔 권한만 가진다.

| 로봇 | 권한 | 누가 쓰나 | 언제 쓰나 |
|---|---|---|---|
| `robot$gamenuri+ci` | push + pull | CI (Gitea Actions / Jenkins) | main 머지 → 빌드 → `sha-xxxxxxx` push. Git 태그 `backend/1.3.0` → `1.3.0`·`1.3`·`1` push |
| `robot$gamenuri+deploy` | **pull만** | Swarm 매니저, 배포 서버, 시연 PC | `docker stack deploy --with-registry-auth` 때 이미지 받기 |

**왜 사람 계정과 나누나**
1. **새도 피해가 작다.** 서버나 CI 설정에 남은 비밀번호가 새도, `deploy`는 pull만 되고 `gamenuri` 밖은 못 본다. 사람 비밀번호를 서버에 뿌리면 그 사람 권한(웹 로그인, 다른 프로젝트)이 통째로 샌다.
2. **누가 올렸는지 분명하다.** 릴리스·`sha-` 이미지는 항상 `ci`가 올리므로, Harbor 기록에 사람 이름이 보이는 릴리스 태그는 규칙 위반이다.
3. **사람이 바뀌어도 안 끊긴다.** 팀원이 비밀번호를 바꾸거나 빠져도 CI·배포가 멈추지 않는다.
4. **시크릿만 바꾸면 된다.** 의심되면 로봇 시크릿만 새로 고쳐서 CI Secrets와 노드에 다시 넣는다.

**로봇 시크릿 다루기**
- 시크릿은 만들 때 한 번만 보인다. 팀 비밀 저장소에만 둔다. Git, 채팅, 문서 금지.
- CI에서는 Secrets `HARBOR_USER` = `robot$gamenuri+ci`, `HARBOR_PASSWORD` = 시크릿, `HARBOR_REGISTRY` = `harbor.gamenuri.internal:8443`.
- 이름에 `$`가 있어서 셸에서는 **작은따옴표**로 감싼다: `-u 'robot$gamenuri+ci'` (큰따옴표면 `$gamenuri`가 빈 값으로 바뀌어 로그인 실패).
- 사람은 로봇으로 로그인하지 않는다. 예외: 한예찬이 연결 시험할 때.

**만료 (지금은 12/28)와 연장** — 프로젝트 관리자(한예찬)가 한다
1. 웹 → `gamenuri` → **로봇 계정** → 해당 로봇 선택 → **편집** → 만료 기간을 늘리거나 "만료 없음" → 저장. 시크릿은 그대로라 CI·노드를 안 고쳐도 된다.
2. 이미 만료됐거나 시크릿이 새었으면 **시크릿 새로 고침(Refresh Secret)** → 새 시크릿을 CI Secrets와 모든 노드의 `docker login`에 다시 넣는다.
3. 만료 하루 전(12/27)에 연장한다. **(제안)** 발표(12/17~18)까지 끊기지 않게 지금 12/31 이후로 늘려 두기.

## 3. 로그인

```bash
docker login harbor.gamenuri.internal:8443 -u <내 아이디>          # 비밀번호 입력
docker logout harbor.gamenuri.internal:8443                         # 공용 VM에서 작업 끝나면
```
- Linux는 로그인 정보가 `~/.docker/config.json`에 평문(base64)으로 남는다. **공용 VM에서는 끝나면 logout.** Windows Docker Desktop은 자격 증명 관리자에 저장된다.
- 비공개 프로젝트라 로그인 없이 pull하면 `no basic auth credentials`가 정상이다.

## 4. 태그 규칙 (줄인 판)

| 태그 | 예 | 누가 올리나 | 배포 파일에 써도 되나 | 보존 |
|---|---|---|---|---|
| 릴리스 | `1.3.0` (+ `1.3`, `1`) | CI (`ci` 로봇), Git 태그 `backend/1.3.0` push 시 | 아니오 (당분간 기록용) | 영구, 덮어쓰기 금지 |
| 릴리스 후보 | `1.3.0-rc.1` | (지금 CI 는 받지 않음) | 아니오 | – |
| 커밋 | `sha-3f9a1c2` | CI, main 머지마다 | **예 (배포는 이 태그)** | 저장소마다 최근 20개 ※ |
| 개인 시험 | `dev-login-fix` | **사람 (개발자 역할)** | 아니오 | 저장소마다 최근 20개 ※ |
| 연결 시험 | `smoke` | 한예찬 | 아니오 | 수시 삭제 |

※ Harbor 태그 보관 규칙(2026-12-14): `X.Y.Z`처럼 점이 두 개인 태그는 항상 보관, 나머지는 `sha-`·`dev-` 를 합쳐 저장소마다 최근에 올린 20개. 자동 실행 일정은 없어서 관리자가 실행할 때 정리된다.

- `v`를 붙이지 않는다 (`1.3.0` ✓, `v1.3.0` ✗). `latest`는 쓰지 않는다.
- 이미지마다 버전이 따로다 (`backend:1.3.0`, `frontend:1.0.2`).
- 급한 수정도 덮어쓰지 말고 PATCH를 올린다 (`1.3.0` → `1.3.1`).
- 이미지 이름은 역할만: `backend`, `frontend`, `collector`, `refiner`, `kafka-connect`, `elasticsearch-nori`, `scheduler` (잠정 목록). `backend1`, `backend-v2`, 대문자, 밑줄 금지. 새 이미지는 naming-convention 표에 먼저 PR.

## 5. 이렇게 한다

### 5-1. 내가 만든 이미지를 시험으로 올려 보고 싶다 (개발자)
```bash
REG=harbor.gamenuri.internal:8443/gamenuri
docker build -t $REG/backend:dev-login-fix ./backend
docker push $REG/backend:dev-login-fix
```
- 태그는 **반드시 `dev-`로 시작**. 다른 사람과 겹치지 않게 브랜치·기능 이름을 쓴다.
- 이걸 compose·stack 파일에 넣지 않는다. 다른 사람이 같이 볼 때만 쓴다.
- 개발자 역할은 지울 수 없다. 잘못 올렸으면 한예찬에게 삭제를 부탁한다. 기간이 지나도 저절로 지워지지 않는다(§4 ※).

### 5-2. 정식 버전을 내고 싶다
사람이 `docker push`하지 않는다. **코드 → main 머지 → Git 태그**로 CI가 올린다.
```bash
git tag backend/1.3.0 && git push origin backend/1.3.0
```
→ CI가 `gamenuri/backend:1.3.0`, `1.3`, `1`을 `ci` 로봇으로 올린다 → Harbor가 자동 스캔.
→ 릴리스 태그는 당분간 기록용이다. 서버 배포는 §5-4 의 `sha-` 태그로 한다. 자세한 릴리스 방법: `docs/runbooks/release-tags.md`.

### 5-3. 받아서 실행하고 싶다 (누구나)
```bash
docker login harbor.gamenuri.internal:8443 -u <내 아이디>
docker pull harbor.gamenuri.internal:8443/gamenuri/backend:1.3.0
```
특정 커밋의 이미지는 `…/backend:sha-1a2b3c4` 처럼 받는다.

### 5-4. Swarm·배포 서버에서 (배포 담당)
```bash
docker login harbor.gamenuri.internal:8443 -u 'robot$gamenuri+deploy' --password-stdin   # 시크릿 붙여넣고 Ctrl-D
cd deploy
./deploy.sh sha-1a2b3c4                 # 이미지 9개가 모두 이 태그. 새 구성(mgr1~3)은 TARGET_V2=1 ./deploy.sh …
BACKEND_TAG=1.0.1 ./deploy.sh 1.0.0     # 이미지별: backend 만 1.0.1, 나머지 1.0.0 (deploy/README.md 6장)
```
- 지금은 **사람이 매니저에서 직접 실행**한다 (CI 의 `deploy` job 은 꺼져 있음). 실제 VM 에서는 아직 실행해 보지 않았다.
- `deploy.sh` 가 `--with-registry-auth` 를 붙인다(없으면 워커가 비공개 이미지를 못 받는다). 모든 노드에 §1 Linux 준비가 돼 있어야 한다.
- 되돌릴 때는 이전 `sha-` 태그로 다시 실행한다.

### 5-5. 공식 이미지(mariadb, mongo 등)
고치지 않으면 공식 이미지를 그대로 쓴다. Harbor에 미러할 때는 `gamenuri/mirror-<이름>:<원본 태그>` (예: `mirror-mariadb:10.11`). 미러는 한예찬이 올린다.

## 6. 올린 뒤 확인
- 웹 → `gamenuri` → 저장소 → 태그 → **취약점** 열에 스캔 결과가 보인다.
- High·Critical이 나오면 보안 담당(`namguk`)과 상의한다. **(제안)** 나중에 "High 이상 pull 차단"을 켜면 그런 이미지는 배포가 막힌다.

## 7. 자주 나는 오류

| 오류 | 원인 | 조치 |
|---|---|---|
| `x509: certificate signed by unknown authority` (login부터) | 인증서 신뢰 등록 안 함, 또는 certs.d 폴더 이름에 `:8443` 빠짐 | §1 다시 |
| login은 되는데 push에서 `x509` | Linux Docker 29: `update-ca-certificates` 뒤 Docker 재시작 안 함 | `sudo systemctl restart docker` |
| `no such host` | hosts에 이름이 없음 | §1의 hosts 줄 추가 |
| `unauthorized ... action: push` | pull 전용(`deploy`)이거나 프로젝트 멤버가 아님 | 내 계정으로 로그인했는지, 멤버로 추가됐는지 한예찬에게 확인 |
| `unauthorized: authentication required` (로봇) | 로봇 이름을 큰따옴표로 감쌈, 시크릿 만료 | 작은따옴표, 만료면 §2-2 |
| `no basic auth credentials` | 로그인 안 함 | `docker login` |
| 릴리스 태그 push가 거부됨 | 태그 불변 규칙(`[0-9]*.[0-9]*.[0-9]*`, 설정됨) | 정상. PATCH 올리기 |
| 같은 태그 push가 너무 빨리 끝남 | 이미 같은 내용이 있음 (권한 확인 안 된 것) | 권한 시험은 새 태그로 |
