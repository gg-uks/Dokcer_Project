# 겜누리 CI/CD 구축 워크북 (Gitea Actions, 2026-12-16 상태 기준)

Gitea 와 Harbor 가 있는 devops VM 에 러너를 붙여, **PR 검사 → main 머지 시 바뀐 이미지 build · Trivy · push → Git 태그 릴리스**까지 만드는 순서다.
앞 단계는 [`WORKBOOK-harbor-구축.md`](WORKBOOK-harbor-구축.md), [`WORKBOOK-gitea-구축.md`](WORKBOOK-gitea-구축.md)를 먼저 끝낸다.

> **(재구성)** 표시: 러너를 처음 설치할 때 친 명령은 기록이 남지 않았다. 설정 · 서비스 파일은 VM 의 것을 그대로 옮겼고, 설치 · 등록 명령은 그 상태에 맞춰 다시 적었다.
> 그 명령들로 새로 설치해 보지는 않았다. 워크플로 · 태그 · Harbor 정책은 실제로 동작을 확인한 내용이다.

---

## 0. 완성된 모습

| 시점 | 워크플로 | 도는 것 |
|---|---|---|
| PR | `ci.yml` | 비밀 검사(항상) · 바뀐 경로만: Python 검사 · frontend 빌드 · 문법 검사 · 이미지 빌드 시험(`docker-check`) |
| main 머지 | `ci.yml` | `test` → `trivy-db` → `build`(이 머지로 바뀐 이미지만) → Harbor push (`sha-<7자>`) |
| Git 태그 `<이미지>/X.Y.Z` | `release.yml` | 그 이미지만 승격(main 때 만든 `sha-` 에 `X.Y.Z` · `X.Y` · `X`) · Trivy · push. `sha-` 가 없으면 그 커밋에서 빌드 |
| 매주 월 05:00 KST | `ci.yml` | 9개 전부 베이스를 새로 받아(`--pull`) 빌드 · Trivy. push 하지 않음 |
| 매일 18:00 UTC | `secret-history.yml` | git 기록 전체 비밀 정보 검사 |
| 배포 | `release.yml` `deploy` | 릴리스 태그 → 그 이미지만 켜져 있는 환경(node0 · Swarm)에 자동 배포. 10장 |
| 웹 검사 | `release.yml` `zap` · `zap.yml` | OWASP ZAP baseline — 자동 배포 직후 + 매일 04:30 KST, 켜져 있는 환경 자동 감지. `docs/runbooks/zap.md` |

이미지 9개: `backend` · `collector` · `refiner` · `ai-monitor` · `frontend` · `kafka-connect` · `ops-tools` · `cadvisor` · `monstache` (목록의 기준은 `.gitea/ci/images.sh`)

## 1. 준비물 확인

- Harbor `gamenuri` 프로젝트와 로봇 `robot$gamenuri+ci`(push · pull) → Harbor 워크북 10장. **12/28 만료 — 연장하지 않기로 했다.** 만료 뒤에는 CI 의 Harbor push 가 실패하므로, 다시 쓸 때는 로봇을 새로 만들고 4장 Secrets 를 바꾼다.
- Gitea 레포 `gamenuri/docker-project` 와 `main` 보호 → Gitea 워크북 6장
- 내부 CA `/opt/ca/ca.crt`

## 2. devops VM 이 Gitea · Harbor 를 믿게 하기

```bash
grep gamenuri /etc/hosts        # git. · harbor. 두 이름이 192.168.0.240 이어야 한다
curl -sS -o /dev/null -w "%{http_code}\n" https://git.gamenuri.internal:3000/     # 200
curl https://harbor.gamenuri.internal:8443/api/v2.0/ping                          # Pong (-k 없이)
```
안 되면 Harbor 워크북 6장, Gitea 워크북 9장을 따른다.
**hosts 에 옛 주소(`192.168.56.10`)가 남으면 CI 가 실패한다** (11장 첫 줄).

## 3. 러너 설치 (systemd 서비스)

러너는 **컨테이너가 아니라 devops VM 에 직접 설치**한다. job 도 VM 에서 바로 돈다(`self-hosted:host`). 그래서 job 은 VM 의 `/etc/hosts` · 신뢰 인증서 · Docker 를 그대로 쓴다.

| 항목 | 값 (12/14 VM 에서 확인) |
|---|---|
| 서비스 | `/etc/systemd/system/act_runner.service` |
| 실행 파일 · 버전 | `/usr/local/bin/act_runner` · v0.2.11 |
| 설정 · 작업 폴더 | `/opt/act_runner/config.yaml` · `/opt/act_runner/work` |
| 실행 계정 | `act_runner` (그룹 `docker`) |

> 레포의 `devops/docker-compose.yml` `runner` 서비스와 `devops/runner-config.yaml` 은 **쓰지 않는다.**

### 3-1. 계정 · 실행 파일 (재구성)
job 이 `git` · `node`(actions/checkout) · `docker` · `flock` 을 VM 에서 바로 쓴다.
`docker build` 는 **BuildKit 필수**다 (`--provenance=false` 를 쓰므로 buildx 가 없으면 빌드가 실패한다, 12장).
```bash
sudo apt-get install -y git nodejs docker-buildx
docker buildx ls                         # default * docker … running … BUILDKIT v0.26.x
sudo useradd -r -m -d /opt/act_runner -s /bin/bash -G docker act_runner
sudo curl -fsSL -o /usr/local/bin/act_runner https://dl.gitea.com/act_runner/0.2.11/act_runner-0.2.11-linux-amd64
sudo chmod +x /usr/local/bin/act_runner
/usr/local/bin/act_runner --version      # v0.2.11
```

### 3-2. 설정 `/opt/act_runner/config.yaml` (VM 의 파일 그대로)
```yaml
log:
  level: info
runner:
  file: /opt/act_runner/.runner
  capacity: 2                 # 동시에 도는 잡 수. VM 8GB에 Harbor·Gitea가 같이 있어 2로 시작
  timeout: 1h
  labels:
    - "self-hosted:host"
    - "ubuntu-latest:docker://node:20-bookworm"
cache:
  enabled: true
container:
  network: host
  privileged: false
  # ubuntu-latest(잡 컨테이너)가 내부 CA를 믿게: CA 파일 읽기 전용 마운트 + git·node가 그 파일을 쓰게.
  # SSL_CERT_FILE·PIP_CERT 는 일부러 안 넣는다 (넣으면 pip 가 pypi.org 를 못 믿게 됨).
  options: "-v /usr/local/share/ca-certificates/gamenuri-ca.crt:/etc/gamenuri-ca.crt:ro -e GIT_SSL_CAINFO=/etc/gamenuri-ca.crt -e NODE_EXTRA_CA_CERTS=/etc/gamenuri-ca.crt"
host:
  workdir_parent: /opt/act_runner/work
```

### 3-3. 등록 (재구성)
Gitea → 조직 `gamenuri` → **설정 → Actions → Runners** → 새 러너 → 토큰 복사.
```bash
cd /opt/act_runner
read -rsp "등록 토큰: " T; echo
sudo -u act_runner /usr/local/bin/act_runner register --no-interactive --config config.yaml \
  --instance https://git.gamenuri.internal:3000 --token "$T" --name devops-runner
unset T
```
`.runner` 파일에 러너 토큰이 저장된다. 열어서 공유하거나 커밋하지 않는다.

### 3-4. 서비스 (VM 의 파일 그대로)
`/etc/systemd/system/act_runner.service`
```ini
[Unit]
Description=Gitea Actions runner (devops-runner)
After=network-online.target docker.service
Wants=network-online.target
Requires=docker.service

[Service]
User=act_runner
Group=act_runner
WorkingDirectory=/opt/act_runner
ExecStart=/usr/local/bin/act_runner --config /opt/act_runner/config.yaml daemon
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now act_runner
systemctl status act_runner --no-pager
journalctl -u act_runner -n 20 --no-pager
```
**확인**: 서비스가 `active (running)` 이고 Gitea 러너 목록에 `devops-runner` 가 대기(초록) 상태로 보인다.

## 4. Secrets 등록

Gitea → 레포 `docker-project` → **설정 → Actions → Secrets**

| 이름 | 값 |
|---|---|
| `HARBOR_USER` | `robot$gamenuri+ci` |
| `HARBOR_PASSWORD` | 로봇 시크릿 |
| `DEPLOY_SSH_KEY` · `DEPLOY_KNOWN_HOSTS` | 자동 배포용 (10장). 변수: node0 `DEPLOY_HOST` · `DEPLOY_USER` · `ZAP_TARGET`, Swarm 은 앞에 `SWARM_`. 켜진 환경은 CI 가 감지 |
| `SLACK_WEBHOOK_URL` | Slack `#ci-cd` Incoming Webhook (13장). 없으면 알림만 건너뛴다 |

## 5. main 필수 검사

레포 → **설정 → 브랜치 → `main` 규칙 → 상태 검사 필수**에 아래 4개를 넣는다.
`ci / test (pull_request)` · `ci / frontend-check (pull_request)` · `ci / syntax-check (pull_request)` · `ci / secret-scan (pull_request)` (12-15 `deploy.yml` → `ci.yml` 이름 변경 전에는 `deploy / …`)

보호 규칙은 job 이름으로 찾으므로 이 job 이름은 바꾸지 않는다. `docker-check` · `build` 는 필수가 아니다.

## 6. PR 검사 확인

작업 브랜치에서 아무 파일이나 고쳐 PR 을 올린다.

**확인**: `changes` 와 `secret-scan` 은 항상 돌고, 나머지는 바뀐 경로에 따라 돌거나 `Skipped` 다. 전부 초록이면 머지할 수 있다.

| 바꾼 것 | 추가로 도는 것 |
|---|---|
| Python 코드 | `test` |
| `frontend/` | `frontend-check` |
| `.sh` · `.yml` · `.json` | `syntax-check` |
| Dockerfile · requirements · `shared/` · 이미지에 복사되는 스크립트 | `docker-check` (해당 이미지만) |
| `.gitea/ci/images.sh` · `build-image.sh` · `.gitea/workflows/ci.yml` · `.dockerignore` | `docker-check` 9개 전부 (몇 분 걸린다). `.gitea/` 의 다른 파일은 빌드하지 않는다 |

`test` 잡이 하는 일: `ruff check .` → `ruff format --check .` → `pytest`(배포 도구 시험 `deploy/targets` 는 항상, 서비스 시험은 바뀐 것만).

- `ruff` 두 명령은 **줄을 나눠** 적는다. `set -e` 는 `A && B` 의 A 가 실패해도 멈추지 않아, 12/16 까지 오류 45건이 통과했다.
- 시험 도구는 `pytest` 하나다 (12/16 에 `unittest` 와 합침).

## 7. main 머지 확인

코드가 바뀐 PR 을 머지한다. (`docs/**` 만 바뀐 머지는 빌드하지 않는다)

**확인**
1. Actions 에서 `test` → `trivy-db` → `build` 9개가 초록, `deploy` 는 건너뜀. 바뀌지 않은 이미지의 `build` 는 초록이지만 첫 단계에서 건너뛴 것이다
2. Harbor `gamenuri/<바뀐 이미지>` 에 `sha-<머지 커밋 7자>` 가 있다 (이미지에 들어가는 파일이 안 바뀐 머지는 `sha-` 가 생기지 않는다)

## 8. 릴리스 태그 확인

PowerShell 5 는 `&&` 가 안 되므로 한 줄씩 친다.
```powershell
git switch main
git pull --rebase origin main
git tag backend/1.0.0
git push origin backend/1.0.0
```
**확인**: `release.yml` 실행이 생기고, Harbor 의 한 이미지에 `1.0.0` · `1.0` · `1` · `sha-<7자>` 가 붙는다. 태그는 **main 의 머지 커밋**에 붙인다 (PR 브랜치 커밋에 붙이면 승격하지 못하고 새로 빌드한다).
⚠️ 9장의 불변 규칙 때문에 **`X.Y.Z` 태그가 붙은 이미지는 지울 수 없다.** 시험 삼아 만들지 않는다.
자세한 사용법: [`docs/runbooks/release-tags.md`](../../runbooks/release-tags.md)

## 9. Harbor 태그 정책

`gamenuri` 프로젝트 → **정책**

### 9-1. 불변 (TAG IMMUTABILITY → 규칙 추가)
저장소 `**`, 태그 `[0-9]*.[0-9]*.[0-9]*`
**확인**: `X.Y.Z` 태그 옆에 `Immutable` 표시. (같은 번호를 다시 push 해서 막히는지는 시험하지 않았다)

**12/15 알게 된 것**: 불변은 태그 이름이 아니라 **이미지(artifact) 단위**로 판단한다. 승격 릴리스가 `1.0.2` 를 올린 뒤 같은 이미지의 `sha-3335078` 을 다시 push 하자 `412 Precondition Failed` (ai-monitor 1.0.1~1.0.3 실패). `sha-` 자체는 규칙에 안 걸리지만 `X.Y.Z` 가 붙은 이미지라 막힌 것. → 승격 원본 `sha-` 는 다시 올리지 않게 고침 (#127)

### 9-2. 보관 (태그 보관 → 규칙 추가, 하나라도 걸리면 보관)
| 저장소 | 태그 | 보관 |
|---|---|---|
| `**` | `*.*.*` | 항상 |
| `**` | `**` | 가장 최근에 push 한 5개 (12/15 20 → 5) |

1. **모의 테스트**를 누르고, 저장소별 로그에서 `DEL` 로 표시된 태그를 확인한다.
2. Schedule: **사용자 정의 cron `0 0 21 * * 3`** (Harbor cron 은 `초 분 시 일 월 요일` 6자리 · UTC → 수 21:00 UTC = 매주 **목 06:00 KST**, 발표(금) 전날 새벽). 화면에 `다음 예약 시간` 이 KST 로 보인다.
3. **관리 → 정리 → 가비지 컬렉션**: 일정 `0 0 22 * * 3` (목 07:00 KST, 보관 1시간 뒤), "태그 없는 아티팩트 삭제 허용" 켬. 보관은 태그만 지우고 디스크는 GC 가 비운다. GC 는 2시간 보호 기간이 있어 방금 지운 것은 다음 GC 에서 비워진다.

**12/15 첫 정기화 기록**: 모의 테스트(#560) → 즉시 실행(#562) → 사용량 **4.84GiB → 2.45GiB**. 이어서 GC 즉시 실행(#564): blob 1112개 · manifest 316개 삭제, **디스크 3.02GiB 확보**.
| 저장소 | 보관/전체 |
|---|---|
| kafka-connect | 20/43 |
| ai-monitor | 20/45 |
| frontend | 21/45 (최근 20 + 옛 `X.Y.Z` 하나) |
| monstache | 20/30 |
| elasticsearch | 2/2 |

같은 날 `X.Y.Z` 없는 이미지가 여전히 많아(저장소마다 20개) 개수를 **5개**로 줄이고 다시 보관 실행 · GC 를 돌렸다.

서버가 쓰는 `sha-` 태그가 최근 5개 밖이면 지워질 수 있다. 서버는 `X.Y.Z` 로 띄운다 (deploy/README).

## 10. 배포 (릴리스 태그 → 자동)

결정(12/15, `docs/decisions.md`): **릴리스 태그만, 그 이미지 하나만, 켜져 있는 환경 하나에** 자동 배포한다. 설정 · 시험 순서는 [`docs/runbooks/auto-deploy.md`](../../runbooks/auto-deploy.md).

- 흐름: `backend/1.0.1` push → `release.yml` `release`(승격 · Trivy · push) → `deploy` → SSH(강제 명령) → 서버의 `gamenuri-auto-deploy backend 1.0.1` → 교체 · 확인 · 실패 시 되돌림
- 대상: `target` job 이 켜져 있는 환경을 감지 (node0 `:8081` · Swarm `:8080` 의 `/nginx-health`) → node0 이면 `DEPLOY_HOST`, Swarm 이면 `SWARM_DEPLOY_HOST`(mgr1). 환경을 바꿔도 변수는 그대로
- 옛 `deploy.yml`(지금 `ci.yml`) 의 `deploy` job(main 머지 → Swarm, `if: false`)은 지웠다
- [x] 배포 설정을 실제 VM 에 맞춤 (#106 구조 · #110 이미지별 태그)
- [x] 수동 배포 (node0 1.0.0 재배포, node0 워크북 11장)
- [ ] 자동 배포 시험 4가지 (runbook 3장) — node0
- [ ] 자동 배포 시험 4가지 — Swarm (최종 이전 뒤)

## 11. 자주 나는 문제 (실제로 겪은 것)

| 증상 | 원인 | 조치 |
|---|---|---|
| `trivy-db` 가 `i/o timeout` 뒤 `Trivy DB 가 여전히 비어 있다` | devops VM `/etc/hosts` 의 Harbor 주소가 옛 것 (DB 문제가 아니다) | hosts 를 `192.168.0.240` 으로 |
| 태그를 push 해도 실행이 안 생김 | `deploy.yml` 의 `on.push` 에 `branches` · `tags` · `paths-ignore` 를 같이 둠 (원인 미확인) | 태그는 `release.yml` 로 분리 (적용됨) |
| main 과 릴리스의 결과가 다름 | 두 워크플로에 설정이 복사돼 있었음 | `.gitea/ci/` 스크립트 한 곳만 고친다 (적용됨) |
| 워크플로 YAML 파싱 오류 | step 이름에 `: ` | 콜론을 뺀다 |
| Windows 에서 `deploy/targets` 시험이 `cp949` 오류 | 인코딩 | `PYTHONUTF8=1` |
| Python 이미지 빌드가 15초 → 1~2분, 로그 첫 줄 `DEPRECATED: The legacy builder…` (12/14) | VM 에 `docker-buildx` 가 없어 구형 빌더로 돎. Docker 29 containerd 저장소에서 캐시를 못 찾아 매번 새로 빌드 | `apt install docker-buildx` (12장). 다음 main 빌드부터 backend 1분 43초 → 16초 |
| 릴리스가 성공인데 `deploy` · `zap` 이 "Has been skipped" (12/16 #419 `ai-monitor/1.0.13`) | node0 노출 포트 방화벽(`host-publish-firewall.sh compose`)이 8081 을 `EDGE_IP`(.244)에서만 받아 runner(devops .240)의 `/nginx-health` 감지가 DROP → `env=none` | 스크립트에 `CI_SRC` (#173) · 재부팅 뒤에도 유지하는 `gamenuri-publish-firewall.service` (#174). 확인: devops 에서 `curl … :8081/nginx-health` → 200 |
| 배포가 `412 Precondition Failed` 로 pull 실패 (12/17 `frontend/1.0.3`) | Harbor 정책이 pull 을 막음. 화면에는 취약점이 없다고 떴고 원인은 확인 못 함 (검사가 끝나기 전에 받았을 가능성) | 서버는 이전 버전 그대로다. Harbor 에서 검사 상태를 확인하고 배포를 다시 실행. 이후 `frontend:1.0.3` 배포 확인 |
| `build` 가 `unknown flag: --provenance` | buildx 가 빠짐 (구형 빌더) | 위와 같음 |
| devops VM 디스크 94% (12/14) | ① push 한 이미지가 로컬에 계속 남음 ② 구형 빌더의 태그 없는 중간 이미지 ③ 옛 형식 태그(`main` · 40자리 sha) 152개는 자동 정리 대상이 아님 | ① push 때 최신 3개만 남김 ② BuildKit + 정리 타이머 (12장) ③ 한 번 손으로 지움 (아래) |
| ZAP 검사 때마다 devops CPU 과부하 경보 (12/17, 4코어) | ZAP 컨테이너가 Gitea · Harbor 와 같은 VM 에서 CPU 를 제한 없이 씀 | `zap-baseline.sh` 에 `--cpus 2` (`ZAP_CPUS` 로 변경, #202). 직후 검사 3분 38초 성공 · 경보 없음 (1회 확인) |

## 12. 러너 디스크 정리

러너는 이미지를 빌드할 때마다 devops VM 디스크를 쓴다. Harbor · Gitea 가 같은 디스크라 **꽉 차면 셋 다 멈춘다.**
12/14 에는 정리하지 않은 CI 이미지가 350개 · 28GB 까지 쌓여 사용률이 94% 가 됐다.

> **BuildKit 필수.** Ubuntu `docker.io` 에는 buildx 가 없어 `docker build` 가 구형 빌더로 돈다.
> 구형 빌더는 Docker 29 의 containerd 저장소에서 캐시를 못 찾아 매번 새로 빌드하고(Python 이미지 15초 → 1~2분),
> 태그 없는 중간 이미지를 남긴다. 러너 VM 에 한 번 설치한다:
> ```bash
> sudo apt install -y docker-buildx
> docker buildx ls        # default * docker … running … BUILDKIT v0.26.x
> ```
> 빌드 로그 첫 줄이 `DEPRECATED: The legacy builder…` 이면 buildx 가 빠진 것이다.

| 쌓이는 것 | 정리 | 언제 |
|---|---|---|
| CI 가 push 한 `sha-` 이미지 | 이미지마다 최신 3개만 남김 (`.gitea/ci/build-image.sh` 의 push) | 빌드할 때마다 |
| 태그 없는 이미지(24시간) · 빌드 캐시(72시간 안 씀, 최대 6GB) | 아래 타이머 | 3시간마다, 항상 |
| 러너에 남은 옛 릴리스 이미지 `X.Y.Z` · `X.Y` · `X` | 아래 타이머 (이미지마다 최신 3개 버전만 남김) | 3시간마다, 항상 |
| Harbor 저장소 | 보관 규칙 → GC (9장) | 매주 목 06:00 보관 · 07:00 GC (KST) |

최근 캐시는 다음 빌드를 빠르게 하므로 남긴다 (12/16 에 로컬 이미지를 한꺼번에 지웠더니 다음 빌드가 5분 넘게 걸렸다).
70% 이상이면 캐시는 24시간 · 이미지는 1시간 지난 것까지, 90% 이상이면 안 쓰는 것 전부를 지운다. 그 뒤에도 90% 이상이면 타이머가 실패로 끝난다.
(12/14~15 는 매일 04:00 · 80% 이상일 때만이었는데 12/16 에 82% 가 됐다. 같은 날 나이 기준만으로 바꿨더니,
하루에 몰아 빌드한 캐시 15GB 는 하나도 안 걸려 89% 가 됐다 → 크기 상한 6GB 를 더했다. 손으로 비우니 63%)

### 12-1. 설치
레포의 `devops/maintenance/` 세 파일을 devops VM 으로 옮긴 뒤:
```bash
sudo install -m 755 docker-cache-gc.sh /usr/local/sbin/docker-cache-gc
sudo install -m 644 docker-cache-gc.service docker-cache-gc.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now docker-cache-gc.timer
```

### 12-2. 확인
```bash
systemctl list-timers docker-cache-gc.timer        # NEXT 가 다음 01 · 04 · … · 22시
sudo systemctl start docker-cache-gc.service        # 지금 한 번 (끝에 "사용률 …% → …%")
journalctl -u docker-cache-gc -n 20 --no-pager
```
`systemctl status docker-cache-gc` 가 `failed` 이면 정리로도 부족한 것이다. `docker system df` 로 원인을 본다.

### 12-3. 손으로 정리할 때
```bash
docker system df                                 # Build Cache 줄 = BuildKit 캐시
docker builder prune -f --filter "until=72h"     # 오래된 빌드 캐시만
docker image prune -f --filter "until=72h"       # 오래된 태그 없는 이미지만
docker builder prune                             # 빌드 캐시 전부 (다음 빌드가 한 번 느려진다)
```
- 옛 형식 태그(12/13 이전 `main` · 40자리 sha)는 자동 정리가 안 된다. 남아 있으면 한 번만 지운다:
  ```bash
  docker images --format '{{.Repository}}:{{.Tag}}' | grep '/gamenuri/' | grep -E ':(main|[0-9a-f]{40})$' | xargs -r docker rmi
  ```
- `docker image prune -a` 는 쓰지 않는다. CI 가 쓰는 기반 이미지까지 지워진다.
- `docker volume prune` · `docker system prune --volumes` 는 쓰지 않는다. 컨테이너에 안 붙은 볼륨의 데이터가 지워진다.
- 기준(70% · 90% · 24시간 · 72시간 · 6GB · 3개)은 판단으로 정했다. 2~3주 journal 을 보고 조정한다 (`CACHE_GC_WARN` · `CACHE_GC_CRIT` · `CACHE_GC_KEEP_RELEASES` · `CACHE_GC_CACHE_MAX`).

## 13. Slack 알림 (#ci-cd)

모두 워크플로가 `.gitea/ci/slack-notify.sh` 로 **한 줄씩** 보낸다. (Gitea 1.22 웹훅은 Actions 결과를 못 보내고, 기본 Slack 웹훅은 PR 본문 전체를 붙여 읽기 어려웠다 → 12/15 웹훅을 지우고 `pr-notify.yml` 로 바꿈)

| 무엇 | 어떻게 | 언제 |
|---|---|---|
| PR 열림 · 다시 열림 · 머지/닫힘 · 승인/변경 요청 | `pr-notify.yml` → `.gitea/ci/pr-notify.sh` | 🆕 PR #141 제목 — 작성자 · ✅ 승인 · ❌ 변경 요청 · 🔀 머지 (리뷰 코멘트 · 편집 · 커밋 추가는 안 보냄) |
| 릴리스 결과 | `release.yml` → `.gitea/ci/slack-notify.sh` | ✅ 배포 완료 + ZAP 요약 · ⚠ ZAP 실패 · ❌ 릴리스/배포 실패 · 📦 켜진 환경 없음 |
| main 검사 · 빌드 실패 | `ci.yml` (test · build 잡의 마지막 단계, `failure()`) | 실패할 때만. 매주 빌드(새 베이스)의 Trivy CRITICAL 도 여기로 |
| 매일 ZAP 실패 | `zap.yml` | 실패할 때만 |

- 주소는 Secret `SLACK_WEBHOOK_URL` 에만 둔다 (레포 · 로그에 남기지 않음 — 스크립트가 curl 설정을 stdin 으로 넘긴다).
- 알림이 실패해도 job 은 실패하지 않는다. 검사 · 빌드 결과는 PR 에서 보내지 않는다 (PR 알림은 `pr-notify.yml` 만).
- 결과 알림은 끝의 `실행 #N` 링크로 바로 로그를 연다 (PR 알림은 `NO_RUN_LINK=1` 로 링크 없이 PR 로만).

**(지움) Gitea 웹훅 #1** — 처음엔 Gitea 기본 Slack 웹훅으로 PR 알림을 보냈다. PR 열림 알림에 본문 전체가 붙어 읽기 어려워 `pr-notify.yml` 로 바꾸고 웹훅은 지웠다. 당시 설정:
| 이벤트 | 켬? | 이유 |
|---|---|---|
| 끌어오기 요청 (열림 · 닫힘/머지 · 다시 열림 · 편집) | 켬 | |
| Pull Request Reviewed (승인 · 거부 · 리뷰 코멘트) | 켬 | |
| 생성 (브랜치 · 태그) | 끔 | 브랜치 만들 때마다 와서 시끄럽다. 태그는 release.yml 결과 알림이 대신한다 |
| 푸시 · Pull Request Synchronized | 끔 | PR 에 커밋할 때마다 온다 |
| Actions 결과 | (없음) | Gitea 1.22 웹훅 이벤트 목록에 없다 → 워크플로의 `slack-notify.sh` |

- 화면의 **"전달 시험"** 버튼을 눌러도 "최근의 Deliveries" 에 아무것도 안 생겼다 (PR 제목 편집 때처럼 화면 JS 문제로 보임). API(`POST …/hooks/1/tests`)는 비밀번호 인증이 401 이라 못 썼다 → 실제 PR 을 열어 시험했다 → **`#ci-cd` 에 알림 옴** (웹훅 정상, 버튼만 문제).

## 부록 A. CI 가 쓰는 파일과 규칙

| 파일 (`.gitea/ci/`) | 하는 일 |
|---|---|
| `images.sh` | 베이스 이미지 · Trivy 버전 · 이미지 ↔ Dockerfile 목록. **버전은 여기서만 올린다** |
| `build-image.sh` | `login` · `build` · `promote` · `trivy-report` · `trivy-gate` · `push` · `check` · `parse-tag` |
| `trivy-db.sh` | Trivy DB 를 받고, 취약한 이미지로 DB 가 비어 있지 않은지 확인 |
| `check_syntax.py` · `check_secrets.py` | PR 의 문법 · 비밀 검사 |

- Trivy 는 **수정판이 있는 CRITICAL** 만 막고, HIGH 는 보고만 한다.
- `python-service.Dockerfile` 은 `requirements.txt` 설치 → `shared/` → 서비스 소스 순서다 (캐시). `shared` 설치에 `--no-deps` 를 쓰지 않는다.
- 새 `COPY` 경로를 만들면 `.dockerignore` 와 `ci.yml` 의 `paths-ignore` 를 확인한다.
- main 머지는 **바뀐 이미지만** 빌드한다 (배포 태그는 이미지별: `BACKEND_TAG` · `FRONTEND_TAG` …). Dockerfile 에 새 `COPY` 경로를 넣으면 `ci.yml` 의 `changes` 판정에도 넣는다. 빠뜨리면 그 머지에서 `sha-` 가 생기지 않는다.
- Trivy DB 문제와 속도 개선(12/9): [`ci-개선-작업기록-2026-12-09.md`](ci-개선-작업기록-2026-12-09.md)
