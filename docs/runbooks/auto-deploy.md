# 자동 배포 (릴리스 태그 → 켜져 있는 환경)

이 문서는 릴리스 태그를 push 하면 node0(Compose) 또는 Swarm 에 그 이미지가 자동으로 배포되게 설정하고 시험하는 순서입니다.
담당: infra(한예찬). 버전 번호 붙이는 법은 `docs/runbooks/release-tags.md`.

## 한눈에 보기

```
git tag backend/1.0.1 → push
  └ release.yml: release (빌드 · Trivy · Harbor push 1.0.1)
      └ target: 켜져 있는 환경 찾기 (node0 :8081 · Swarm :8080 의 /nginx-health 에 물어봄)
      └ deploy (응답한 환경에만. 둘 다 꺼져 있으면 건너뜀)
          └ SSH → 서버의 강제 명령 → sudo gamenuri-auto-deploy backend 1.0.1
              ├ Harbor 에서 pull (없으면 중단, 아무것도 안 바꿈)
              ├ env 파일에 BACKEND_TAG=1.0.1 → backend 를 쓰는 서비스만 교체
              ├ 확인: 컨테이너 running/healthy + HEALTH_URL 200
              └ 실패하면 이전 버전으로 되돌리고 빨간색
```

| | node0 (Compose) | Swarm |
|---|---|---|
| 감지 주소 (= ZAP 대상) | `ZAP_TARGET` = `http://192.168.0.244:8081` | `SWARM_ZAP_TARGET` = `http://192.168.0.244:8080` |
| SSH 대상 | `DEPLOY_HOST` = node0 `192.168.0.244` · `DEPLOY_USER` | `SWARM_DEPLOY_HOST` = mgr1 `192.168.0.241` · `SWARM_DEPLOY_USER` |
| 서버 설정 `MODE` | `compose` | `swarm` |
| 고치는 env 파일 | `deploy/.env.compose` | `deploy/.env` |
| 서비스 교체 | `docker compose up -d --no-deps <그 이미지를 쓰는 서비스>` | `docker service update --image …` (Swarm 의 `failure_action=rollback` 도 같이 동작) |
| `HEALTH_URL` | `http://192.168.0.244:8081/api/health` | `http://192.168.0.244:8080/api/health` (app1 의 frontend) |

- **환경은 CI 가 알아서 고른다.** node0 과 Swarm 은 IP(.244)가 같아 동시에 켜지 않으므로, 각 환경 frontend 의 `/nginx-health` 에
  응답하는 쪽에 배포한다 (`.gitea/ci/detect-env.sh`). 변수 6개는 처음에 한 번만 넣고, 환경을 바꿔도 고치지 않는다.
  둘 다 응답하지 않으면 배포 · ZAP 을 건너뛴다 (Harbor 에 올리기까지만). 둘 다 응답하면 변수가 잘못된 것이라 실패한다.
- 배포를 잠깐 끄고 싶으면 `ZAP_TARGET`(Swarm 이면 `SWARM_ZAP_TARGET`)을 지운다 — 감지가 안 되면 건너뛴다.
- main 머지(`sha-`)는 배포하지 않는다. 사람이 일부러 찍은 릴리스 태그만 서버에 간다 — 시연 중에 머지 하나로 서비스가 재시작되지 않게.
- env 파일에 `<이미지>_TAG` 를 남기므로, 그 뒤에 손으로 `deploy.sh` · `up -d` 를 해도 자동 배포한 버전이 유지된다.
- 수집기 · 백업 같은 job 이미지(`collector` 등)는 교체할 상시 서비스가 없다. env 파일만 바뀌고 다음 실행부터 새 버전이다.
- 손 배포 · 되돌리기도 같은 스크립트를 서버에서 직접 부른다: `sudo gamenuri-auto-deploy backend 1.0.0`
  (Gitea 1.22 에는 Actions 수동 실행 버튼이 없다. 1.23 이상이면 workflow_dispatch 로 옮길 수 있다)

## 보안 설계

- CI 에 주는 것은 **배포 전용 SSH 키 하나**. 서버의 `authorized_keys` 에서 이 키는 강제 명령(`command=`)과 `restrict` 로 묶여,
  어떤 명령을 보내도 `gamenuri-auto-deploy <보낸 두 단어>` 만 실행된다 (셸 · 포트 포워딩 · pty 없음).
- sudo 규칙도 그 스크립트 하나만 비밀번호 없이 허용한다.
- 스크립트는 레포 파일이 아니라 **root 소유 사본**(`/usr/local/sbin/gamenuri-auto-deploy`)을 실행한다. 레포는 일반 계정이 고칠 수 있어서,
  레포 파일을 sudo 로 돌리면 사실상 root 권한을 주는 것과 같다. 스크립트를 고치면 아래 2-1 의 `install` 을 다시 한다.
- 스크립트는 인자를 엄격히 검사한다: 이미지 이름은 9개 중 하나, 버전은 `X.Y.Z` 숫자만.
- 서버 호스트 키는 `DEPLOY_KNOWN_HOSTS` 로 고정한다 (`StrictHostKeyChecking=yes`). 처음 붙는 서버를 그냥 믿지 않는다.
- 보안 담당(김남국)에게 이 구성을 공유한다.

## 1. 키 만들기 (PC, 한 번)

```bash
ssh-keygen -t ed25519 -N '' -C gamenuri-ci-deploy -f gamenuri-deploy     # gamenuri-deploy(개인키) · gamenuri-deploy.pub(공개키)
ssh-keyscan -t ed25519 192.168.0.244 192.168.0.241 > deploy_known_hosts   # node0 · mgr1 (켜져 있는 것만 나온다)
```

- 지문 확인: 각 서버에서 `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` 와 `ssh-keygen -lf deploy_known_hosts` 의 지문이 같은지 본다.
- Gitea → 저장소 설정 → Actions → **시크릿**
  - `DEPLOY_SSH_KEY` = `gamenuri-deploy` 파일 내용 전체 (`-----BEGIN` ~ `END-----` 줄 포함)
  - `DEPLOY_KNOWN_HOSTS` = `deploy_known_hosts` 파일 내용 (Swarm 을 나중에 켜면 그때 mgr1 줄을 추가)
- Gitea → 저장소 설정 → Actions → **변수** (아래 표). Swarm 줄은 Swarm 을 처음 띄울 때 넣는다
- 시크릿에 넣은 뒤 PC 의 개인키는 지운다. 공개키(`.pub`)는 2-3 에서 쓴다.

| 환경 | 변수 (이름 = 값) |
|---|---|
| node0 | `DEPLOY_HOST` = `192.168.0.244` · `DEPLOY_USER` = `kevin` · `ZAP_TARGET` = `http://192.168.0.244:8081` |
| Swarm | `SWARM_DEPLOY_HOST` = `192.168.0.241` · `SWARM_DEPLOY_USER` = mgr1 의 계정 · `SWARM_ZAP_TARGET` = `http://192.168.0.244:8080` |

> **방화벽 주의** — 감지 · ZAP 은 runner(devops)가 위 `ZAP_TARGET` 포트(8081 · 8080)로 **직접** 들어온다.
> 그 서버에 `deploy/targets/host-publish-firewall.sh` 를 적용했다면 `CI_SRC=<devops IP>` 를 같이 줘야 한다.
> 빠지면 runner 요청이 DROP 되어 "켜진 환경 없음"으로 판단하고 배포 · ZAP 을 건너뛴다 (12/16 실행 #419).
> devops 에서 `curl -m 5 -o /dev/null -w '%{http_code}\n' <ZAP_TARGET>/nginx-health` 가 200 인지 확인한다.

**방화벽을 재부팅 뒤에도 유지하기** (node0 · Swarm app 노드 각각, 한 번). iptables 규칙은 재부팅하면 사라지므로
`gamenuri-publish-firewall.service` 가 Docker 가 켜질 때마다 다시 건다.

```bash
cd <레포> && git pull --ff-only
sudo install -o root -g root -m 755 deploy/targets/host-publish-firewall.sh /usr/local/sbin/gamenuri-publish-firewall
sudo install -o root -g root -m 644 deploy/targets/gamenuri-publish-firewall.service /etc/systemd/system/
# node0 (Swarm app 노드는 MODE=swarm-app · EDGE_IP=<gw1 IP>)
printf 'MODE=compose\nEDGE_IP=192.168.0.244\nCI_SRC=192.168.0.240\nLAN_IF=enp0s3\n' \
  | sudo tee /etc/game-nuri/publish-firewall.env >/dev/null
sudo systemctl daemon-reload && sudo systemctl enable --now gamenuri-publish-firewall
sudo iptables -S GAMENURI_PUBLISH          # .240 RETURN 줄이 DROP 보다 위에 있는지
```

스크립트를 고치면 `install` 한 줄을 다시 하고 `sudo systemctl restart gamenuri-publish-firewall`.

## 2. 서버 준비 (node0 과 mgr1 각각, 한 번)

### 2-1. 스크립트 설치 (root 소유 사본)

```bash
cd <레포>  && git pull --ff-only            # node0: ~/game-nuri · mgr1: /opt/game-nuri/repo
sudo install -o root -g root -m 755 deploy/targets/auto-deploy.sh /usr/local/sbin/gamenuri-auto-deploy
```

### 2-2. 서버 설정 파일

```bash
sudo install -d -m 755 /etc/game-nuri
# node0
printf 'MODE=compose\nREPO=/home/kevin/game-nuri\nHEALTH_URL=http://192.168.0.244:8081/api/health\n' \
  | sudo tee /etc/game-nuri/auto-deploy.env >/dev/null
# mgr1
printf 'MODE=swarm\nREPO=/opt/game-nuri/repo\nHEALTH_URL=http://192.168.0.244:8080/api/health\n' \
  | sudo tee /etc/game-nuri/auto-deploy.env >/dev/null
sudo chmod 600 /etc/game-nuri/auto-deploy.env
```

- root 가 Harbor 에 로그인돼 있어야 한다 (`sudo docker login harbor.gamenuri.internal:8443`, pull 전용 로봇). node0 은 이미 돼 있다.
- Swarm 은 `--with-registry-auth` 로 로그인 정보를 워커에 넘긴다 → mgr1 의 root 로그인이 필요하다.

### 2-3. sudo 규칙과 강제 명령

```bash
U=$(id -un)     # SSH 로 붙을 계정 (node0 은 kevin)
echo "$U ALL=(root) NOPASSWD: /usr/local/sbin/gamenuri-auto-deploy" | sudo tee /etc/sudoers.d/gamenuri-auto-deploy >/dev/null
sudo chmod 440 /etc/sudoers.d/gamenuri-auto-deploy && sudo visudo -cf /etc/sudoers.d/gamenuri-auto-deploy   # parsed OK
# 공개키 한 줄 앞에 강제 명령을 붙여 authorized_keys 에 추가 (gamenuri-deploy.pub 내용을 붙여 넣는다)
PUB='ssh-ed25519 AAAA… gamenuri-ci-deploy'
install -d -m 700 ~/.ssh
echo "command=\"sudo -n /usr/local/sbin/gamenuri-auto-deploy \$SSH_ORIGINAL_COMMAND\",restrict $PUB" >> ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
```

### 2-4. 확인 (서버에서 → PC 에서 SSH 로)

```bash
sudo gamenuri-auto-deploy backend 1.0.0        # 서버에서: "이미 1.0.0 — 할 일 없음"
# PC 에서 (개인키를 지우기 전에, 또는 시크릿과 같은 키로)
ssh -i gamenuri-deploy kevin@192.168.0.244 "backend 1.0.0"     # 같은 출력
ssh -i gamenuri-deploy kevin@192.168.0.244 "ls /"              # 실패해야 정상 (모르는 이미지: ls)
```

## 3. 시험 · 기록 (환경마다)

결과는 해당 워크북(node0: `docs/workbook/한예찬/WORKBOOK-node0-배포.md`)에 시각 · 걸린 시간과 함께 남긴다.

| # | 시험 | 하는 법 | 기대 |
|---|---|---|---|
| 1 | 자동 배포 | `git tag backend/1.0.1` → push | Actions 에서 `release` → `deploy` 초록. 로그 끝 줄 `배포 완료: … backend 1.0.0 → 1.0.1 (서비스 5개, N초)` |
| 2 | 손 되돌리기 | 서버에서 `sudo gamenuri-auto-deploy backend 1.0.0` | `배포 완료 … 1.0.1 → 1.0.0` |
| 3 | 자동 되돌리기 | 서버 설정의 `HEALTH_URL` 을 일부러 틀린 경로로 바꾸고 `sudo gamenuri-auto-deploy backend 1.0.1` → 원래대로 고친다 | `HEALTH_URL 이 200 이 아니다` → `배포 실패 → 1.0.0 로 되돌림`, 종료 코드 1, env 파일의 `BACKEND_TAG` 원래대로 |
| 4 | 없는 버전 | `sudo gamenuri-auto-deploy backend 9.9.9` | `Harbor 에서 받지 못했다`, 아무것도 안 바뀜 |

- 1 이 실패하면 Actions 로그의 `deploy` 단계 출력이 서버 스크립트의 출력이다.
- Swarm 은 최종 이전(스택이 뜬 뒤)에 같은 4가지를 한다. 그 전에 Gitea 변수를 mgr1 로 바꾸고 `DEPLOY_KNOWN_HOSTS` 에 mgr1 줄을 넣는다.

## 문제가 생기면

| 증상 | 원인 · 조치 |
|---|---|
| `ssh: command not found` | 러너(devops VM)에 SSH 클라이언트가 없다 → `sudo apt install -y openssh-client` |
| `deploy` job 이 건너뛰어짐 | `target` 로그가 `응답하는 환경이 없다` — 두 환경 모두 꺼져 있거나 `ZAP_TARGET` · `SWARM_ZAP_TARGET` 이 비어 있다 |
| `target` 이 `둘 다 응답한다` 로 실패 | 두 감지 주소가 같은 곳을 가리킨다 (예: HAProxy 입구 하나로 둘 다 바꿨다) |
| `target` 이 `배포 변수 … 가 비어 있다` 로 실패 | 그 환경의 `DEPLOY_HOST` · `DEPLOY_USER` (Swarm 은 `SWARM_` 붙은 것)를 넣는다 |
| `Host key verification failed` | `DEPLOY_KNOWN_HOSTS` 에 그 서버 줄이 없거나 서버를 다시 설치했다 → 1 의 `ssh-keyscan` 다시 |
| `Permission denied (publickey)` | `authorized_keys` 의 공개키 · `DEPLOY_USER` 확인 |
| `sudo: a password is required` | 2-3 의 sudo 규칙이 없다 · 경로가 다르다 |
| `Harbor 에서 받지 못했다` | 릴리스가 아직 안 끝났거나 root 가 Harbor 로그인을 안 했다 |
| `다른 배포가 10분 넘게 끝나지 않는다` | 서버에서 다른 배포가 돌고 있다 (`/run/lock/gamenuri/auto-deploy.lock`) |
| 되돌린 뒤에도 준비되지 않음 | 이전 버전도 안 뜨는 상태다 → `docker compose ps` · `docker service ps` 로 사람이 확인 |
