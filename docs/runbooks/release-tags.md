# 릴리스 태그 쓰는 법 (이미지에 버전 번호 붙이기)

이 문서는 팀원이 Git 태그로 Harbor 이미지에 버전 번호를 붙일 때 보는 안내입니다.
CI 설정은 `.gitea/workflows/release.yml` (infra 파트, 한예찬).

## 한눈에 보기

| 하고 싶은 일 | 방법 | Harbor 에 생기는 태그 |
|---|---|---|
| 평소 개발 | main 에 머지 (아무것도 안 해도 됨) | `sha-<커밋 7자>` |
| 버전 번호 붙인 릴리스 | Git 태그 `<이미지>/X.Y.Z` 를 push | `X.Y.Z` · `X.Y` · `X` · `sha-<7자>` |

- main 머지로는 `main`, 전체 sha 태그를 더 이상 만들지 않습니다. `sha-<7자>` 하나만 올라갑니다.
- 번호는 **사람이** Git 태그로 정하고, 이미지를 만들어 올리는 것은 **CI 가** 합니다.

## 릴리스하는 순서

1. 올릴 내용이 **main 에 머지**되어 있고, main 의 CI 가 초록인지 본다.
2. main 을 최신으로 받는다.
   ```powershell
   git switch main
   git pull --rebase origin main
   ```
3. 태그를 만들고 push 한다. (PowerShell 5 는 `&&` 를 못 쓰니 한 줄씩)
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

- 한 번에 **이미지 하나만** 올라갑니다. 여러 이미지를 릴리스하려면 태그를 이미지마다 따로 만듭니다.
- `v1.0.0`, `1.0` 처럼 모양이 다르거나 모르는 이미지 이름이면 첫 단계에서 실패합니다 (정상 동작).
- 번호는 **한 번 쓴 번호를 다시 쓰지 않습니다.** 고칠 것이 있으면 번호를 올려서 새로 태그합니다 (`1.0.0` → `1.0.1`).
  `X.Y.Z` 는 Harbor 불변 규칙으로 덮어쓰기를 막도록 되어 있지만, 규칙이 실제로 걸려 있는지는 아직 시험하지 못했습니다. 규칙에 기대지 말고 지키세요.

## 알려진 제한

- 이미지 7개 모두 main 머지 빌드(Trivy CRITICAL 스캔 포함)는 통과합니다. 다만 **릴리스 태그로 실제로 시험해 본 것은 `backend` 하나뿐**입니다. 나머지 6개는 첫 릴리스 때 실행 결과를 꼭 확인하세요.
- Trivy 스캔은 **수정판이 있는 CRITICAL** 이 있으면 push 전에 멈춥니다 (HIGH 는 보고만 하고 멈추지 않습니다). 새 취약점이 생기면 이미지가 어느 날 갑자기 막힐 수 있습니다.
- 릴리스 실행은 `test` 잡을 돌리지 않습니다. 태그는 main 에서 이미 검사를 통과한 커밋에 붙이세요.
- 태그는 `release.yml` 이 들어 있는 커밋(main 의 `577f100` 이후) 이후의 커밋에만 쓸 수 있습니다.
- 배포(swarm)는 아직 꺼져 있어서, 태그를 push 해도 서버에는 배포되지 않습니다. Harbor 에 이미지만 올라갑니다.

## 문제가 생기면

| 증상 | 원인 · 조치 |
|---|---|
| push 했는데 Actions 에 `release` 실행이 안 생김 | 태그 이름 모양을 확인 (`<이미지>/X.Y.Z`). 그래도 안 생기면 한예찬에게 알린다 |
| `태그 해석` 단계에서 실패 | 모양이 틀렸거나 모르는 이미지 이름. 로그에 이유가 나온다 |
| Trivy 스캔 단계에서 실패 | 이미지에 수정판이 있는 CRITICAL 취약점이 있다. 로그의 패키지·CVE 를 확인해 베이스 이미지나 패키지를 올린다 (예: kafka-connect 는 #66~#69). 한예찬에게 알린다 |
| `push` 단계에서 `unauthorized`/`timeout` | Harbor 접속 문제. 한예찬에게 알린다 |
| 번호를 잘못 붙임 | **태그를 지우고 다시 쓰지 말고** 한예찬에게 먼저 알린다 (원격 태그와 Harbor 이미지를 같이 정리해야 한다) |

잘못 만든 시험 태그를 지우는 일은 원격 태그와 Harbor 이미지를 같이 건드리므로 infra 담당(한예찬)이 합니다.
