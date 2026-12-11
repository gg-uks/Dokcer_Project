# 겜누리 VM 구축 워크북 (2026-12-11)

템플릿 VM 하나를 복제해 devops 외 10대를 만들고 네트워크를 잡은 과정이다. 처음부터 따라 하면 같은 구성이 나오도록 정리했다.
이전 구성(Rocky Linux 17대, 게이트웨이 방식, `docs/network.md`)과 다르다. 지금 VM의 주소는 이 문서를 따른다.

## 0. 완성된 모습

- 어댑터는 **브리지 1개**, 대역 `192.168.0.0/24`, 게이트웨이 `192.168.0.1`.
- gw · backup · loadgen VM과 VIP는 만들지 않는다.
- Swarm 구성과 Single(node0) 구성은 **동시에 켜지 않는다.**
- OS Ubuntu 26.04.1 (Desktop 설치 후 텍스트 모드), Docker 29.1.3, Compose 2.40.3. 디스크 100GB(동적).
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

- `/etc/hosts` 배포
- Swarm 초기화(`--advertise-addr 192.168.0.241`) · 노드 참여 · 라벨
- Harbor CA 배포와 pull 확인
- HAProxy (Swarm은 app1, Single은 node0 안)
- 방화벽
- 백업 저장 위치, 부하 테스트 실행 위치 정하기
- `deploy/targets/haproxy.cfg`, `render.py`의 옛 주소(`192.168.56.x`) 갱신
