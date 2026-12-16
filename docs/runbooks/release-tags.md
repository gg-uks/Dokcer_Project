# 릴리스 태그 쓰는 법 (이미지에 버전 번호 붙이기)

이 문서는 팀원이 Git 태그로 Harbor 이미지에 버전 번호를 붙일 때 보는 안내입니다.
CI 설정은 `.gitea/workflows/release.yml` (infra 파트, 한예찬).

## 한눈에 보기

| 하고 싶은 일 | 방법 | Harbor 에 생기는 태그 |
|---|---|---|
| 평소 개발 | main 에 머지 (아무것도 안 해도 됨) | **그 머지로 바뀐 이미지만** `sha-<커밋 7자>` |
| 버전 번호 붙인 릴리스 | Git 태그 `<이미지>/X.Y.Z` 를 push | `X.Y.Z` · `X.Y` · `X` (main 때 만든 `sha-<7자>` 와 **같은 이미지**) |

- main 머지로는 `main`, 전체 sha 태그를 더 이상 만들지 않습니다. `sha-<7자>` 하나만 올라갑니다.
- 번호는 **사람이** Git 태그로 정하고, 이미지를 만들어 올리는 것은 **CI 가** 합니다.
- **빌드는 한 번, 릴리스는 승격** (12/15~): 릴리스는 이미지를 다시 빌드하지 않습니다. main 머지 때 만들어 Trivy 를 통과한 `sha-<7자>` 이미지에 번호 태그만 붙입니다(Trivy 는 한 번 더 돈다). 그래서 검사한 이미지와 배포하는 이미지가 같습니다.
  - 그 커밋에서 그 이미지가 바뀌지 않아 `sha-` 가 없으면, 릴리스가 예전처럼 그 커밋에서 빌드합니다. 실행 로그의 `승격` 단계에 어느 쪽이었는지 나옵니다.
- `sha-<7자>` 는 **그 머지로 바뀐 이미지에만** 생깁니다. 문서 · CI 설정 · 배포 설정만 바뀐 머지는 이미지를 만들지 않습니다. 매주 월 05:00 KST 에는 9개를 전부 새 베이스 이미지로 빌드해 Trivy 로 검사만 합니다 (Harbor 에는 올리지 않음).
- Harbor 불변 규칙은 `X.Y.Z` 태그에 걸려 있지만, 판단은 **이미지 단위**입니다. `X.Y.Z` 가 붙은 이미지는 다른 태그(`sha-`)도 다시 push 할 수 없습니다(412). 그래서 승격할 때 CI 는 Harbor 에서 받은 `sha-` 원본을 다시 올리지 않습니다.
- Harbor 는 매주 목 06:00 KST 에 옛 이미지를 정리합니다. `X.Y.Z` 가 붙은 이미지는 항상 남고, 그 밖은 저장소마다 최근 5개만 남습니다. 오래된 커밋에 태그를 붙이면 그 `sha-` 가 지워져 있을 수 있고, 그때는 릴리스가 다시 빌드합니다.
- 릴리스가 push 도중 실패하면 `X.Y.Z` 가 이미 올라갔을 수 있습니다. 같은 번호로 다시 돌리지 말고 **번호를 올려** 새 태그를 붙입니다 (12/15 ai-monitor 1.0.1~1.0.3 이 이렇게 실패 · 배포 안 됨).

## 릴리스하는 순서

1. 올릴 내용이 **main 에 머지**되어 있고, main 의 CI 가 **끝나서** 초록인지 본다. (CI 가 `sha-` 를 올리기 전에 태그를 push 하면 승격할 이미지가 없어 다시 빌드한다)
2. main 을 최신으로 받는다.
   ```powershell
   git switch main
   git pull --rebase origin main
   ```
3. main 의 맨 위 커밋(머지 커밋)에 태그를 만들고 push 한다. PR 브랜치의 커밋에 붙이면 승격할 이미지가 없다. (PowerShell 5 는 `&&` 를 못 쓰니 한 줄씩)
   ```powershell
   git tag backend/1.0.0
   git push origin backend/1.0.0
   ```
4. Gitea → Actions 에서 `release.yml` 실행이 생겼는지 본다 (제목 옆 라벨이 태그 이름). `trivy-db`, `release` 잡이 둘 다 초록이어야 한다.
5. Harbor → `gamenuri/<이미지>` 에서 태그를 확인한다. 예: `backend/1.0.0` 이면 `1.0.0` · `1.0` · `1` · `sha-<7자>`.

## 태그 이름 규칙

- 형식은 **`<이미지>/<숫자.숫자.숫자>`** 입니다. 예: `backend/1.0.0`, `refiner/0.3.12`
- 이미지 이름은 아래 중 하나만 됩니다.

  | 태그 앞부분 | 올라가는 이미지 |
  |---|---|
  | `backend` | `gamenuri/backend` |
  | `collector` | `gamenuri/collector` |
  | `refiner` | `gamenuri/refiner` |
  | `ai-monitor` | `gamenuri/ai-monitor` |
  | `frontend` | `gamenuri/frontend` |
  | `kafka-connect` | `gamenuri/kafka-connect` |
  | `ops-tools` | `gamenuri/ops-tools` |
  | `cadvisor` | `gamenuri/cadvisor` |
  | `monstache` | `gamenuri/monstache` |

- 한 번에 **이미지 하나만** 올라갑니다. 여러 이미지를 릴리스하려면 태그를 이미지마다 따로 만듭니다.
- `v1.0.0`, `1.0` 처럼 모양이 다르거나 모르는 이미지 이름이면 첫 단계에서 실패합니다 (정상 동작).
- 번호는 **한 번 쓴 번호를 다시 쓰지 않습니다.** 고칠 것이 있으면 번호를 올려서 새로 태그합니다 (`1.0.0` → `1.0.1`).
  Harbor 에는 `X.Y.Z` 태그에 **불변 규칙**이 걸려 있습니다 (Harbor 화면에서 `0.0.1` 에만 `Immutable` 표시가 붙은 것을 확인했습니다). 이 태그는 **덮어쓰기와 삭제가 모두 막힙니다.**
  같은 번호를 다시 push 하는 시험은 하지 않았으니, 규칙에 기대지 말고 번호를 올려서 쓰세요.
- `X.Y`, `X` 태그(예: `1.0`, `1`)는 별칭이라 불변이 아니고, 같은 줄기의 새 릴리스가 나오면 새 이미지로 **덮어써집니다.** 정확한 버전이 필요하면 `X.Y.Z` 나 `sha-<7자>` 를 쓰세요.
- 그래서 **시험용으로 `X.Y.Z` 태그를 만들면 Harbor 이미지를 지울 수 없습니다** (Git 태그만 지워집니다). 시험은 꼭 필요할 때만, 작은 이미지로 하세요.

## 알려진 제한

- 이미지 9개 모두 릴리스 태그로 한 번씩 올려 봤습니다 (2026-12-15, `1.0.0`, 아래 기록). 새 이미지를 추가하면 첫 릴리스 때 실행 결과를 꼭 확인하세요.
- Trivy 스캔은 **수정판이 있는 CRITICAL** 이 있으면 push 전에 멈춥니다 (HIGH 는 보고만 하고 멈추지 않습니다). 새 취약점이 생기면 이미지가 어느 날 갑자기 막힐 수 있습니다.
- Harbor 프로젝트의 **취약한 이미지 pull 차단** 정책은 CI 의 Trivy 기준과 따로입니다. 걸린 이미지는 `docker pull` 이 `412 Precondition Failed` 로 막히고, 릴리스는 승격 단계에서 `sha-` 를 못 받아 다시 빌드한 뒤 push 단계의 `sha-` 확인에서 412 로 실패합니다 (12/16 ai-monitor `1.0.9` · `1.0.10`). 번호를 올려도 같으므로, Harbor 에서 그 `sha-` 의 취약점 탭을 보고 이미지를 새로 빌드해 고친 뒤 다시 머지 → 릴리스합니다. 빌드 캐시에 묵은 패키지가 남지 않도록 `build-image.sh` 가 날마다 `APK_REFRESH`(UTC 날짜)를 넘겨 `apk upgrade` 단계를 다시 실행합니다.
- 별칭(`X.Y` · `X`) push 가 실패해도 릴리스는 멈추지 않고 경고(`::warning::`)만 남깁니다. 배포는 `X.Y.Z` 로 하므로 영향이 없고, 별칭이 옛 이미지에 남아 있으면 Harbor 에서 그 별칭 태그만 지우면 다음 릴리스 때 다시 붙습니다. `X.Y.Z` push 실패는 지금처럼 릴리스 실패입니다.
- 릴리스 실행은 `test` 잡을 돌리지 않습니다. 태그는 main 에서 이미 검사를 통과한 커밋에 붙이세요.
- 태그는 `release.yml` 이 들어 있는 커밋(main 의 `577f100` 이후) 이후의 커밋에만 쓸 수 있습니다.
- 릴리스가 성공하면 **켜져 있는 환경(node0 또는 Swarm)에 그 이미지가 자동 배포**됩니다. 켜져 있는 환경이 없으면 Harbor 에 올리기까지만 합니다. 설정 · 되돌리기: `docs/runbooks/auto-deploy.md`. 배포 뒤에는 OWASP ZAP 이 화면을 검사합니다 (`docs/runbooks/zap.md`).

## 버전으로 배포하기

배포 파일은 이미지마다 `<이미지>_TAG` 변수를 따로 받습니다. 주지 않은 이미지는 `deploy.sh` 인자 태그를 씁니다.

| 변수 | 이미지 |
|---|---|
| `BACKEND_TAG` · `COLLECTOR_TAG` · `REFINER_TAG` · `AI_MONITOR_TAG` · `FRONTEND_TAG` | 같은 이름 이미지 |
| `KAFKA_CONNECT_TAG` · `OPS_TOOLS_TAG` · `CADVISOR_TAG` · `MONSTACHE_TAG` | 같은 이름 이미지 (`-` 는 `_` 로) |

```bash
# Swarm (매니저에서)
TARGET_V2=1 ./deploy.sh 1.0.0                      # 9개 모두 1.0.0
BACKEND_TAG=1.0.1 TARGET_V2=1 ./deploy.sh 1.0.0    # backend 만 1.0.1
BACKEND_TAG=1.0.0 TARGET_V2=1 ./deploy.sh 1.0.0    # 문제가 있으면 backend 만 되돌리기

# node0 (Compose): deploy/.env.compose 에 TAG=1.0.0 · BACKEND_TAG=1.0.1 을 두거나, 명령 앞에 붙인다
sudo BACKEND_TAG=1.0.1 docker compose -p gamenuri-compose --env-file deploy/.env.compose \
  -f deploy/targets/compose.generated.yml up -d
```

- `deploy.sh` 는 시작할 때 이미지마다 쓸 태그를 출력합니다. 배포 전에 한 번 보세요.
- Harbor 에 없는 번호를 주면 그 서비스만 이미지를 받지 못해 뜨지 않습니다 (Swarm 은 이전 버전으로 자동 되돌림).

## 릴리스 기록

| 날짜 | 버전 | 이미지 | 커밋 | 비고 |
|---|---|---|---|---|
| 2026-12-15 | `1.0.0` | 9개 전부 (backend · collector · refiner · ai-monitor · frontend · kafka-connect · ops-tools · cadvisor · monstache) | `26b4faa` | 첫 정식 버전. 9개 모두 빌드 · Trivy 를 통과한 마지막 main 커밋 (`sha-26b4faa` 와 같은 소스). release 실행 #191~#199 모두 성공 |

- 이후 버전은 **이미지마다 따로** 올립니다. 예: backend 만 고쳤으면 `backend/1.0.1` 하나만 push 합니다. 다른 이미지는 `1.0.0` 그대로입니다.
- 번호 올리는 기준: 버그 수정 · 작은 변경은 마지막 자리(`1.0.0` → `1.0.1`), 기능 추가는 가운데(`1.0.1` → `1.1.0`), 메시지 · API 형식이 바뀌어 다른 파트가 같이 바뀌어야 하면 첫 자리(`1.1.0` → `2.0.0`).
- 큰 버전을 올렸으면 이 표에 한 줄 남깁니다.

## 문제가 생기면

| 증상 | 원인 · 조치 |
|---|---|
| push 했는데 Actions 에 `release` 실행이 안 생김 | 태그 이름 모양을 확인 (`<이미지>/X.Y.Z`). 그래도 안 생기면 한예찬에게 알린다 |
| `태그 해석` 단계에서 실패 | 모양이 틀렸거나 모르는 이미지 이름. 로그에 이유가 나온다 |
| Trivy 스캔 단계에서 실패 | 이미지에 수정판이 있는 CRITICAL 취약점이 있다. 로그의 패키지·CVE 를 확인해 베이스 이미지나 패키지를 올린다 (예: kafka-connect 는 #66~#69). 한예찬에게 알린다 |
| `push` 단계에서 `unauthorized`/`timeout` | Harbor 접속 문제. 한예찬에게 알린다 |
| 번호를 잘못 붙임 | **태그를 지우고 다시 쓰지 말고** 한예찬에게 먼저 알린다 (원격 태그와 Harbor 이미지를 같이 정리해야 한다) |

잘못 만든 시험 태그를 지우는 일은 원격 태그와 Harbor 이미지를 같이 건드리므로 infra 담당(한예찬)이 합니다.
