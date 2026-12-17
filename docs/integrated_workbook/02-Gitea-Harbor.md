# 2. Gitea · Harbor (담당: 한예찬)

## 0. 이 워크북으로 만드는 것

devops VM(.240) 한 대에 **코드 저장소(Gitea)** 와 **이미지 저장소(Harbor)** 를 올린다. 둘 다 Swarm 밖에 둔다.

| 항목 | Harbor | Gitea |
|---|---|---|
| 버전 | v2.15.5 (오프라인 설치, Trivy 포함) | 1.22.6 + PostgreSQL 16 (`docker compose` 한 벌) |
| 주소 | `https://harbor.gamenuri.internal:8443` | `https://git.gamenuri.internal:3000` · SSH `2222` |
| 데이터 | `/data/harbor` | `/opt/gitea/{data,postgres}` |
| 인증서 | 자체 서명 (10년) | **내부 CA**(`/opt/ca`, 10년)가 서명한 서버 인증서 (2년) |
| 조직 · 프로젝트 | 프로젝트 `gamenuri` (비공개 · push 때 자동 스캔) | 조직 `gamenuri` (비공개), 레포 `gamenuri/docker-project` |
| 계정 | 로봇 `robot$gamenuri+ci`(push · pull) · `robot$gamenuri+deploy`(pull 전용) | 관리자 `gitadmin`(비상용), 팀원 4명 |

**왜 이렇게 했나**
| 원래 설계 | 실제 | 이유 |
|---|---|---|
| `git.gamenuri.store` · Let's Encrypt | `*.gamenuri.internal` · 내부 CA | 공인 DNS 레코드 · 90일 갱신이 필요 없고, 팀원 PC 에는 `ca.crt` 하나만 배포하면 된다 |
| Harbor 443 | **8443** | Swarm 에서 서비스가 443 을 열면 ingress 가 모든 노드의 443 을 잡는다 → 입구(HAProxy)와 부딪히지 않게 |
| named volume | 바인드 폴더 | 백업 경로가 눈에 보인다 |

## 1. 네트워크 · Docker (devops)

1) VirtualBox 어댑터 1 = 브리지, `nmcli` 로 `192.168.0.240/24`, gw `192.168.0.1`
```
kevin@devops:~$ sudo nmcli con mod "<연결 이름>" ipv4.method manual \
    ipv4.addresses 192.168.0.240/24 ipv4.gateway 192.168.0.1 ipv4.dns "8.8.8.8 1.1.1.1"
kevin@devops:~$ sudo nmcli con up "<연결 이름>"
<- Desktop 설치본은 NetworkManager 가 관리한다. netplan 파일을 직접 고치지 않는다
```
2) Docker 는 공식 apt 저장소로 설치. Docker 29 는 이미지 저장소가 **containerd** 라서 인증서를 바꾸면 Docker 를 재시작해야 한다.

## 2. Harbor 설치

### 2-1) 인증서
```
kevin@devops:/opt/harbor/cert$ sudo openssl req -x509 -nodes -days 3650 -newkey rsa:4096 \
    -keyout harbor.key -out harbor.crt -config harbor-san.cnf -extensions req_ext
kevin@devops:/opt/harbor/cert$ sudo chmod 600 harbor.key
kevin@devops:/opt/harbor/cert$ sudo openssl x509 -in harbor.crt -noout -ext subjectAltName
> DNS:harbor.gamenuri.internal, IP Address:192.168.0.240, IP Address:127.0.0.1 …
<- SAN 에 없는 이름 · IP 로 접속하면 x509 오류가 난다
```

### 2-2) 설치 (약 700MB, 5 ~ 10분)
```
kevin@devops:/opt/harbor$ sudo tar xzf harbor-offline-installer-v2.15.5.tgz
kevin@devops:/opt/harbor/harbor$ sudo cp harbor.yml.tmpl harbor.yml
# hostname · http 8080 · https 8443 · 인증서 경로 · 처음 admin 비밀번호 · data_volume 만 바꾼다
kevin@devops:/opt/harbor/harbor$ sudo chmod 600 harbor.yml
kevin@devops:/opt/harbor/harbor$ sudo ./install.sh --with-trivy
kevin@devops:/opt/harbor/harbor$ sudo docker compose ps
<- 컨테이너 10개가 모두 Up (healthy)
```
v2.10 은 지원이 끝나 v2.15 최신 패치를 썼다.

### 2-3) 이 VM 이 Harbor 를 믿게 하기
```
kevin@devops:~$ sudo mkdir -p /etc/docker/certs.d/harbor.gamenuri.internal:8443
kevin@devops:~$ sudo cp /opt/harbor/cert/harbor.crt /etc/docker/certs.d/harbor.gamenuri.internal:8443/ca.crt
kevin@devops:~$ sudo cp /opt/harbor/cert/harbor.crt /usr/local/share/ca-certificates/harbor.gamenuri.internal.crt
kevin@devops:~$ sudo update-ca-certificates && sudo systemctl restart docker
<- Docker 29(containerd)는 push 토큰 요청에 OS 신뢰 목록을 쓰고, 시작할 때만 읽는다. 재시작을 빼면 login 은 되는데 push 가 x509 로 실패한다
kevin@devops:/opt/harbor/harbor$ sudo docker compose up -d
<- Docker 재시작 뒤 harbor-log 만 뜨고 나머지가 멈출 수 있다 → 한 번 더 올린다
kevin@devops:~$ curl https://harbor.gamenuri.internal:8443/api/v2.0/ping
> Pong
```

### 2-4) 재부팅 자동 기동
재부팅하면 다른 컨테이너가 harbor-log(syslog)보다 먼저 뜨려다 멈춘다. Docker 가 뜬 뒤 10초 기다렸다가 `docker compose up -d` 를 한 번 더 도는 oneshot 서비스 `/etc/systemd/system/harbor.service` 를 `enable` 한다.

### 2-5) 웹 정리 · 로봇 계정
1) admin 비밀번호 변경 → 기본 공개 프로젝트 `library` 삭제
2) 새 프로젝트 `gamenuri` (비공개) → 구성 → **푸시 시 자동 스캔**
3) 로봇 계정 2개: `ci`(Push · Pull) · `deploy`(Pull). **시크릿은 한 번만 보인다** → 바로 비밀번호 관리자에. 셸에서는 `'robot$gamenuri+ci'` 처럼 작은따옴표
4) 사람 계정: `hahnka` · `namguk` = 프로젝트 관리자, `junyoung` · `skxorud` = 개발자

### 2-6) 권한 확인
```
kevin@devops:~$ docker login harbor.gamenuri.internal:8443 -u 'robot$gamenuri+ci' --password-stdin
kevin@devops:~$ docker push harbor.gamenuri.internal:8443/gamenuri/hello:smoke
<- ci 는 push 성공
kevin@devops:~$ docker push harbor.gamenuri.internal:8443/gamenuri/hello:deny-test     # deploy 로봇으로
> unauthorized … action: push
<- deploy 는 막혀야 정상. 이미 있는 태그로 시험하면 쓸 게 없어 성공처럼 보인다 → 반드시 새 태그로
```

## 3. Gitea 설치

### 3-1) 내부 CA · 서버 인증서
```
kevin@devops:/opt/ca$ openssl genrsa -out ca.key 4096
kevin@devops:/opt/ca$ openssl req -x509 -new -nodes -key ca.key -sha256 -days 3650 \
    -subj "/C=KR/O=gamenuri/CN=gamenuri Internal CA" -out ca.crt
# git.key · git.csr 를 만들고 SAN(git.gamenuri.internal, 192.168.0.240, 127.0.0.1)으로 서명 (2년)
kevin@devops:/opt/ca$ openssl verify -CAfile ca.crt git.crt
> git.crt: OK
<- ca.key 는 이 VM 밖으로 절대 내보내지 않는다. 배포하는 것은 ca.crt 뿐
```

### 3-2) compose 로 기동
`/opt/gitea/docker-compose.yml` 에 `postgres:16` 과 `gitea/gitea:1.22` 두 서비스. 핵심 설정만:
```
> GITEA__server__PROTOCOL=https · HTTP_PORT=3000 · ROOT_URL=https://git.gamenuri.internal:3000/
> GITEA__service__DISABLE_REGISTRATION=true     <- 계정은 관리자가 만든다
> GITEA__security__INSTALL_LOCK=true            <- 없으면 누구나 설치 화면에서 관리자를 만들 수 있다
```
```
kevin@devops:/opt/gitea$ docker compose up -d
kevin@devops:/opt/gitea$ curl --cacert /opt/ca/ca.crt -sS -o /dev/null -w "%{http_code}\n" https://git.gamenuri.internal:3000/
> 200
```
DB 비밀번호는 `openssl rand` 로 만들어 `/opt/gitea/.env`(600)에만 둔다.

### 3-3) 관리자 · 팀원 · 조직 · 레포
```
# 비밀번호가 화면에 보이지 않게 입력
kevin@devops:~$ read -rsp "관리자 비밀번호: " GPW; echo
kevin@devops:~$ docker exec -u git gitea gitea admin user create --admin --username gitadmin \
    --email <관리자 메일> --password "$GPW" --must-change-password=false; unset GPW
# 팀원 4명: 임시 비밀번호 자동 생성, 첫 로그인 때 변경 강제
kevin@devops:~$ docker exec -u git gitea gitea admin user create --username junyoung \
    --email junyoung@gamenuri.internal --random-password --must-change-password=true
```
API 로 조직 `gamenuri` → 팀 `developers`(쓰기: junyoung · namguk · skxorud) · Owners(hahnka · gitadmin) → GitHub 레포 마이그레이션 (459 커밋 · 브랜치 7) → **main 보호**(직접 push 금지 · 승인 1명 · 오래된 승인 무효화).

| 아이디 | 권한 | 이유 |
|---|---|---|
| hahnka | 조직 소유자 | CI/CD 담당. Actions Secrets · 러너 관리 |
| junyoung (팀장) | 쓰기 | 소유자는 "설정을 만질 사람" 이지 직급이 아니라서 최소 권한 |
| namguk · skxorud | 쓰기 | 설정 변경은 hahnka 에게 요청 |

## 4. 팀원 PC · 서버 연결

```
PS> # ca.crt (Gitea) · harbor.crt (Harbor) 를 "로컬 컴퓨터 → 신뢰할 수 있는 루트 인증 기관" 에 설치
PS> # 관리자 메모장으로 hosts 에: 192.168.0.240 git.gamenuri.internal harbor.gamenuri.internal
PS> git remote rename origin github
PS> git remote add origin https://git.gamenuri.internal:3000/gamenuri/docker-project.git
PS> git fetch origin; git branch -u origin/main main
```
- 브라우저를 완전히 껐다 켜야 인증서가 반영된다.
- Gitea 로그인은 **영문 입력 상태**에서 (한글 상태면 아이디 앞에 보이지 않는 글자가 붙어 `Authentication failed`).
- 12/15 부터 Gitea → GitHub Private 저장소로 **푸시 미러**(push 때 + 1시간마다). 코드의 바깥 사본이다. 미러는 지운 것도 따라가므로 백업은 따로 한다 (11장).

## 5. 최종 체크리스트

- [x] Harbor 10개 healthy · `Pong` (-k 없이) · 재부팅 뒤 자동 기동
- [x] ci push 성공 / deploy pull 성공 · 새 태그 push 거부 / 로그인 없이 pull 거부
- [x] Gitea `200` · 팀원 4명 · 조직 · main 보호
- [x] 팀원 PC 경고 없이 접속, 레포를 Gitea 로 전환
- [ ] 로봇 계정 12/28 만료 — 연장하지 않기로 함. 다시 쓰면 새로 만들고 CI Secrets 교체

## 6. 막힐 때

| 증상 | 원인 | 조치 |
|---|---|---|
| `docker login` 은 되는데 push 에서 `x509: unknown authority` | Docker 29 가 OS 신뢰 목록을 시작 때만 읽음 | `update-ca-certificates` 후 `systemctl restart docker` |
| 재부팅 뒤 `connection refused`, harbor-log 만 떠 있음 | 기동 순서 | `docker compose up -d`, 재발 방지는 2-4 |
| `.env: Permission denied` | `/opt/gitea` 를 sudo 로 만들어 root 소유 | `sudo chown kevin:kevin /opt/gitea` |
| 브라우저 `ERR_CERT_AUTHORITY_INVALID` | "자동 선택" 저장소에 넣음 | **신뢰할 수 있는 루트 인증 기관** 을 직접 선택 |
| hosts 에 옛 주소 `192.168.56.10` | 12/8 당시 설정 | `192.168.0.240` 으로 바꾼다 |

> 더 자세한 원본: [`../한예찬/WORKBOOK-harbor-구축.md`](../workbook/한예찬/WORKBOOK-harbor-구축.md) · [`../한예찬/WORKBOOK-gitea-구축.md`](../workbook/한예찬/WORKBOOK-gitea-구축.md) · [`../한예찬/push-pull-지침.md`](../workbook/한예찬/push-pull-지침.md)
