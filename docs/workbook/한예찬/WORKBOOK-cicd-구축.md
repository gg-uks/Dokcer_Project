# 겜누리 CI/CD 구축 워크북 (2026-12-14 상태 기준)

Gitea Actions 로 검사 → 이미지 빌드 → Trivy → Harbor push 까지 만든 상태와, 만들면서 겪은 문제를 정리했다.
Gitea 는 [`WORKBOOK-gitea-구축.md`](WORKBOOK-gitea-구축.md), Harbor 는 [`WORKBOOK-harbor-구축.md`](WORKBOOK-harbor-구축.md)를 먼저 따른다.
Trivy DB 문제와 CI 속도 개선(12/9)은 [`ci-개선-작업기록-2026-12-09.md`](ci-개선-작업기록-2026-12-09.md)에 있다.
설정의 기준은 레포의 파일이고, 이 문서는 왜 그렇게 됐는지와 확인 방법을 적는다.

---

## 0. 완성된 모습

| 시점 | 워크플로 | 도는 것 |
|---|---|---|
| PR | `deploy.yml` | 비밀 검사(항상) · 바뀐 경로만: Python 검사 · frontend 빌드 · 문법 검사 · 이미지 빌드 시험(`docker-check`) |
| main 머지 | `deploy.yml` | `test` → `trivy-db` → `build` 7개 → Harbor push (`sha-<7자>`) |
| Git 태그 `<이미지>/X.Y.Z` | `release.yml` | 그 이미지만 빌드 · Trivy · push (`X.Y.Z` · `X.Y` · `X` · `sha-<7자>`) |
| 매일 18:00 UTC | `secret-history.yml` | git 기록 전체 비밀 정보 검사 |
| 배포 | – | **꺼져 있음** (`deploy` job `if: false`). 6장 |

- 이미지 7개: `backend` · `collector` · `refiner` · `ai-monitor` · `frontend` · `kafka-connect` · `ops-tools`
- `docs/**` 등만 바뀐 머지는 main 에서 빌드하지 않는다 (`deploy.yml` 의 `paths-ignore`)
- `main` 보호: PR 필수 · 승인 1명 · 필수 검사 `test` · `frontend-check` · `syntax-check` · `secret-scan` (`docker-check` 는 필수가 아니다)

## 1. 러너 (devops VM)

`devops/docker-compose.yml` 의 `runner` (act_runner 0.2.11) + `devops/runner-config.yaml`.

- 라벨 `self-hosted:host`, 동시 job 2개
- 내부 CA 를 러너와 job 컨테이너에 마운트, `git.` · `harbor.gamenuri.internal` → `192.168.0.240`
- Secrets: `HARBOR_USER`(`robot$gamenuri+ci`) · `HARBOR_PASSWORD`

**devops VM 의 `/etc/hosts` 도 `192.168.0.240` 이어야 한다.** 러너 설정만 맞고 VM 의 hosts 가 옛 주소(`192.168.56.10`)이면
`trivy-db` 가 `dial tcp … i/o timeout` 뒤 `Trivy DB 가 여전히 비어 있다` 로 실패한다 (12/13 실제). 메시지만 보면 DB 문제처럼 보인다.
```bash
grep gamenuri /etc/hosts
curl https://harbor.gamenuri.internal:8443/api/v2.0/ping     # Pong
```

## 2. CI 가 쓰는 파일 (`.gitea/`)

| 파일 | 하는 일 |
|---|---|
| `ci/images.sh` | 베이스 이미지 · Trivy 버전 · 이미지 ↔ Dockerfile 목록. **버전은 여기 한 곳에서만 올린다** |
| `ci/build-image.sh` | `login` · `build` · `trivy-report` · `trivy-gate` · `push` · `check` · `parse-tag` |
| `ci/trivy-db.sh` | Trivy DB 를 받고, 취약한 이미지로 DB 가 비어 있지 않은지 확인 |
| `ci/check_syntax.py` · `ci/check_secrets.py` | PR 의 문법 · 비밀 검사 |

**왜 한 곳으로 모았나**: `deploy.yml` 과 `release.yml` 에 같은 설정이 복사돼 있어 두 번 어긋났다 (Kafka 이미지 버전, Trivy 옵션).
Gitea 1.22 는 재사용 워크플로를 지원하지 않는 것으로 보고 스크립트로 뺐다.

- Trivy 는 **수정판이 있는 CRITICAL** 만 막는다. HIGH 는 보고만 한다.
- `build` job 이름과 필수 검사 job 이름은 바꾸지 않는다 (보호 규칙이 이름으로 찾는다).
- YAML 의 step 이름에 `: ` 를 넣으면 파싱이 깨진다.

## 3. 이미지 태그

| 상황 | 태그 |
|---|---|
| main 머지 | `sha-<7자>` 만. `main` · 40자리 sha 태그는 만들지 않는다 |
| Git 태그 `backend/1.0.0` | `1.0.0` · `1.0` · `1` · `sha-<7자>` |

- 팀원용 사용법: [`docs/runbooks/release-tags.md`](../../runbooks/release-tags.md)
- **태그 릴리스를 `release.yml` 로 뺀 이유**: `deploy.yml` 의 `on.push` 에 `branches` · `tags` · `paths-ignore` 를 같이 두었더니
  태그를 push 해도 실행이 생기지 않았다 (`backend/0.0.1` · `0.0.2`). 원인은 확인하지 못했다.
- 실제로 릴리스해 본 것은 `backend`(0.0.3) · `frontend`(0.0.1) 뿐이다.
- PowerShell 5 는 `&&` 가 안 된다. 태그 명령은 한 줄씩 실행한다 (붙여 쓰다가 작업 브랜치에 태그를 만든 적이 있다).

## 4. 이미지 빌드

- **레이어 순서** (`deploy/docker/python-service.Dockerfile`): 서비스 `requirements.txt` → `pip install` → `shared/` → 서비스 소스.
  `shared` 만 바뀌면 의존성을 다시 받지 않는다. `shared` 설치에 `--no-deps` 를 쓰면 안 된다 (pydantic 이 `shared` 를 통해서만 들어온다).
- **`.dockerignore`**: `docs` · `devops` · `dev` · `scripts` · `.gitea` 등 제외. 새 `COPY` 경로를 만들면 여기에 걸리는지 확인한다.
- python 서비스 · ops-tools 는 Alpine 이다 (12/14, #82).
- PR 에서 `.gitea/` 를 고치면 `docker-check` 가 7개를 차례로 빌드해 몇 분 걸린다.

## 5. Harbor 태그 정책 (`gamenuri` 프로젝트 → 정책)

**불변 규칙**: 저장소 `**`, 태그 `[0-9]*.[0-9]*.[0-9]*`
- `X.Y.Z` 태그가 붙은 이미지는 **삭제도 안 된다.** 시험용 `backend:0.0.3` · `frontend:0.0.1` 은 그래서 남아 있다.
- 같은 번호를 다시 push 하면 막히는지는 시험하지 않았다.

**보관 규칙** (하나라도 걸리면 보관, 12/14 변경)

| 저장소 | 태그 | 보관 |
|---|---|---|
| `**` | `*.*.*` | 항상 |
| `**` | `**` | 저장소마다 최근에 올린 20개 |

- `main` 태그를 항상 보관하던 규칙은 지웠다 (옛 취약 이미지가 계속 남는다). 5개는 하루 머지 수보다 적어 20개로 늘렸다.
- Schedule 은 **없음** (자동 삭제 안 함). 실행할 때는 **모의 테스트** → 로그의 `DEL` 확인 → 실행 순서.
- 12/14 에 옛 규칙(최근 5개)으로 한 번 실제 실행해 옛 `sha-` · 40자리 태그 이미지가 삭제됐다.
- 서버가 쓰는 `sha-` 태그가 최근 20개 밖이면 지워질 수 있으니 실행 전에 확인한다.
- 디스크는 **관리 → 정리(GC)** 를 돌려야 비워진다.

## 6. 배포 (아직 안 함)

결정(12/14, `docs/decisions.md`): 당분간 사람이 매니저에서 `deploy/deploy.sh sha-<7자>` 로 배포하고, 검증 뒤 `deploy` job 을 켠다.

- `deploy.sh` 는 `.env` 를 읽은 뒤 인자의 `TAG` 를 적용한다 (전에는 `.env` 가 인자를 덮어썼다). `TAG` 기본값 `main` 은 없앴다 (#80).
- 이미지 7개를 `TAG` 하나로 받으므로, 바뀐 이미지만 빌드하도록 고치면 배포가 깨진다.

**켜기 전에 할 일**
- [ ] 배포 설정을 실제 VM(`192.168.0.240~249`, `mgr1~3`)에 맞춘다: `deploy` job 의 SSH 대상(`app1`), `deploy/targets/render.py` 의 노드 IP, `deploy/network/hosts`
- [ ] `elasticsearch` 이미지를 Harbor 에 직접 올린다 (CI 가 만들지 않는다. 명령은 `deploy/README.md`, 버전은 `deploy/.env.example` 의 `ES_VERSION`)
- [ ] 수동 배포와 이전 `sha-` 로 되돌리기 확인
- [ ] 데이터 마운트 · 백업 복구 확인 ([`infra/backup/README.md`](../../../infra/backup/README.md))
- [ ] `DEPLOY_SSH_KEY` 등록, `known_hosts`, `if: false` 해제
- [ ] Harbor 로봇 계정 12/28 만료 전 연장

## 7. 확인

```bash
# 최신 main 의 CI 결과: Gitea → Actions 에서 build 7개가 초록
git log origin/main -1 --oneline
```
- Harbor `gamenuri/<이미지>` 에 그 커밋의 `sha-<7자>` 가 있다.
- Windows 에서 `deploy/targets` 시험은 `PYTHONUTF8=1` 로 돌린다 (안 그러면 cp949 오류).
