# 3. CI/CD (담당: 한예찬)

## 0. 이 워크북으로 만드는 것

devops 의 Gitea 에 러너를 붙여 **PR 검사 → main 머지 때 바뀐 이미지만 빌드 · Trivy · Harbor push → 릴리스 태그로 승격 → 켜져 있는 환경에 자동 배포 → 웹 검사(ZAP) → Slack 알림** 까지 이어지게 한다.

| 언제 | 워크플로 | 하는 일 |
|---|---|---|
| PR | `ci.yml` | 비밀 검사(항상) + 바뀐 경로만: Python 검사 · frontend 빌드 · 문법 검사 · 이미지 빌드 시험 |
| main 머지 | `ci.yml` | `test` → `trivy-db` → `build`(바뀐 이미지만) → Harbor 에 `sha-<7자>` |
| 태그 `<이미지>/X.Y.Z` | `release.yml` | `sha-` 이미지를 `X.Y.Z` · `X.Y` · `X` 로 **승격** → Trivy → 자동 배포 → ZAP |
| 매주 월 05:00 KST | `ci.yml` | 9개 전부 새 베이스로 빌드 · Trivy (push 안 함) |
| 매일 | `secret-history.yml` · `zap.yml` | git 기록 전체 비밀 검사 · ZAP 웹 검사 |

이미지 9개: `backend` · `collector` · `refiner` · `ai-monitor` · `frontend` · `kafka-connect` · `ops-tools` · `cadvisor` · `monstache` (목록 기준 `.gitea/ci/images.sh`).

**왜 이렇게 했나 (결정 12/15)**
- **빌드는 한 번, 릴리스는 승격.** 같은 코드를 두 번 빌드하면 "시험한 이미지" 와 "배포한 이미지" 가 달라질 수 있다.
- **자동 배포는 릴리스 태그만, 그 이미지 하나만, 켜져 있는 환경 하나에.** main 머지는 배포하지 않는다 → 문서 PR 이 서비스에 영향을 주지 않는다.

## 1. 러너 설치 (devops, systemd 서비스)

러너는 컨테이너가 아니라 **VM 에 직접** 설치했다. job 이 VM 의 hosts · 신뢰 인증서 · Docker 를 그대로 쓴다.
```
kevin@devops:~$ sudo apt-get install -y git nodejs docker-buildx
kevin@devops:~$ docker buildx ls
> default * docker … running … BUILDKIT v0.26.x
<- BuildKit 필수. 없으면 구형 빌더로 돌아 캐시를 못 쓰고(15초 → 1~2분) --provenance 에서 실패한다
kevin@devops:~$ sudo useradd -r -m -d /opt/act_runner -s /bin/bash -G docker act_runner
kevin@devops:~$ sudo curl -fsSL -o /usr/local/bin/act_runner https://dl.gitea.com/act_runner/0.2.11/act_runner-0.2.11-linux-amd64
kevin@devops:~$ sudo chmod +x /usr/local/bin/act_runner
```
설정 `/opt/act_runner/config.yaml` 의 핵심:
```
> capacity: 2            <- 동시에 도는 job 수. VM 8GB 에 Harbor · Gitea 가 같이 있다
> labels: self-hosted:host
```
```
# Gitea 조직 → 설정 → Actions → Runners 에서 등록 토큰 복사
kevin@devops:/opt/act_runner$ read -rsp "등록 토큰: " T; echo
kevin@devops:/opt/act_runner$ sudo -u act_runner act_runner register --no-interactive --config config.yaml \
    --instance https://git.gamenuri.internal:3000 --token "$T" --name devops-runner; unset T
kevin@devops:~$ sudo systemctl enable --now act_runner
<- Gitea 러너 목록에 devops-runner 가 초록(대기)으로 보이면 성공
```

## 2. Secrets · 필수 검사

레포 → 설정 → Actions → Secrets: `HARBOR_USER` · `HARBOR_PASSWORD` · `DEPLOY_SSH_KEY` · `DEPLOY_KNOWN_HOSTS` · `SLACK_WEBHOOK_URL`
변수: `DEPLOY_HOST` · `DEPLOY_USER` · `ZAP_TARGET` (node0), 앞에 `SWARM_` 을 붙인 것 (Swarm)

main 규칙 → **상태 검사 필수** 6개 (승인 1명 · 직접 push 금지와 같은 규칙):

| 필수 검사 | 이유 |
|---|---|
| `changes` | 어떤 검사를 돌릴지 정한다. 실패하면 나머지가 건너뛰어져 검사 없이 머지될 수 있다 |
| `test` | `ruff check` → `ruff format --check` → `pytest` |
| `frontend-check` | frontend 컴파일 오류 |
| `syntax-check` | 쉘 · YAML · JSON 오류는 배포 때에야 드러난다 |
| `secret-scan` | 비밀이 한 번 머지되면 git 기록에 남아 키를 다시 발급해야 한다 |
| `docker-check` | Dockerfile · requirements 오류를 머지 전에 |

<- 대상 파일이 안 바뀐 검사는 건너뛰고 success 로 보고되므로 필수로 걸어도 다른 PR 을 막지 않는다.
<- `ruff` 두 명령은 줄을 나눠 적는다. `set -e` 는 `A && B` 의 A 실패에서 멈추지 않아 12/16 까지 오류 45건이 통과했다.

## 3. 릴리스 태그 · 자동 배포

```
PS> git switch main
PS> git pull --rebase origin main
PS> git tag backend/1.0.1
PS> git push origin backend/1.0.1
<- 태그는 main 의 머지 커밋에. PR 브랜치 커밋에 붙이면 승격할 sha- 가 없어 새로 빌드한다
```
흐름: `release`(승격 · Trivy · push) → `target`(켜진 환경 감지: node0 `:8081` · Swarm `:8080` 의 `/nginx-health`) → `deploy`(SSH 강제 명령 → 서버의 `gamenuri-auto-deploy backend 1.0.1` → 교체 · 확인 · 실패 시 되돌림) → `zap` → Slack.

```
# 롤백도 같은 명령 (mgr1)
kevin@mgr1:~$ sudo gamenuri-auto-deploy frontend 1.0.3
> 배포 완료 … 1.0.5 → 1.0.3
<- docker service rollback 도 화면은 돌아가지만 서버 env 파일의 태그가 남아 다음 deploy.sh 때 새 버전이 다시 뜬다
```

## 4. Harbor 태그 정책

| 정책 | 값 | 이유 |
|---|---|---|
| 불변 | 태그 `[0-9]*.[0-9]*.[0-9]*` | 릴리스 번호는 한 번만. **같은 번호를 다시 쓸 수 없다** (시험 삼아 만들지 않는다) |
| 보관 | `X.Y.Z` 항상 + 그 밖은 저장소마다 최근 5개 | 매주 목 06:00 KST |
| GC | 매주 목 07:00 KST | 보관은 태그만 지우고 디스크는 GC 가 비운다. 첫 실행 4.84GiB → 2.45GiB |

<- 불변은 **이미지 단위** 로 판단한다. `X.Y.Z` 가 붙은 이미지의 `sha-` 를 다시 push 하면 `412` 로 막힌다 (12/15 ai-monitor 릴리스 실패 원인).

## 5. 러너 디스크 관리

12/14 에 CI 이미지 350개 · 28GB 가 쌓여 devops 디스크가 **94%** 가 됐다. Harbor · Gitea 와 같은 디스크라 꽉 차면 셋 다 멈춘다.

| 쌓이는 것 | 정리 |
|---|---|
| CI 가 push 한 `sha-` 이미지 | push 때 이미지마다 최신 3개만 남김 (`build-image.sh`) |
| 태그 없는 이미지 · 빌드 캐시 | `docker-cache-gc.timer` 3시간마다: 24시간 · 72시간 · 캐시 상한 6GB, 70% · 90% 넘으면 더 지움 |

```
kevin@devops:~$ systemctl list-timers docker-cache-gc.timer
kevin@devops:~$ journalctl -u docker-cache-gc -n 20 --no-pager
> 사용률 82% → 63%
<- docker image prune -a · docker volume prune 은 쓰지 않는다 (기반 이미지 · 데이터가 지워진다)
```

## 6. 웹 검사(ZAP) · Slack

- **OWASP ZAP baseline**(수동 검사): 자동 배포 직후 + 매일 04:30 KST, 켜진 환경을 자동 감지. PR 에서는 돌리지 않는다(배포 전 코드는 대상이 아님). ZAP 이 devops CPU 를 다 써 경보가 나서 `--cpus 2` 로 묶었다.
- **Slack `#ci-cd`**: PR 열림 · 승인 · 머지는 `pr-notify.yml` 이 한 줄로, 릴리스 결과(✅ 배포 + ZAP 요약 · ❌ 실패) · main 빌드 실패는 `slack-notify.sh`. 웹훅 주소는 Secret 에만.

## 7. 최종 체크리스트

- [x] 러너 active · 필수 검사 6개
- [x] main 머지 → 바뀐 이미지만 `sha-` push
- [x] 릴리스 태그 → 승격 → node0 · Swarm 자동 배포 (Swarm: backend 1.0.3 → 1.0.5 롤링 업데이트)
- [x] Harbor 불변 · 보관 · GC 일정, 러너 정리 타이머
- [x] ZAP · Slack 알림

## 8. 막힐 때

| 증상 | 원인 | 조치 |
|---|---|---|
| `trivy-db` 가 `i/o timeout` | devops hosts 의 Harbor 주소가 옛 것 | hosts 를 `.240` 으로 |
| 태그를 push 해도 실행이 안 생김 | 한 워크플로에 branches · tags · paths-ignore 를 같이 둠 | 태그는 `release.yml` 로 분리 |
| 릴리스는 성공인데 deploy 가 skipped (`env=none`) | node0 방화벽이 runner(.240)의 감지 요청을 막음 / Gitea 변수 끝에 줄바꿈 | 방화벽에 CI 출발지 허용(#173 · #174) / 값 다시 입력 · 공백 제거 |
| 배포가 `412 Precondition Failed` 로 pull 실패 | Harbor 가 취약 이미지 pull 을 막음 | 새 릴리스(베이스 갱신)로 다시 |
| 빌드 로그 첫 줄 `DEPRECATED: The legacy builder` | buildx 없음 | `apt install docker-buildx` |

> 더 자세한 원본: [`../한예찬/WORKBOOK-cicd-구축.md`](../한예찬/WORKBOOK-cicd-구축.md) · [`../../runbooks/release-tags.md`](../../runbooks/release-tags.md) · [`../../runbooks/auto-deploy.md`](../../runbooks/auto-deploy.md) · [`../../runbooks/zap.md`](../../runbooks/zap.md)
