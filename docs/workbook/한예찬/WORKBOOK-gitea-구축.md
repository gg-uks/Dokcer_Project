# 겜누리 Gitea 구축 워크북 (devops VM, 2026-12-08 최종 상태 기준)

12/8 저녁에 devops VM에 Gitea를 올린 과정을, **처음부터 그대로 따라 하면 같은 결과가 나오도록** 순서대로 정리했다. 형식은 Harbor 워크북(`WORKBOOK-harbor-구축.md`)과 같다.
Harbor가 먼저 있는 devops VM(Docker·네트워크 설정 끝) 위에 얹는 것을 전제로 하므로 **VM 네트워크·Docker 설치는 Harbor 워크북 1~3장**을 따른다.

> 출처: `gitea-설치기록-2026-12-08.md`(실제 실행 기록), `devops/docker-compose.yml`·`devops/README.md`(레포의 원래 설계), 12/8 작업 대화.
> 레포의 원래 설계(`git.gamenuri.store`, Let's Encrypt, named volume)에서 **이름·인증서·볼륨 경로를 바꿨다.** 이유는 0장 "왜 이렇게 했나".

> **접속 주소 (2026-12-14)**: devops VM에는 `192.168.0.240`으로 붙는다. 구축 절차에 남은 `192.168.56.10`(호스트 전용 어댑터 · 인증서 SAN)은 12/8 당시 설정 기록이며, 12/14 확인 때는 응답하지 않았다.

---

## 0. 완성된 모습

| 항목 | 값 |
|---|---|
| VM | `devops` (Harbor와 같은 VM), Ubuntu 26.04.1, Docker 29.1.3, 메모리 7.3 GiB (Gitea 기동 뒤 여유 5.9 GiB) |
| Gitea | 1.22.6 (`gitea/gitea:1.22`), PostgreSQL 16 (`postgres:16`), `docker compose` 한 벌 (`/opt/gitea/docker-compose.yml`), `restart: unless-stopped` |
| 주소 | 웹 `https://git.gamenuri.internal:3000` (Gitea가 직접 HTTPS), git SSH `2222` |
| 데이터 | `/opt/gitea/data` (Gitea), `/opt/gitea/postgres` (DB), `/opt/gitea/certs` (서버 인증서, 읽기 전용 마운트), `/opt/gitea/.env` (DB 비밀번호, 600) |
| 인증서 | **내부 CA** `/opt/ca/ca.crt` (10년, 2036-12) → 서버 `git.crt` (2년, 2028-12). SAN = `git.gamenuri.internal`, `192.168.56.10`, `192.168.0.240`, `127.0.0.1` |
| 계정 | 관리자 `gitadmin`(비상용), 사람 `hahnka`·`namguk`·`junyoung`·`skxorud` (임시 비밀번호, 첫 로그인 때 변경) |
| 조직·팀 | 조직 `gamenuri` (비공개). Owners = `hahnka`(CI/CD) · `gitadmin`(비상용), developers(쓰기) = `junyoung`(팀장)·`namguk`(보안)·`skxorud` (2026-12-14에 `namguk`을 Owners → developers 로 변경) |
| 레포 | `gamenuri/docker-project` ← GitHub `gg-uks/Dokcer_Project` 마이그레이션 (459 커밋, 브랜치 7, 태그 0, 22 MiB) |
| `main` 보호 | 직접 push 금지, 리뷰 1명, 오래된 승인 무효화 |
| 가입 | `DISABLE_REGISTRATION=true` (계정은 관리자가 만든다) |
| VM 사용자 | `kevin` (uid 1000) |

**왜 이렇게 했나** (레포 원래 설계와 다른 점)
| 원래 설계 | 실제 | 이유 |
|---|---|---|
| `git.gamenuri.store` (공인 도메인) | `git.gamenuri.internal` | 공인 도메인은 가비아 DNS 레코드와 Let's Encrypt DNS 인증, 90일 갱신이 따로 들고, 레코드가 사설 IP라 어차피 팀원 PC에서만 통한다. Harbor와 같은 `.internal` 방식으로 통일. |
| Let's Encrypt 인증서 | 내부 CA가 서명 | 서비스가 늘어도 팀원 PC에는 `ca.crt` 하나만 배포하면 된다. |
| named volume (`gitea-data`) | `/opt/gitea/data` 바인드 마운트 | 백업 경로가 눈에 보이고 Harbor(`/data/harbor`)와 같은 방식. |
| 구글 로그인 때문에 `.store` 유지 | 서비스 도메인(`gamenuri.store`)은 그대로, Gitea·Harbor만 `.internal` | 구글 로그인은 서비스 쪽 문제다. 개발 도구 주소는 내부 이름으로 충분. |

**어느 주소로 접속하나** (같은 이름, hosts만 다르다)
| 어디서 | hosts에 적을 줄 |
|---|---|
| devops VM 자신 | `127.0.0.1 git.gamenuri.internal` |
| 한예찬 PC(Windows, devops VM이 도는 PC) | `192.168.0.240 git.gamenuri.internal` |
| 팀원 PC·강의실 LAN | `192.168.0.240 git.gamenuri.internal` |

---

## 1. 내부 CA와 서버 인증서 만들기 (devops VM)

CA 비밀키 `ca.key`는 **이 VM에만 두고 절대 배포하지 않는다.** 배포하는 것은 `ca.crt`뿐이다.

```bash
sudo mkdir -p /opt/ca && cd /opt/ca
sudo chown kevin:kevin /opt/ca

# 1) 내부 CA (10년)
openssl genrsa -out ca.key 4096
openssl req -x509 -new -nodes -key ca.key -sha256 -days 3650 \
  -subj "/C=KR/O=gamenuri/CN=gamenuri Internal CA" -out ca.crt

# 2) Gitea 서버 키와 CSR
openssl genrsa -out git.key 4096
openssl req -new -key git.key -subj "/C=KR/O=gamenuri/CN=git.gamenuri.internal" -out git.csr

# 3) SAN 확장 파일
cat > git.ext <<'EXT'
authorityKeyIdentifier=keyid,issuer
basicConstraints=CA:FALSE
keyUsage=digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:git.gamenuri.internal,IP:192.168.56.10,IP:192.168.0.240,IP:127.0.0.1
EXT

# 4) CA로 서명 (2년)
openssl x509 -req -in git.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
  -out git.crt -days 730 -sha256 -extfile git.ext

# 5) 확인
openssl verify -CAfile ca.crt git.crt
openssl x509 -in git.crt -noout -subject -ext subjectAltName
chmod 600 ca.key git.key
```
**확인**: `git.crt: OK`, SAN에 이름 1개와 IP 3개가 보인다.

> Harbor 인증서는 별도의 자체 서명이다. 아직 이 CA로 다시 서명하지 않았다 (부록 B).

## 2. Gitea 디렉터리와 compose (devops VM)

```bash
# 1) 디렉터리와 인증서 복사 (Gitea 컨테이너 사용자 uid 1000이 읽을 수 있게)
id -u                                   # 1000 인지 확인
sudo mkdir -p /opt/gitea/{certs,data,postgres}
sudo cp /opt/ca/git.crt /opt/ca/git.key /opt/gitea/certs/
sudo chown -R 1000:1000 /opt/gitea/certs /opt/gitea/data
sudo chmod 600 /opt/gitea/certs/git.key
sudo chown kevin:kevin /opt/gitea       # 빠뜨리면 .env 를 못 만든다 (12장)
cd /opt/gitea

# 2) DB 비밀번호 (자동 생성, 사람이 입력할 일 없음)
cat > .env <<ENVFILE
POSTGRES_PASSWORD=$(openssl rand -base64 24 | tr -d '/+=')
ENVFILE
chmod 600 .env
```

`/opt/gitea/docker-compose.yml`:
```yaml
services:
  db:
    image: postgres:16
    container_name: gitea-db
    restart: unless-stopped
    environment:
      POSTGRES_USER: gitea
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
      POSTGRES_DB: gitea
    volumes:
      - ./postgres:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U gitea"]
      interval: 10s
      retries: 5

  gitea:
    image: gitea/gitea:1.22
    container_name: gitea
    restart: unless-stopped
    depends_on:
      db:
        condition: service_healthy
    environment:
      USER_UID: "1000"
      USER_GID: "1000"
      GITEA__database__DB_TYPE: postgres
      GITEA__database__HOST: db:5432
      GITEA__database__NAME: gitea
      GITEA__database__USER: gitea
      GITEA__database__PASSWD: ${POSTGRES_PASSWORD}
      GITEA__server__DOMAIN: git.gamenuri.internal
      GITEA__server__PROTOCOL: https
      GITEA__server__HTTP_PORT: "3000"
      GITEA__server__ROOT_URL: https://git.gamenuri.internal:3000/
      GITEA__server__CERT_FILE: /certs/git.crt
      GITEA__server__KEY_FILE: /certs/git.key
      GITEA__server__SSH_DOMAIN: git.gamenuri.internal
      GITEA__server__SSH_PORT: "2222"
      GITEA__server__SSH_LISTEN_PORT: "22"
      GITEA__service__DISABLE_REGISTRATION: "true"
      GITEA__security__INSTALL_LOCK: "true"
    volumes:
      - ./data:/data
      - ./certs:/certs:ro
    ports:
      - "3000:3000"
      - "2222:22"
```
- 웹을 Harbor처럼 8443이 아니라 **3000**에 둔 것은 최종 설계도가 그렇게 되어 있기 때문이다.
- `INSTALL_LOCK=true`로 첫 설치 화면을 건너뛴다. 이 값이 없으면 누구나 설치 화면에서 관리자를 만들 수 있다. (실제로는 처음 기동한 뒤 `sed`로 이 줄을 추가해 다시 `up -d` 했다. 처음부터 넣어도 결과는 같다.)
- 레포의 `devops/docker-compose.yml`에는 act_runner(0.2.11)도 있다. 그건 내일 붙인다 (13장).

## 3. 기동과 확인

```bash
# VM 자신이 이름을 알게
grep -q git.gamenuri.internal /etc/hosts || echo "127.0.0.1 git.gamenuri.internal" | sudo tee -a /etc/hosts

docker compose up -d
docker compose ps
free -h
curl --cacert /opt/ca/ca.crt -sS -o /dev/null -w "%{http_code}\n" https://git.gamenuri.internal:3000/
```
**확인**: 컨테이너 2개 `Up`(db는 `healthy`), `curl`이 `200`. 이 VM은 메모리 7.3 GiB 중 5.9 GiB가 남았다 (Harbor와 함께 돌고 있는 상태).

재부팅 자동 기동은 `restart: unless-stopped`와 Docker 서비스 enable에 맡긴다 (Harbor처럼 별도 systemd 단위는 만들지 않았다). 재부팅 시험은 아직 안 했다 (11장, 13장).

## 4. 관리자 계정 (CLI)

웹 설치 화면을 쓰지 않으므로 관리자는 CLI로 만든다. 비밀번호는 화면에 보이지 않게 입력하고 채팅·레포에 남기지 않는다.
```bash
read -rsp "관리자 비밀번호: " GPW; echo
docker exec -u git gitea gitea admin user create \
  --admin --username gitadmin --email hahnyechan@gmail.com \
  --password "$GPW" --must-change-password=false
unset GPW
```
**확인**: `New user 'gitadmin' has been successfully created!`. `gitadmin`은 비상 복구용이고 평소에는 개인 계정을 쓴다.

## 5. 한예찬 PC(Windows)에서 접속 — **관리자 권한**

1. WinSCP로 `kevin@192.168.0.240:/opt/ca/ca.crt` 를 PC로 받는다 (`ca.key`는 받지 않는다).
2. 인증서 신뢰 등록 (클릭): `ca.crt` 더블클릭 → **인증서 설치** → **로컬 컴퓨터** → **모든 인증서를 다음 저장소에 저장 → 신뢰할 수 있는 루트 인증 기관** → 마침 → 보안 경고 **예**.
   - PowerShell로 하면: `Import-Certificate -FilePath "<경로>\ca.crt" -CertStoreLocation Cert:\LocalMachine\Root`
3. hosts: 관리자 권한 메모장으로 `C:\Windows\System32\drivers\etc\hosts`를 열어 `192.168.0.240 git.gamenuri.internal` 추가.
4. 브라우저를 완전히 껐다 켜고 `https://git.gamenuri.internal:3000` 접속.

**확인**: 경고 없이 열리고 `gitadmin`으로 로그인되면 대시보드(Gitea 1.22.6)가 보인다.

## 6. 팀원 계정 · 조직 · 팀 · 레포 · main 보호

### 6-1. 팀원 계정
Harbor에서 쓴 아이디와 같게 만들고, 이메일은 임시 주소(`아이디@gamenuri.internal`, 알림 메일을 쓰지 않으므로 실제 주소가 아니어도 된다). 임시 비밀번호는 자동 생성하고 첫 로그인 때 바꾸게 한다.
```bash
cd /opt/gitea
install -m 600 /dev/null /opt/gitea/initial-passwords.txt
for u in junyoung hahnka namguk skxorud; do
  docker exec -u git gitea gitea admin user create --username $u \
    --email $u@gamenuri.internal --random-password --must-change-password=true
done | tee /opt/gitea/initial-passwords.txt
```
임시 비밀번호는 팀원에게 **각자 따로(개인 메시지)** 전달하고, 전달한 뒤 파일을 지운다: `shred -u /opt/gitea/initial-passwords.txt`

### 6-2. 조직, 팀, 레포 마이그레이션, main 보호 (API)
```bash
ORG=gamenuri
REPO=docker-project
SRC=https://github.com/gg-uks/Dokcer_Project
API=https://git.gamenuri.internal:3000/api/v1
CA=/opt/ca/ca.crt

read -rsp "gitadmin 비밀번호: " GPW; echo
c() { curl --cacert $CA -sS -u "gitadmin:$GPW" -H 'Content-Type: application/json' "$@"; }

# 조직
c -X POST $API/orgs -d "{\"username\":\"$ORG\",\"visibility\":\"private\"}" -o /dev/null -w "org %{http_code}\n"

# 개발자 팀(쓰기 권한): junyoung, namguk, skxorud
TID=$(c -X POST $API/orgs/$ORG/teams -d '{"name":"developers","permission":"write","includes_all_repositories":true,"can_create_org_repo":false,"units":["repo.code","repo.issues","repo.pulls","repo.releases","repo.wiki","repo.actions"]}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
echo "developers team id: $TID"
for u in junyoung namguk skxorud; do c -X PUT $API/teams/$TID/members/$u -o /dev/null -w "$u %{http_code}\n"; done

# 조직 소유자: hahnka(CI/CD). 조직을 만든 gitadmin 도 Owners 에 남는다
OWN=$(c "$API/orgs/$ORG/teams/search?q=Owners" | python3 -c 'import sys,json;print([t["id"] for t in json.load(sys.stdin)["data"] if t["name"]=="Owners"][0])')
echo "owners team id: $OWN"
for u in hahnka; do c -X PUT $API/teams/$OWN/members/$u -o /dev/null -w "$u %{http_code}\n"; done

# 레포 가져오기 (코드·브랜치·커밋 기록만)
c -X POST $API/repos/migrate -d "{\"clone_addr\":\"$SRC\",\"service\":\"github\",\"repo_owner\":\"$ORG\",\"repo_name\":\"$REPO\",\"private\":true,\"mirror\":false}" -o /dev/null -w "migrate %{http_code}\n"

# main 보호 (직접 push 금지, 리뷰 1명)
c -X POST $API/repos/$ORG/$REPO/branch_protections -d '{"branch_name":"main","enable_push":false,"required_approvals":1,"dismiss_stale_approvals":true}' -o /dev/null -w "protect %{http_code}\n"
unset GPW
```
**기대 결과** (12/8 실제 값에서 `namguk` 줄만 12/14 변경에 맞춰 옮겨 적음. 이 순서로 다시 실행해 보지는 않음): `org 201`, `developers team id: 2`, `junyoung 204`, `namguk 204`, `skxorud 204`, `owners team id: 1`, `hahnka 204`, `migrate 201`, `protect 201`. 한 번만 실행한다 (두 번째는 `422 이미 있음`).

**누가 어떤 권한인가**
| 아이디 | 역할 | 이유 |
|---|---|---|
| `hahnka` (한예찬) | 조직 소유자 | CI/CD 담당. Actions secrets(Harbor 계정, 배포 SSH 키), 러너 관리 |
| `namguk` | developers (쓰기) | 보안 담당. 12/8에는 조직 소유자였고 12/14에 변경. 설정 · Actions secrets 변경은 `hahnka`에게 요청 |
| `junyoung` (팀장) | developers (쓰기) | 코드 push·PR·리뷰. 소유자는 "설정을 만질 사람"이지 직급이 아니라서 최소 권한으로 둠 |
| `skxorud` | developers (쓰기) | 위와 같음 |

소유자 권한이 필요해지면 웹의 조직 → 팀에서 옮긴다. `gitadmin`은 항상 비상용 관리자다.

**마이그레이션으로 따라오는 것·안 오는 것**
- 따라옴: 파일과 폴더 구조 전부, 모든 브랜치, 커밋 기록, `.gitea/workflows/deploy.yml`, `.github/workflows/ci.yml`.
- 안 옴: 이슈·PR·라벨·마일스톤·위키(토큰이 필요, 현재는 코드만), GitHub Actions secrets, GitHub 쪽 브랜치 보호 규칙.
- 이슈·PR까지 필요하면 GitHub 개인 토큰(`repo` 읽기)을 만들고 Gitea 웹 "새 마이그레이션"에서 토큰과 이슈·PR 항목을 체크한다. 이미 만든 레포를 지우고 다시 해야 한다.

### 6-3. 확인
웹 `https://git.gamenuri.internal:3000/gamenuri/docker-project`: 459 커밋, 7 브랜치, 22 MiB, 비공개, 최신 커밋 `cbfcb75`(마이그레이션 당시), `.gitea/workflows` 폴더가 보인다.

## 7. 팀원 PC(강의실 LAN)에서 접속 — 12/8 배포 완료

팀원 PC는 강의실 LAN이므로 devops의 브리지 주소 `192.168.0.240`으로 붙는다.

1. 인증서 전달: `ca.crt` 파일을 직접 전달 (`scp kevin@192.168.0.240:/opt/ca/ca.crt .` 도 가능). **`ca.key`는 절대 전달하지 않는다.**
2. Windows: `ca.crt` 더블클릭 → **인증서 설치** → **로컬 컴퓨터** → **신뢰할 수 있는 루트 인증 기관**. (이미 Harbor 인증서를 등록했어도 이건 별개로 한 번 더.)
3. hosts(관리자 권한 메모장으로 `C:\Windows\System32\drivers\etc\hosts`): `192.168.0.240 git.gamenuri.internal`
4. 브라우저 재시작 → `https://git.gamenuri.internal:3000` 경고 없음 → 임시 비밀번호로 로그인 → **새 비밀번호로 변경**.
5. 코드 받기:
   ```bash
   git clone https://git.gamenuri.internal:3000/gamenuri/docker-project.git
   ```
   아이디·비밀번호는 Gitea 로그인 정보. `SSL certificate problem`이면 2번을 확인하고, 그래도 안 되면 `git config --global http.sslBackend schannel`.

규칙: `main`에는 직접 push할 수 없다. 브랜치 → PR → 리뷰 1명 승인 → merge (CLAUDE.md 7장과 같다).

## 8. 로컬 저장소를 Gitea로 옮기기 (이미 GitHub를 clone한 PC)

```bash
git remote rename origin github            # 필요 없으면 나중에 git remote remove github
git remote add origin https://git.gamenuri.internal:3000/gamenuri/docker-project.git
git fetch origin
git branch -u origin/main main             # 로컬 브랜치가 Gitea를 따라가게
```
- 한예찬 PC의 VS Code 로컬 저장소는 12/8에 이렇게 전환했다 (origin = Gitea, GitHub는 `github`로 남김).
- 이후 `git pull`·`git push`는 Gitea로 간다. 두 곳에 동시에 push하지 않는다.

## 9. Linux 서버·노드(Docker 호스트, runner)가 Gitea를 믿게 하기

```bash
scp kevin@192.168.0.240:/opt/ca/ca.crt .
echo '192.168.0.240 git.gamenuri.internal' | sudo tee -a /etc/hosts
sudo cp ca.crt /usr/local/share/ca-certificates/gamenuri-ca.crt
sudo update-ca-certificates               # Rocky/RHEL: /etc/pki/ca-trust/source/anchors/ 에 복사 후 sudo update-ca-trust extract
sudo systemctl restart docker             # Docker 29 는 OS 신뢰 목록을 시작할 때 읽는다
curl -sS -o /dev/null -w "%{http_code}\n" https://git.gamenuri.internal:3000/     # 200
```
- runner(act_runner) **컨테이너**는 호스트 목록을 쓰지 않으므로 `ca.crt`를 마운트하고 `extra_hosts`로 `git.gamenuri.internal:192.168.0.240`을 줘야 한다 (13장).
- Harbor(`harbor.gamenuri.internal:8443`)는 아직 자체 서명 인증서라서 Harbor용 `harbor.crt`도 따로 신뢰해야 한다 (Harbor 워크북 12장).

## 10. 레포 설정 정리 (PR 1, 12/8 머지)

마이그레이션한 레포는 옛 설계 값(`git.gamenuri.store`, `registry.gamenuri.store`, 10.0.x)이 섞여 있어서, 실제 구축 값에 맞춘 PR을 먼저 올려 `main`에 머지했다 (머지 커밋 `857d0fc`).

| 항목 | 옛 값 (레포 설정) | 실제 (이 워크북·Harbor 워크북) |
|---|---|---|
| Gitea 주소 | `git.gamenuri.store:3000` | `git.gamenuri.internal:3000` |
| Harbor 주소 | `registry.gamenuri.store` (443) | `harbor.gamenuri.internal:8443` |
| CI 계정 | `robot$ci` | `robot$gamenuri+ci` |
| CI 비밀번호 Secret 이름 | `HARBOR_TOKEN` | `HARBOR_PASSWORD` (Harbor 워크북·push/pull 지침과 같게 통일) |
| devops IP | `10.0.2.20` | `192.168.56.10` / `192.168.0.240` |

- `deploy.yml`의 deploy 잡은 runner가 없는 동안 `if: false`로 꺼 두었다. runner를 붙이는 날(13장) 다시 켠다.
- 최종 설계의 대역은 192.168.x(PC-A 192.168.56.0/25, PC-B 192.168.56.128/25, LAN 192.168.0.240~249)이고 Swarm overlay 풀은 10.11.0.0/16이다. 10.0.x는 옛 구성이다.

## 11. 최종 체크리스트
- [x] `/opt/ca`에서 `openssl verify -CAfile ca.crt git.crt` → `git.crt: OK`, SAN 4개
- [x] `docker compose ps` → gitea·gitea-db `Up`, `curl --cacert /opt/ca/ca.crt https://git.gamenuri.internal:3000/` → 200
- [x] Windows 브라우저 경고 없이 접속, `gitadmin` 로그인
- [x] 조직 `gamenuri`, 팀원 4명, Owners `hahnka`·`gitadmin` · developers 3명
- [x] 레포 `gamenuri/docker-project`: 459 커밋, 7 브랜치, `.gitea/workflows/deploy.yml`
- [x] `main` 보호 (PR 필수, 리뷰 1명)
- [x] 팀원에게 `ca.crt`·hosts·임시 비밀번호 전달 완료
- [x] 레포 설정 정리 PR 머지 (`857d0fc`)
- [ ] 재부팅 후 두 컨테이너가 자동으로 올라오는지 확인
- [ ] SSH(2222) 키 등록과 `git clone ssh://git@git.gamenuri.internal:2222/gamenuri/docker-project.git`
- [ ] 임시 비밀번호 파일 삭제 (`/opt/gitea/initial-passwords.txt`)
- [ ] 백업 대상 기록: `/opt/gitea/data`, `/opt/gitea/postgres`(또는 `pg_dump`), `/opt/gitea/.env`, `/opt/ca` (CA 키는 별도 안전한 곳에)

## 12. 막힐 때 (우리가 실제로 겪은 것 + 예상되는 것)

| 증상 | 원인 | 조치 |
|---|---|---|
| `.env: Permission denied` (실제) | `/opt/gitea`를 `sudo mkdir`로 만들어 root 소유 | `sudo chown kevin:kevin /opt/gitea` |
| 브라우저 `NET::ERR_CERT_AUTHORITY_INVALID` | `ca.crt`를 신뢰 저장소에 안 넣음, 또는 "자동 선택"으로 넣음 | **신뢰할 수 있는 루트 인증 기관**을 직접 선택. 브라우저 완전 재시작 |
| `This site can't be reached` | hosts에 이름이 없음, 또는 옛 주소 `192.168.56.10`이 남아 있음 | `192.168.0.240`으로 바꾼다 |
| `x509: certificate is valid for ..., not ...` | SAN에 없는 이름·IP로 접속 | 부록 A로 재발급 |
| git push가 거부됨 | `main` 보호 (정상) | 브랜치로 PR |
| Gitea 첫 화면이 설치 화면 | `INSTALL_LOCK`을 안 줌 | `docker-compose.yml`에 추가 후 `docker compose up -d` |
| 마이그레이션 `422` | 이미 있는 이름 | 레포 삭제 후 다시, 또는 다른 이름 |
| Windows `액세스가 거부되었습니다` | PowerShell·메모장을 관리자 권한으로 안 엶 | 관리자 권한으로 실행 |

---

## 13. 남은 일 (12/8 기준, 12/14 갱신)

**내일(수): act_runner와 CI 연결**
- [x] runner 등록 토큰: Gitea 조직 `gamenuri` → 설정 → Actions → Runners (조직 단위 권장). 토큰은 `.env`에만 둔다.
- [x] (실제로는 compose 가 아니라 VM 의 systemd 서비스로 설치 → [`WORKBOOK-cicd-구축.md`](WORKBOOK-cicd-구축.md) 3장) `devops/docker-compose.yml`의 runner 설정: `GITEA_INSTANCE_URL=https://git.gamenuri.internal:3000`, `extra_hosts`에 `git.gamenuri.internal`·`harbor.gamenuri.internal`을 `192.168.0.240`으로, **내부 CA와 Harbor 인증서 마운트**.
- [ ] (`HARBOR_*` 는 동작 확인, `DEPLOY_SSH_KEY` 는 미확인) 저장소(또는 조직) Secrets: `HARBOR_USER`(`robot$gamenuri+ci`), `HARBOR_PASSWORD`, `DEPLOY_SSH_KEY`.
- [x] `deploy.yml` 다시 활성화: runner 등록 뒤 Actions 화면 → `deploy.yml` → `···` 메뉴에서 켠다 (12/8, runner가 없어 실행이 대기·실패 표시로 쌓여 비활성화해 둠).
- [ ] (배포 job 은 아직 꺼 둠 → [`WORKBOOK-cicd-구축.md`](WORKBOOK-cicd-구축.md) 6장) `deploy.yml`의 `if: false` 해제 → PR 잡만 먼저 시험 → main push 잡.
- [ ] 로봇 계정은 12/28에 만료되므로 그 전에 갱신 일정 확인.

**레포에 남은 옛 값** (PR 1에서 못 고친 것)
- [ ] `deploy/.env.example`의 `registry.gamenuri.store`
- [ ] `gateway.sh`, `prometheus.yml`의 `10.0.2.20`, Harbor `443`

**인프라**
- [ ] Harbor 인증서를 내부 CA로 재서명·교체 (부록 B). 그 뒤 옛 Harbor 인증서는 팀원 PC에서 지워도 된다.
- [ ] 이슈·PR·위키 마이그레이션이 필요한지 정하기 (필요하면 토큰으로 레포를 다시 가져와야 함).
- [ ] 재부팅·백업·SSH 확인 (11장).

---

## 14. GitHub 푸시 미러 (12/15)

코드(브랜치 · 태그 · 커밋)의 바깥 사본. 절차와 복구 방법은 [`infra/backup/README.md`](../../../infra/backup/README.md) 4.5장 "Gitea → GitHub 푸시 미러".

| 항목 | 값 |
|---|---|
| 대상 | GitHub `HahnKa/gamenuri-mirror` — **Private · 빈 저장소로 생성 · Actions 끔(Disable actions)** · 해시 SHA-1 (Gitea 와 같아야 함) |
| 토큰 | fine-grained `gitea-push-mirror` · 이 저장소만 · Contents + **Workflows** Read and write · **만료 2027-01-14 (30일)** — 만료되면 미러가 조용히 멈춘다 |
| Gitea 설정 | `gamenuri/docker-project` → 설정 → 미러 설정 → 푸시 미러. 사용자 `HahnKa` · 비밀번호 = 토큰 · **Sync when commits are pushed** · 간격 `1h0m0s` |
| 첫 동기화 | 2026-12-15 18:53 KST, 오류 없음. Gitea 브랜치 48 · 태그 19 가 GitHub 에 보임 |

- GitHub 의 Import repository 는 쓰지 않는다: GitHub 가 내부망 Gitea 에 접속할 수 없고, 한 번 복사로 끝난다. 푸시 미러는 Gitea → GitHub 방향이라 빈 저장소만 있으면 된다.
- 원래 저장소 `gg-uks/Dokcer_Project` 로 미러하지 않는다: `--mirror` 가 그쪽에만 있는 브랜치를 지운다.
- GitHub 쪽에 직접 push 하지 않는다 (다음 미러 때 지워진다). **미러는 백업이 아니다** — Gitea 에서 지운 브랜치는 GitHub 에서도 지워진다. 이슈 · PR · Secrets 는 가지 않는다 → `gitea dump`.
- 확인: Gitea 미러 화면의 Last update · 오류 (또는 API `GET /repos/gamenuri/docker-project/push_mirrors` 의 `last_update` · `last_error`).
- [ ] 토큰 만료(2027-01-14) 전에 새 토큰으로 바꾸기 — 미러 줄 삭제 후 같은 설정으로 다시 추가

---

## 부록 A. 서버 인증서가 바뀌어야 할 때 (이름·IP 변경, 2028-12 만료)

CA는 그대로 두고 서버 인증서만 다시 만들면 팀원 PC 쪽은 바꿀 것이 없다.
```bash
cd /opt/ca
# git.ext 의 subjectAltName 을 고친 뒤
openssl req -new -key git.key -subj "/C=KR/O=gamenuri/CN=git.gamenuri.internal" -out git.csr
openssl x509 -req -in git.csr -CA ca.crt -CAkey ca.key -CAcreateserial -out git.crt -days 730 -sha256 -extfile git.ext
openssl verify -CAfile ca.crt git.crt
sudo cp git.crt /opt/gitea/certs/ && sudo chown 1000:1000 /opt/gitea/certs/git.crt
cd /opt/gitea && docker compose restart gitea
curl --cacert /opt/ca/ca.crt -sS -o /dev/null -w "%{http_code}\n" https://git.gamenuri.internal:3000/
```
`ca.crt` 자체가 만료되거나 `ca.key`가 유출되면 CA부터 새로 만들고 모든 PC에 새 `ca.crt`를 다시 배포해야 한다.

## 부록 B. Harbor를 같은 CA로 다시 서명 (계획, 아직 안 함)

1. `/opt/ca`에서 Harbor용 `harbor.csr`·`harbor.ext`(SAN `harbor.gamenuri.internal`, `192.168.56.10`, `192.168.0.240`, `127.0.0.1`)를 만들어 `ca.key`로 서명한다.
2. `/opt/harbor/cert`의 옛 파일은 `cert.bak-<날짜>`로 보관하고 새 `harbor.crt`·`harbor.key`를 넣는다.
3. Harbor 워크북 부록 A 순서로 `docker compose down` → `./prepare --with-trivy` → `/etc/docker/certs.d/harbor.gamenuri.internal:8443/ca.crt`를 `ca.crt`로 교체 → `systemctl restart docker` → `docker compose up -d`.
4. 팀원 PC는 이미 `ca.crt`를 등록했으므로 Harbor 쪽 추가 작업이 없다 (옛 `harbor.crt`는 지워도 된다).
