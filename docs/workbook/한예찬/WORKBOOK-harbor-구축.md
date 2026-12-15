# 겜누리 Harbor 구축 워크북 (devops VM, 2026-12-08 최종 상태 기준)

> 12/8 18:40 갱신: 팀원 PC 접속(15장), 사람 계정과 역할(16장) 추가. 팀원용 사용법은 [`push-pull-지침.md`](push-pull-지침.md).

12/7~12/8에 devops VM에 Harbor를 설치하고 주소를 바꾼 과정을, **처음부터 그대로 따라 하면 같은 결과가 나오도록** 순서대로 정리했다.
실제로는 "10.4.1.10으로 설치 → 12/8 저녁에 주소 변경 → 인증서 재발급" 순서였지만, 여기서는 **최종 주소를 먼저 잡고 인증서를 한 번만 만드는 순서**로 바꿨다. 결과는 같고, 재발급 단계가 빠진다.
주소가 다시 바뀌면 [부록 A](#부록-a-주소가-바뀌었을-때-인증서-재발급)를 따른다.

> 출처: `devops-설치기록-2026-12-08.md`, `harbor/README.md`, `harbor/01~05-*.sh`, `containerization/cicd-build-schedule.md` 12-2절.
> 기록에 명령이 남지 않은 부분(Docker 설치, `harbor.service` 파일 내용, Windows PowerShell 명령)은 기록된 동작과 같게 다시 적었고, 그 자리에 **(재구성)** 이라고 표시했다.

> **접속 주소 (2026-12-14)**: devops VM에는 `192.168.0.240`으로 붙는다. 구축 절차에 남은 `192.168.56.10`(호스트 전용 어댑터 · 인증서 SAN)은 12/8 당시 설정 기록이며, 12/14 확인 때는 응답하지 않았다.

---

## 0. 완성된 모습

| 항목 | 값 |
|---|---|
| VM | `devops` (PC-A의 VirtualBox), Ubuntu 26.04.1, 4 vCPU / 8 GB, 디스크 여유 40 GB 이상 |
| Docker | 29.1.3 + compose 플러그인 (containerd 이미지 저장소) |
| 어댑터 1 `enp0s3` | **브리지**, `192.168.0.240/24`, gw `192.168.0.1`, DNS `8.8.8.8 1.1.1.1` → 강의실 LAN·인터넷·강사님 접속 |
| 어댑터 2 `enp0s8` | **호스트 전용 #1**, `192.168.56.10/25`, 게이트웨이 없음 → PC-A 내부망, Windows에서 SSH |
| Windows 호스트 전용 #1 | `192.168.56.1 / 255.255.255.128`, DHCP 끔 |
| Harbor | v2.15.5 **오프라인** 설치, 설치 폴더 `/opt/harbor/harbor`, 데이터 `/data/harbor`, Trivy 포함 |
| 주소 | `https://harbor.gamenuri.internal:8443` (HTTP 8080 → 8443으로 넘김) |
| 인증서 | `/opt/harbor/cert/harbor.crt` 자체 서명 CA, 10년. SAN = `harbor.gamenuri.internal`, `192.168.56.10`, `192.168.0.240`, `127.0.0.1` |
| 프로젝트 | `gamenuri` (비공개, 기본 `library`는 삭제) |
| 로봇 | `robot$gamenuri+ci` (push·pull, CI용), `robot$gamenuri+deploy` (pull 전용, 배포용), 12/28 만료 |
| 사람 계정 | 자체 가입 → `gamenuri` 멤버. `hahnka`(한예찬)·`namguk`(보안 담당) = 프로젝트 관리자, `junyoung`·`skxorud` = 개발자 |
| VM 사용자 | `kevin` (SSH·scp) |
| 자동 기동 | `/etc/systemd/system/harbor.service` |

**왜 443이 아니라 8443인가**: Swarm에서 서비스가 `443`을 열면 ingress 메시가 모든 노드의 443을 잡는다. Harbor가 443을 쓰고 있으면 나중에 HAProxy·frontend 배포가 실패하므로 처음부터 8443에 둔다.

**어느 주소로 접속하나** (같은 이름, hosts만 다르다)
| 어디서 | hosts에 적을 줄 |
|---|---|
| devops VM 자신, PC-A 내부망 VM, 한예찬 PC(Windows) | `192.168.0.240 harbor.gamenuri.internal` |
| 강의실 LAN (강사님 PC, PC-B 쪽) | `192.168.0.240 harbor.gamenuri.internal` |

---

## 1. VirtualBox 네트워크 (Windows, VM 끈 상태에서)

1. VM이 켜져 있으면 끈다: `sudo shutdown now`
2. VirtualBox → **파일 → 도구 → 네트워크 관리자 → 호스트 전용 네트워크**
   - **#1**을 선택 → 어댑터 탭에서 수동 설정: IPv4 `192.168.56.1`, 마스크 `255.255.255.128`
   - DHCP 서버 탭에서 **서버 사용 해제**
   - 쓰지 않는 #2(옛 `10.4.1.1/24`)가 있으면 삭제
3. devops VM → **설정 → 네트워크**
   - 어댑터 1: **어댑터에 브리지**, 이름은 PC의 실제 유선 랜카드
   - 어댑터 2: **호스트 전용 어댑터**, 이름 `VirtualBox Host-Only Ethernet Adapter` (#1)

> 명령으로 하려면 (재구성, 관리자 PowerShell, VirtualBox 설치 폴더에서):
> ```powershell
> .\VBoxManage.exe hostonlyif ipconfig "VirtualBox Host-Only Ethernet Adapter" --ip 192.168.56.1 --netmask 255.255.255.128
> .\VBoxManage.exe dhcpserver modify --interface="VirtualBox Host-Only Ethernet Adapter" --disable
> ```

## 2. VM 고정 IP (devops VM)

Ubuntu 26.04 데스크톱은 NetworkManager가 네트워크를 관리한다 (`/etc/netplan/90-NM-*.yaml`). **netplan 파일을 직접 고치지 말고 `nmcli`나 GUI로 바꾼다.**

### 2-1. enp0s8 (호스트 전용) — VM 콘솔에서 GUI로
VM 창은 복사·붙여넣기가 안 되므로 이 하나만 GUI로 한다.
**설정 → 네트워크 → enp0s8 톱니 → IPv4 → 수동**: 주소 `192.168.56.10`, 넷마스크 `255.255.255.128`, 게이트웨이 비움 → 적용 → 껐다 켜기.

이제 Windows에서 SSH로 붙는다. 이후는 전부 SSH에서 한다.
```powershell
ssh kevin@192.168.56.10
```

### 2-2. enp0s3 (브리지) — nmcli
```bash
nmcli -t -f NAME,DEVICE con show            # enp0s3 에 붙은 연결 이름 확인 (예: "유선 연결 1")
CON="유선 연결 1"                             # ↑ 에서 본 이름
sudo nmcli con mod "$CON" ipv4.method manual \
  ipv4.addresses 192.168.0.240/24 ipv4.gateway 192.168.0.1 ipv4.dns "8.8.8.8 1.1.1.1"
sudo nmcli con up "$CON"
ip -4 addr show enp0s3
```
**주의**: 브리지로 바꾼 순간 DHCP가 준 주소(우리 때는 `192.168.0.3`)가 secondary로 남을 수 있다. 보이면 지운다.
```bash
sudo ip addr del 192.168.0.3/24 dev enp0s3   # 남은 DHCP 주소가 있을 때만
```

### 2-3. 확인
```bash
ip -4 addr          # enp0s3 192.168.0.240/24, enp0s8 192.168.56.10/25 둘만
ip route            # default via 192.168.0.1 dev enp0s3 하나만
ping -c2 8.8.8.8 && ping -c2 download.docker.com
```
Windows에서 `ping 192.168.56.10` 응답 확인.

## 3. Docker 설치 (devops VM) — (재구성)

기록에는 "Docker 29.1.3 (containerd 이미지 저장소)"만 남아 있다. 공식 apt 저장소 방법:
```bash
sudo apt-get update && sudo apt-get install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
docker --version && docker compose version
```
`apt-get update`에서 코드명(26.04)을 못 찾으면 `curl -fsSL https://get.docker.com | sudo sh`로 설치한다.
Docker 29를 새로 설치하면 이미지 저장소가 기본으로 containerd다 (`docker info | grep -i storage`). 이것 때문에 6-3의 **Docker 재시작이 필요**하다.

## 4. 인증서 만들기 (devops VM) — 워크북 1장

```bash
sudo mkdir -p /opt/harbor/cert && cd /opt/harbor/cert
sudo tee harbor-san.cnf >/dev/null <<'CNF'
[req]
distinguished_name = req_distinguished_name
req_extensions = req_ext
prompt = no

[req_distinguished_name]
C = KR
ST = Seoul
L = Jongro
O = gamenuri
OU = DevOps
CN = harbor.gamenuri.internal

[req_ext]
subjectAltName = @alt_names
basicConstraints = critical, CA:TRUE
keyUsage = critical, digitalSignature, keyEncipherment, keyCertSign
extendedKeyUsage = serverAuth

[alt_names]
DNS.1 = harbor.gamenuri.internal
IP.1 = 192.168.56.10
IP.2 = 192.168.0.240
IP.3 = 127.0.0.1
CNF

sudo openssl req -x509 -nodes -days 3650 -newkey rsa:4096 \
  -keyout harbor.key -out harbor.crt -config harbor-san.cnf -extensions req_ext
sudo chmod 600 harbor.key       # 워크북은 644. 개인키는 root만 읽게 둔다
sudo chmod 644 harbor.crt
sudo openssl x509 -in harbor.crt -noout -subject -enddate -ext subjectAltName
```
**확인**: 마지막 출력에 `DNS:harbor.gamenuri.internal, IP Address:192.168.56.10, IP Address:192.168.0.240, IP Address:127.0.0.1`이 보이고, 만료가 10년 뒤.

## 5. Harbor 설치 (devops VM) — 워크북 2장

### 5-1. 설치 파일 받기 (약 700 MB)
```bash
sudo mkdir -p /opt/harbor /data/harbor && cd /opt/harbor
V=v2.15.5
sudo curl -fL --retry 3 -o harbor-offline-installer-$V.tgz \
  https://github.com/goharbor/harbor/releases/download/$V/harbor-offline-installer-$V.tgz
sudo tar xzf harbor-offline-installer-$V.tgz      # → /opt/harbor/harbor
cd /opt/harbor/harbor
sudo cp harbor.yml.tmpl harbor.yml
```
워크북은 v2.10.0이지만 2025-04에 지원이 끝나서 2.15 최신 패치(v2.15.5)를 썼다.

### 5-2. harbor.yml 고치기
`sudo vi harbor.yml`에서 아래 7곳만 바꾼다.
```yaml
hostname: harbor.gamenuri.internal

http:
  port: 8080

https:
  port: 8443
  certificate: /opt/harbor/cert/harbor.crt
  private_key: /opt/harbor/cert/harbor.key

harbor_admin_password: <처음 admin 비밀번호>   # 로그인 후 UI에서 바꾼다

data_volume: /data/harbor
```
```bash
sudo chmod 600 harbor.yml     # admin 비밀번호가 들어 있다
sudo grep -nE '^hostname:|^\s+port:|certificate:|private_key:|^data_volume:' harbor.yml
```

### 5-3. 설치
```bash
sudo ./install.sh --with-trivy      # prepare --with-trivy 까지 같이 한다. 5~10분
sudo docker compose ps --format 'table {{.Name}}\t{{.Status}}'
```
**확인**: 컨테이너 10개가 모두 `Up (healthy)` (harbor-log, registry, registryctl, harbor-db, redis, harbor-portal, harbor-core, harbor-jobservice, nginx, trivy-adapter).

## 6. 이 VM이 Harbor를 믿게 하기 — 워크북 3장

```bash
# 1) 이름 → 주소
echo '192.168.0.240 harbor.gamenuri.internal' | sudo tee -a /etc/hosts

# 2) Docker 신뢰: 폴더 이름 = docker login 주소 그대로 (:8443 까지). 워크북의 cert.d 는 오타
sudo mkdir -p /etc/docker/certs.d/harbor.gamenuri.internal:8443
sudo cp /opt/harbor/cert/harbor.crt /etc/docker/certs.d/harbor.gamenuri.internal:8443/ca.crt

# 3) OS 신뢰 (워크북에 없음. 복사만 하면 반영되지 않는다)
sudo cp /opt/harbor/cert/harbor.crt /usr/local/share/ca-certificates/harbor.gamenuri.internal.crt
sudo update-ca-certificates

# 4) Docker 재시작 (Docker 29 containerd 저장소는 push 토큰 요청에 OS 신뢰 목록을 쓰고, 시작할 때만 읽는다)
sudo systemctl restart docker

# 5) Docker 재시작 뒤 harbor-log 만 뜨고 나머지가 멈출 수 있다 → 한 번 더 올린다
cd /opt/harbor/harbor && sudo docker compose up -d
sudo docker compose ps --format 'table {{.Name}}\t{{.Status}}'

# 6) 확인 (-k 없이)
curl https://harbor.gamenuri.internal:8443/api/v2.0/ping     # → Pong
```

## 7. 재부팅 자동 기동: harbor.service

Harbor 컨테이너는 `restart: always`지만, 재부팅하면 다른 컨테이너가 harbor-log(syslog)보다 먼저 뜨려다 멈춰서 **harbor-log만 뜬 채 `connection refused`** 가 된다. Docker가 뜬 뒤 `docker compose up -d`를 한 번 더 돌리는 서비스를 등록한다. (파일 내용은 재구성: 기록은 "oneshot, `docker compose up -d`")
```bash
sudo tee /etc/systemd/system/harbor.service >/dev/null <<'UNIT'
[Unit]
Description=Harbor registry (docker compose up)
Requires=docker.service
After=docker.service network-online.target
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=/opt/harbor/harbor
ExecStartPre=/bin/sleep 10
ExecStart=/usr/bin/docker compose up -d

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable harbor.service
sudo systemctl enable docker
sudo reboot
```
재부팅 뒤:
```bash
systemctl status harbor.service --no-pager        # active (exited)
curl https://harbor.gamenuri.internal:8443/api/v2.0/ping   # Pong
```

## 8. Windows(한예찬 PC)에서 접속 — **관리자 PowerShell**

일반 PowerShell이면 hosts·인증서 명령이 `액세스가 거부되었습니다`로 실패한다. 시작 메뉴 → PowerShell 우클릭 → **관리자 권한으로 실행**. (명령은 재구성)
```powershell
# 인증서 가져오기
scp kevin@192.168.0.240:/opt/harbor/cert/harbor.crt $env:USERPROFILE\Downloads\harbor.crt

# hosts
Add-Content -Path C:\Windows\System32\drivers\etc\hosts -Value "192.168.0.240 harbor.gamenuri.internal"
# (예전 줄이 있으면 notepad C:\Windows\System32\drivers\etc\hosts 로 지운다)

# 예전 Harbor 인증서가 있으면 지우고, 새 것을 신뢰할 수 있는 루트에 등록
Get-ChildItem Cert:\LocalMachine\Root | Where-Object Subject -like "*harbor.gamenuri.internal*" | Remove-Item
Import-Certificate -FilePath $env:USERPROFILE\Downloads\harbor.crt -CertStoreLocation Cert:\LocalMachine\Root

# 확인
ping 192.168.0.240
curl.exe https://harbor.gamenuri.internal:8443/api/v2.0/ping     # Pong (-k 없이)
```
브라우저를 다시 열어 `https://harbor.gamenuri.internal:8443` → 경고 없이 열리면 된다.
Docker Desktop을 쓰면 인증서 등록 뒤 Docker Desktop을 재시작한다.

## 9. 처음 로그인과 정리 (브라우저)

1. `admin` / harbor.yml의 비밀번호로 로그인 → 오른쪽 위 admin → **비밀번호 변경**.
   이후 `admin`은 **시스템 설정(GC, 사용자 관리, 인증 모드)에만** 쓴다. 평소 작업은 사람 계정(16장).
2. **프로젝트 → `library` 삭제** (기본으로 생기는 공개 프로젝트).
3. **새 프로젝트**: 이름 `gamenuri`, 액세스 수준 **공개 체크 해제**(비공개), 용량 제한 없음.
4. `gamenuri` → **구성(Configuration)** → **푸시 시 자동으로 이미지 스캔** 체크 → 저장.

## 10. 로봇 계정 2개 (브라우저)

`gamenuri` 프로젝트 → **로봇 계정 → 새 로봇 계정**

| 이름 | 만료 | 권한 (Repository) | 쓰는 곳 |
|---|---|---|---|
| `ci` | 20일 (우리는 12/28 만료) | Push, Pull | Gitea Actions / Jenkins |
| `deploy` | 20일 | Pull | Swarm 노드, 시연 PC |

만들면 **시크릿이 한 번만 보인다.** 바로 팀 비밀 저장소에 옮겨 적는다 (Git·채팅 금지).
실제 이름은 `robot$gamenuri+ci`, `robot$gamenuri+deploy`다. `$`가 있으니 셸에서는 꼭 **작은따옴표**로 감싼다.
만료되면 같은 화면에서 기간 연장 또는 **시크릿 새로 고침**.

> UI 대신 API로 만들려면 `harbor/04-setup-project.sh` (그 스크립트는 만료 없음 `duration: -1`으로 만든다. 20일로 하려면 `"duration":20`).

## 11. push / pull 확인 (devops VM)

```bash
REG=harbor.gamenuri.internal:8443

# ci 로봇: push
docker login $REG -u 'robot$gamenuri+ci' --password-stdin     # 시크릿 붙여넣고 Enter, Ctrl-D
docker pull busybox:latest
docker tag busybox:latest $REG/gamenuri/hello:smoke
docker push $REG/gamenuri/hello:smoke                          # 성공해야 함
docker logout $REG

# deploy 로봇: pull 은 되고 push 는 막혀야 함
docker login $REG -u 'robot$gamenuri+deploy' --password-stdin
docker rmi $REG/gamenuri/hello:smoke
docker pull $REG/gamenuri/hello:smoke && docker run --rm $REG/gamenuri/hello:smoke echo "pull OK"
docker tag busybox:latest $REG/gamenuri/hello:deny-test         # ★ 반드시 새 태그로
docker push $REG/gamenuri/hello:deny-test                       # unauthorized ... action: push 가 정상
docker logout $REG

# 로그인 없이 pull → 막혀야 함
docker rmi $REG/gamenuri/hello:smoke
docker pull $REG/gamenuri/hello:smoke                           # no basic auth credentials 가 정상
```
★ 이미 올라가 있는 태그를 deploy로 다시 push하면 실제로 쓸 게 없어서 **성공처럼 보인다.** 권한 확인은 새 태그로 한다.
UI의 `gamenuri/hello` 아티팩트에서 취약점 스캔이 돌았는지도 본다.

### 11-1. 시험 이미지 정리
UI → `gamenuri` → 저장소 `hello` 삭제 → **관리 → 정리(Clean Up) → 가비지 컬렉션 → 지금 GC**.
GC는 2시간 보호 기간이 있어서 방금 지운 것은 바로 줄지 않는다. **2시간 뒤 GC를 한 번 더** 돌린다.
GC는 시스템 설정이라 `admin`으로 한다. (12/8 기준: 삭제·GC 완료 여부 확인 필요. `hello:smoke2`도 같이 지운다.)

## 12. 다른 VM·PC에서 Harbor 쓰기 (Linux)

Harbor를 쓰는 모든 노드에서 한 번씩. `harbor.crt`는 devops에서 `scp`로 가져온다.
```bash
scp kevin@192.168.0.240:/opt/harbor/cert/harbor.crt .
echo '192.168.0.240 harbor.gamenuri.internal' | sudo tee -a /etc/hosts
sudo mkdir -p /etc/docker/certs.d/harbor.gamenuri.internal:8443
sudo cp harbor.crt /etc/docker/certs.d/harbor.gamenuri.internal:8443/ca.crt
sudo cp harbor.crt /usr/local/share/ca-certificates/harbor.gamenuri.internal.crt
sudo update-ca-certificates            # Rocky/RHEL: /etc/pki/ca-trust/source/anchors/ 에 복사 후 sudo update-ca-trust extract
sudo systemctl restart docker
curl https://harbor.gamenuri.internal:8443/api/v2.0/ping     # Pong
```
Swarm 배포는 매니저에서 `deploy` 로봇으로 로그인한 뒤 `docker stack deploy --with-registry-auth ...` (이 옵션이 없으면 워커가 비공개 이미지를 못 받는다).

## 13. 최종 체크리스트
- [ ] `ip -4 addr`: enp0s3 `192.168.0.240/24`, enp0s8 `192.168.56.10/25`, 남은 DHCP 주소 없음
- [ ] `sudo docker compose -f /opt/harbor/harbor/docker-compose.yml ps` → 10개 `Up (healthy)`
- [ ] VM에서 `curl https://harbor.gamenuri.internal:8443/api/v2.0/ping` → `Pong` (`-k` 없이)
- [ ] Windows에서 `curl.exe …/ping` → `Pong`, 브라우저 경고 없음
- [ ] admin 비밀번호 변경, `library` 삭제, `gamenuri` 비공개 + 자동 스캔
- [ ] 팀원 가입 → `gamenuri` 멤버 역할 지정 (16장), 팀원 PC 경고 없이 접속 (15장)
- [ ] ci push 성공 / deploy pull 성공·새 태그 push 거부 / 무인증 pull 거부
- [ ] 재부팅 후 `harbor.service` active, `Pong`
- [ ] 백업 대상 기록: `/data/harbor`, `/opt/harbor/cert`, `/opt/harbor/harbor/harbor.yml` (백업 전 `sudo docker compose stop`)

## 14. 막힐 때 (우리가 실제로 겪은 것)

| 증상 | 원인 | 조치 |
|---|---|---|
| `docker login`은 되는데 **push에서** `x509: certificate signed by unknown authority` | Docker 29 containerd 저장소는 토큰 요청(`/service/token`)에 OS 신뢰 목록을 쓰고, 데몬은 시작할 때만 읽는다 | `update-ca-certificates` 뒤 `sudo systemctl restart docker` |
| Docker 재시작·재부팅 뒤 `harbor-log`만 뜨고 `connection refused` | 다른 컨테이너가 harbor-log(syslog)보다 먼저 뜨려다 멈춤 | `cd /opt/harbor/harbor && sudo docker compose up -d`. 재부팅 대비는 7장 `harbor.service` |
| deploy 로봇 push가 성공처럼 보임 | 이미 있는 태그라 실제 쓰기가 없음 | 새 태그로 시험 |
| Windows에서 `액세스가 거부되었습니다` | PowerShell을 관리자 권한으로 안 엶 | 관리자 권한으로 실행 |
| 브리지로 바꾼 뒤 enp0s3에 주소가 2개 | DHCP 주소가 secondary로 남음 | `sudo ip addr del <그 주소>/24 dev enp0s3` |
| `x509: certificate is valid for ..., not ...` | SAN에 없는 이름·IP로 접속 | 부록 A로 재발급 |
| `x509: ... unknown authority` (login부터) | 그 PC에 신뢰 등록을 안 했거나 certs.d 폴더 이름에 `:8443`이 빠짐 | 12장 다시 |
| `no such host` | hosts에 이름이 없음 | hosts 추가 |

---

## 15. 팀원 PC(강의실 LAN)에서 접속

팀원 PC는 강의실 LAN에 있으므로 devops의 브리지 주소 `192.168.0.240`으로 붙는다. 12/8에 팀원 PC에 배포 완료.

1. 인증서 전달: `scp kevin@192.168.0.240:/opt/harbor/cert/harbor.crt .` 또는 파일을 직접 전달.
2. Windows: `harbor.crt` 더블클릭 → **인증서 설치** → **로컬 컴퓨터** → **모든 인증서를 다음 저장소에 저장 → 신뢰할 수 있는 루트 인증 기관** → 마침. (8장의 `Import-Certificate`와 같은 결과)
3. hosts(관리자 권한 메모장으로 `C:\Windows\System32\drivers\etc\hosts`): `192.168.0.240 harbor.gamenuri.internal`
4. 브라우저 재시작 → `https://harbor.gamenuri.internal:8443` 경고 없음. Docker Desktop을 쓰면 Docker Desktop 재시작.
5. Linux 팀원·노드는 12장 (hosts만 `192.168.0.240`).

## 16. 사람 계정과 역할

인증 모드는 기본값(데이터베이스)이고 **자체 가입**을 켜 둔다 (`admin` → 관리 → 구성 → 인증 → 자체 등록 허용).

1. 팀원이 웹에서 **가입(Sign up)** 해 아이디를 알려 준다.
2. `admin`(또는 `hahnka`) → `gamenuri` → **멤버 → + 사용자** → 아이디와 역할 지정.

| 아이디 | 역할 | 이유 |
|---|---|---|
| `hahnka` (한예찬) | 프로젝트 관리자 | 평소 관리 (멤버, 로봇, 정책, 삭제) |
| `namguk` (보안 담당) | 프로젝트 관리자 | 스캔 정책, 취약 이미지 차단 설정 |
| `junyoung`, `skxorud` | 개발자 | push·pull, 스캔 보기. 삭제·정책 변경 불가 |

Harbor 프로젝트 역할 요약: 프로젝트 관리자(전부) > 유지 관리자(삭제·태그 정책까지) > 개발자(push·pull) > 게스트(pull).
가입이 끝나면 자체 가입을 다시 끌지 정한다 (끄면 새 사람은 `admin`이 직접 만든다).
누가 어떤 태그를 올리는지는 [`push-pull-지침.md`](push-pull-지침.md)를 따른다.

## 부록 A. 주소가 바뀌었을 때 (인증서 재발급)

12/8 17:40~17:57에 실제로 한 순서다 (`10.4.1.10` → `192.168.56.10` + `192.168.0.240`).
1. 1·2장대로 VirtualBox 어댑터와 VM 주소를 바꾼다.
2. VM `/etc/hosts`의 Harbor 줄을 새 주소로 고친다.
3. 옛 인증서를 보관하고 4장대로 새 SAN으로 다시 만든다.
   ```bash
   sudo cp -a /opt/harbor/cert /opt/harbor/cert.bak-$(date +%m%d)
   ```
4. Harbor에 새 인증서 반영 → 신뢰 목록 교체 → Docker 재시작 → 기동
   ```bash
   cd /opt/harbor/harbor
   sudo docker compose down
   sudo ./prepare --with-trivy
   sudo cp /opt/harbor/cert/harbor.crt /etc/docker/certs.d/harbor.gamenuri.internal:8443/ca.crt
   sudo cp /opt/harbor/cert/harbor.crt /usr/local/share/ca-certificates/harbor.gamenuri.internal.crt
   sudo update-ca-certificates
   sudo systemctl restart docker
   sudo docker compose up -d
   curl https://harbor.gamenuri.internal:8443/api/v2.0/ping     # Pong
   ```
5. Windows: 8장 (hosts 고치기, 옛 인증서 지우고 새 것 등록).
6. **이미 신뢰 등록한 다른 모든 PC·VM에서 12장을 다시** (인증서가 바뀌었으므로).
7. ci 로그인 → 새 태그 push로 확인 (우리는 `gamenuri/hello:smoke2`, 18:02).

## 부록 B. 남은 일 (12/8 기준)
- [ ] `hello:smoke` 스캔 결과 확인 → 시험 저장소 `hello` 삭제 + GC 2회 (완료 여부 확인)
- [ ] 자체 가입을 계속 열어 둘지 결정
- [ ] 로봇 12/28 만료: 발표 일정 뒤로 연장 (편집 → 만료 기간)
- [ ] 관리 → 로봇 계정에 시스템 로봇 잔여물이 없는지
- [x] 태그 불변 규칙 `[0-9]*.[0-9]*.[0-9]*` · 보관 규칙 (12/14, 내용은 [`WORKBOOK-cicd-구축.md`](WORKBOOK-cicd-구축.md) 5장)
- [x] 보관 실행 일정과 GC 일정 (12/15: 매주 월 06:00 · 07:00 KST, [`WORKBOOK-cicd-구축.md`](WORKBOOK-cicd-구축.md) 9장)
- [ ] `elasticsearch` 이미지 올리기 (CI 가 만들지 않는다)
- [ ] `harbor/harbor.env.example`의 `HARBOR_IP=192.168.0.242`와 `01-make-cert.sh`의 SAN(IP 1개)이 최종 상태와 다르다. 스크립트로 다시 설치하려면 IP를 `.240`으로, SAN에 `192.168.56.10`을 추가해야 한다
- [ ] 팀 공유: 설계도는 `192.168.0.240`을 PC-A Windows 본체, `.242`를 gw-a에 둔다. devops가 `.240`을 쓰므로 설계도 IP 배정 수정 필요
