# 겜누리 VM 구축 워크북 (2026-12-11, 12-13 공통 설정 추가, 12-18 남은 작업 정리)

템플릿 VM 하나를 복제해 devops 외 10대를 만들고 네트워크를 잡은 과정이다. 처음부터 따라 하면 같은 구성이 나오도록 정리했다.
이전 구성(Rocky Linux 17대, 게이트웨이 방식, `docs/network.md`)과 다르다. 지금 VM의 주소는 이 문서를 따른다.

## 0. 완성된 모습

- 어댑터는 **브리지 1개**, 대역 `192.168.0.0/24`, 게이트웨이 `192.168.0.1`.
- gw · backup · loadgen VM과 VIP는 만들지 않는다.
- Swarm 구성과 Single(node0) 구성은 **동시에 켜지 않는다.**
- OS Ubuntu 26.04.1 (Desktop 설치 후 텍스트 모드), Docker 29.10.1(12/13에 공식 저장소 `docker-ce`로 통일, 6장). 디스크 100GB(동적).
- PC-A, PC-B 모두 i7-10700F(8코어 16스레드), 메모리 32GB.

| 이름 | IP | PC | vCPU | RAM(MB) |
|---|---|---|---|---|
| devops | 192.168.0.240 | A | 4 | 8192 |
| mgr1 | 192.168.0.241 | B | 2 | 1500 |
| mgr2 | 192.168.0.242 | B | 2 | 1500 |
| mgr3 | 192.168.0.243 | A | 2 | 1500 |
| app1 | 192.168.0.244 | B | 2 | 4500 |
| app2 | 192.168.0.245 | A | 2 | 4500 |
| data1 | 192.168.0.246 | B | 2 | 4096 |
| data2 | 192.168.0.247 | B | 2 | 8000 |
| data3 | 192.168.0.248 | A | 2 | 4000 |
| mon1 | 192.168.0.249 | A | 2 | 3000 |
| node0 | 192.168.0.244 | B | 8 | 14000 |

- app1과 node0은 IP가 같다. **node0을 켜기 전에 app1을 끈다.**
- 호스트 이름 `mgr1~3`, `app1~2`, `data1~3`, `mon1`은 `deploy/setup-swarm.sh`의 라벨이 쓰므로 바꾸지 않는다.
- devops · app1 · mon1에는 보조 주소 `192.168.56.240` · `.244` · `.249`가 남아 있다. 지금 구성에서는 쓰지 않는다.

## 1. 복제

1. 템플릿 `base-vm`(Docker 설치 완료)을 끈 상태에서 VirtualBox 복제. **MAC 주소는 새로 생성**한다.
2. 설정에서 vCPU · RAM을 위 표대로 바꾸고, 어댑터 1을 **브리지**로 둔다.

## 2. VM마다 하는 설정 (콘솔에서)

IP가 없을 때는 SSH로 들어갈 수 없으므로 VirtualBox 콘솔에서 한다.

```bash
sudo hostnamectl set-hostname mgr1     # 호스트 이름 바꾸기
sudo nmtui                             # 고정 IP 입력 화면
```

`nmtui`에서 IPv4를 수동으로 두고 주소 `192.168.0.241/24`(**`/24` 빠뜨리지 않기**), 게이트웨이 `192.168.0.1`, DNS를 입력한다.

```bash
sudo mv /etc/netplan/00-installer-config.yaml /root/00-installer-config.yaml.bak   # DHCP 설정을 netplan 밖으로 옮기기
sudo reboot
```

## 3. 확인

```bash
hostname                        # 이름
ip -4 addr                      # 고정 IP 하나만 있는지
ping -c 3 192.168.0.240         # devops 까지 통신
sudo docker run hello-world     # Docker 동작
```

그다음 각자 PC에서 SSH 접속을 확인한다. VM 11대 모두 위 항목을 확인했다.

## 4. 겪은 문제

| 증상 | 원인 | 해결 |
|---|---|---|
| 복제할 템플릿의 디스크가 비어 있음(2MB) | OS를 설치하지 않은 VM이었음 | 설치되어 있던 `base-vm`을 복제 |
| 고정 IP 말고 주소가 하나 더 붙음 | `00-installer-config.yaml`의 `dhcp4: true` | 파일을 netplan 밖으로 옮기고 재부팅 |
| devops에서 `Cannot find unique matching interface for enp0s3` | 같은 파일의 MAC 조건이 안 맞음 | 같은 방법 |
| SSH `Connection refused`, SSH 서비스가 안 켜짐 (PC-B 복제본) | SSH 호스트 키 없음 | `sudo ssh-keygen -A && sudo systemctl enable --now ssh` |
| node0에서 mon1의 주소(.249)를 건드려 SSH가 끊김 | 다른 VM용 명령을 실행함 | 콘솔에서 `.244`로 되돌림. 명령 전에 `hostname` 확인 |
| MobaXterm 호스트 키 경고 (.244) | app1과 node0이 IP를 함께 씀 | "Accept and save as additional hostkey" 선택 |
| `192.168.56.10` 통신 이상 | 강의실의 다른 장비와 주소 충돌 | 팀 끝자리 `.240~.249`만 사용 |

## 5. 남은 작업

| 작업 | 상태 |
|---|---|
| `/etc/hosts` 배포 | 12/13 완료 (6장) |
| Harbor 인증서 배포 · `docker login` · pull | 12/13 인증서, 12/14 node0 · 12/16 Swarm 에서 pull 확인 |
| Swarm 초기화 · 노드 참여 · 라벨 | 12/16 완료 (`../한예찬/WORKBOOK-swarm-구축.md`) |
| HAProxy | Single = node0 안 컨테이너, Swarm = app1 VM (`WORKBOOK-HAProxy.md`) |
| 방화벽 | node0 노출 포트(8081 · 8082)는 `gamenuri-publish-firewall` 로 .244 · .240 만 허용 (12/16) |
| 백업 저장 위치 | Single = node0 `/srv/gamenuri/backup` (+ devops 사본), Swarm = data3 `/srv/gamenuri/backup` |
| 부하 테스트 실행 위치 | 개인 PC 에서 Locust (12/15, `docs/load-test-single-result.md`) |
| `render.py` 옛 주소(`192.168.56.x`) | 갱신 완료 (192.168.0.x). `deploy/targets/haproxy.cfg` 는 게이트웨이 VM 후보용이라 지금은 쓰지 않는다 |

## 6. 구축 후 공통 설정 (12/13, Swarm 노드 9대)

Swarm에 가입하기 전에 VM마다 한 일이다. 대상은 mgr1~3, app1~2, data1~3, mon1이고 devops는 제외한다(Harbor가 멈춘다). node0은 1~3을 먼저 했다.

### 6-1. hosts

```bash
echo '192.168.0.240 harbor.gamenuri.internal git.gamenuri.internal' | sudo tee -a /etc/hosts
```

### 6-2. Harbor 인증서

Harbor는 자체 서명 인증서라서 VM마다 등록해야 한다. devops의 `harbor.crt`를 `/tmp`로 가져온 뒤 실행한다.

```bash
sudo mkdir -p /etc/docker/certs.d/harbor.gamenuri.internal:8443
sudo cp /tmp/harbor.crt /etc/docker/certs.d/harbor.gamenuri.internal:8443/ca.crt    # Docker 용 (재시작 불필요)
sudo cp /tmp/harbor.crt /usr/local/share/ca-certificates/harbor.crt                 # OS(curl 등)용
sudo update-ca-certificates
curl -I https://harbor.gamenuri.internal:8443       # -k 없이 200 이면 성공
```

### 6-3. 팀원 계정

팀원마다 계정을 나눴다(junyoung, hahnka, namguk, skxorud). 비밀번호 로그인이며, 키 로그인 전환과 방화벽은 배포가 된 뒤 정한다.

```bash
sudo adduser junyoung                       # 비밀번호는 직접 입력, 나머지 질문은 Enter
sudo usermod -aG sudo,docker junyoung       # usermod 를 빠뜨리면 sudo · docker 가 막힌다
id junyoung                                 # groups 에 sudo, docker 가 보이는지
```

### 6-4. Docker 버전 통일

VM마다 Docker가 달랐다. PC-B는 공식 `docker-ce 29.10.1`, PC-A는 Ubuntu `docker.io 29.1.3`이었다. 클러스터 노드는 같은 버전이 안전해서 PC-A의 4대(mgr3, app2, data3, mon1)를 `docker-ce 29.10.1`로 바꿨다.

```bash
docker --version                                    # 현재 버전
apt-cache policy docker-ce | head -5                # Candidate 가 (none) 이면 공식 저장소가 없는 VM
```

공식 저장소가 없으면 PC-B의 설정 파일 2개(`/etc/apt/keyrings/docker.asc`, `/etc/apt/sources.list.d/docker.list`)를 `scp`로 가져와 같은 위치에 넣고 `sudo apt-get update`를 한다.

```bash
sudo systemctl stop docker docker.socket
sudo apt-get remove -y docker.io containerd runc docker-compose-v2    # remove 만 쓴다. purge 는 Harbor 인증서까지 지울 수 있다
sudo apt-get install -y \
  docker-ce=5:29.10.1-1~ubuntu.26.04~resolute \
  docker-ce-cli=5:29.10.1-1~ubuntu.26.04~resolute \
  docker-ce-rootless-extras=5:29.10.1-1~ubuntu.26.04~resolute \
  containerd.io
sudo apt-mark hold docker-ce docker-ce-cli containerd.io             # 한 대만 29.10.2 로 올라가지 않게 고정 (9대 모두)
docker --version && sudo systemctl is-active docker && docker ps && ls /etc/docker/certs.d/
```

### 6-5. 겪은 문제

| 증상 | 원인 | 해결 |
|---|---|---|
| `apt-cache policy docker-ce`가 `Candidate: (none)` | PC-A VM에는 공식 저장소가 등록되지 않음 | PC-B의 `docker.asc`, `docker.list`를 복사 후 `apt-get update` |
| 설치가 `trying to overwrite .../docker-compose` 로 멈추고 Docker 데몬이 안 뜸 | Ubuntu `docker-compose-v2`와 공식 `docker-compose-plugin`이 같은 파일을 가짐 | `docker-compose-v2`를 `remove`한 뒤 같은 `install`을 다시 실행 |
| 최신 버전이 29.10.2라 PC-B(29.10.1)와 다름 | 저장소 최신 버전을 그대로 설치하면 어긋남 | `docker-ce=5:29.10.1-...`처럼 버전을 지정해 설치 |
| `install: missing destination file operand` | 명령에서 목적지 경로가 빠짐 | 경로까지 붙여서 다시 실행 |
| `docker ps` 권한 오류, `sudo` 거부 | `adduser`만 하고 `usermod -aG sudo,docker`를 안 함 | `usermod` 후 다시 로그인 |
| `curl -sI` 에 아무것도 안 나옴 | `-s`가 오류를 숨김. 원인은 자체 서명 인증서(curl 60) | `-s` 없이 실행해 확인 후 6-2 인증서 등록 |

