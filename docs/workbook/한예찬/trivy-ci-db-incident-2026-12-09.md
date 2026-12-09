# CI Trivy 게이트가 취약한 이미지를 통과시킨 건 (2026-12-09)

> 상태: **원인 확인, CI 수정 4건 머지·검증 완료 (main 실행 #35, 12-09).** 처음에는 "CI Trivy와 Harbor 스캔 결과가 다르다"로
> 보였으나, 원인은 러너의 Trivy DB 캐시가 깨져 있던 것이다. 고치는 과정에서 CI의 다른 문제 둘(낡은 Trivy, 캐시 복원 실패)도
> 드러나 함께 고쳤다. 보안 담당(`namguk`)이 풀 문제는 아래 "보안 담당 몫"뿐이다.

## 한 줄 요약
CI 러너의 `trivy-cache` 볼륨에 있던 `trivy.db`가 **16 KiB짜리 빈 파일**이었다. `metadata.json`은 정상이라
Trivy가 DB를 다시 받지 않았고, 빈 DB로 스캔하니 오류 없이 `0 / Clean`이 나왔다. 그래서 Critical이 있는
이미지 7개가 게이트를 통과해 Harbor `gamenuri`에 올라갔다. 배포 잡은 꺼져 있어 실행되지는 않았다.
DB를 고친 뒤에도 CI Trivy 0.56.2가 Go 바이너리의 `stdlib` 취약점을 보고하지 못해, ops-tools는 계속 통과했다 (아래 "원인 2").

## 현상
- CI `Trivy 스캔`(`--severity CRITICAL --ignore-unfixed --exit-code 1`, `aquasec/trivy:0.56.2`)이 frontend를 `Total: 0`으로 통과시켰다.
- 같은 이미지를 Harbor(Trivy 0.76.2)는 Critical·High 238건으로 보고한다. 수정본이 있는 Critical은
  `brotli-libs` CVE-2026-111497, `libcrypto3`·`libssl3` CVE-2026-31789.
- Harbor 요약 (✔ = 수정본 있는 Critical): backend·collector·refiner·ai-monitor 251건(High만, 수정본 없음),
  ops-tools 542건(✔ Go `stdlib` CVE-2025-68121), kafka-connect 155건(✔ libcrypto3·libssl3·libexpat·netty-handler),
  frontend 238건(✔ 위 3종).
- 대상: main `b0f073a234`로 처음 push한 이미지 7개.

## 확인한 것 (모두 devops VM에서 읽기 전용으로)
| 시험 | 결과 |
|---|---|
| 러너 이미지 ID vs Harbor `frontend:main` digest | **같음** (`sha256:b498f361…ad2c`). 같은 이미지다 |
| 설치 패키지 (`apk list -I`) | `libcrypto3`·`libssl3` 3.3.3-r0, `brotli-libs` 1.1.0-r2. Alpine 3.21의 수정 버전은 각각 3.3.7-r0, 1.1.1-r0. 실제로 취약하다 |
| `trivy --debug` (0.76.2) | OS 판별·패키지 68개 인식 정상 (`alpine 3.21`). 그런데 결과 0 |
| 순정 `alpine:3.21.3` 스캔 (러너 DB) | 0 — 우리 이미지와 무관 |
| `alpine:3.22.0` 스캔 (러너 DB) | 0 — EOL 아닌 릴리스도 0. Alpine 데이터가 통째로 없다는 뜻 |
| Harbor의 DB를 복사해 같은 이미지를 같은 Trivy 0.76.2로 스캔 | **Critical 3건** (Harbor 보고와 같음) |
| DB 파일 | Harbor `eff2b306…665f` (**1.97 GB**) vs 러너 `f80ea184…ac1e` (**16,384 B**). `metadata.json`(UpdatedAt 12-09 01:22:29Z)은 둘 다 같음 |
| 새 볼륨에 `mirror.gcr.io/aquasec/trivy-db:2`를 다시 받음 | 해시가 Harbor와 **동일**(`eff2b306…`), frontend에서 Critical 3건 |

## 원인
러너의 `trivy-cache` 볼륨에 `trivy.db`가 잘린 채 남았고, `metadata.json`은 정상이었다.
- Trivy는 `metadata.json`만 보고 "DB가 최신"이라 판단해 다시 받지 않았다 (`DB update was skipped because the local DB is the latest`).
- 빈 bolt DB도 오류 없이 열리므로 스캔은 "취약점 없음"으로 끝난다. **조용히 실패하는(fail-open) 동작이다.**
- CI(0.56.2)와 이전 로컬 재현(0.76.2)이 모두 같은 볼륨을 썼기 때문에 버전·옵션·이미지 읽는 방식을 바꿔도 계속 0이었다.

**파일이 왜 잘렸는지는 미확정이다.** 유력한 후보는 병렬 경합이다.
- `act_runner`의 `capacity: 2`라서 matrix 7개 잡 중 2개가 동시에 돌고, 같은 볼륨에 동시에 DB를 받을 수 있다.
- `fail-fast: true`로 한 잡이 취소되면서 압축을 푸는 도중에 끊겼을 가능성도 있다.
- 디스크 부족은 현재 상태(루트 39% 사용, 37 GB 여유)로는 가능성이 낮다. 당시 상태는 확인하지 못했다.

## 원인 2: CI Trivy 0.56.2가 Go `stdlib` 취약점을 못 잡는다
DB를 새로 받은 뒤에도 ops-tools가 게이트를 통과했다 (main 실행 #26). 러너에서 같은 DB·같은 이미지로 비교했다.
- 0.56.2(CI): `Total: 0`
- 0.76.2: mongo 도구 바이너리 8개(`bsondump`, `mongodump` 등)에서 `stdlib` CVE-2025-68121 (설치 v1.21.12, 수정 1.24.13 이상) — Harbor 보고와 일치

DB 문제와는 별개로, 낡은 Trivy가 Go 표준 라이브러리 취약점을 보고하지 않은 것이다. CI를 0.76.2로 올렸다.

## 기각된 가설
- DB 문제의 원인이 Trivy 버전 차이라는 가설 (0.56.2와 0.76.2 모두 0, 0.76.2에 Harbor DB를 주면 정상). 단 버전은 별개의 미탐을 만들었다 (위 "원인 2").
- Alpine 3.21 EOL 때문에 DB에 항목이 없다 (3.21 항목은 존재하고 Harbor DB로 잡힌다).
- 이미지를 읽는 방식(소켓·tar), 탐지 우선순위 옵션, 심각도·수정 여부 필터.
- containerd 이미지 저장소 (이미지·패키지 인식은 정상이었다).
- Harbor와 CI가 서로 다른 이미지를 본다 (digest 동일).
- backend·collector·ai-monitor의 2초 실패가 `fail-fast`로 인한 취소라는 가설 (로그에 캐시 복원 오류가 직접 나온다).

## 수정하면서 만난 문제
| 문제 | 원인 | 수정 |
|---|---|---|
| `trivy-db` 잡이 정상 DB도 "검증 실패"로 처리해 `build` 7개가 막힘 (실행 #22) | canary 검사의 `trivy … \| grep -q`: grep이 찾고 먼저 끝나면 앞 명령이 SIGPIPE(`broken pipe`)로 실패하고, 러너 셸은 `pipefail`이라 파이프라인이 141로 끝난다 (로컬 재현) | 출력을 변수에 받아 `case`로 검사 (PR #20) |
| backend·collector·ai-monitor 빌드가 2초 만에 실패 (실행 #26, #28) | `--cache-from $IMG:main`이 러너에 남은 이전 `:main`을 복원하다 `failed to read diff archive: InvalidArgument`. `to` 값이 각 `:main` 이미지 ID와 일치. 첫 실행에는 `:main`이 없어 드러나지 않았다 (Docker 29 containerd 저장소 + 구형 빌더로 추정) | `--cache-from` 제거 (PR #23) |

## 한 일과 남은 일
| 항목 | 상태 |
|---|---|
| 러너의 깨진 `trivy-cache` 볼륨 삭제 | 완료 (12-09, 수동) |
| `trivy-db` 선행 잡: DB·Java DB를 한 번만 받고(`flock`), canary(`alpine:3.21.3`)로 빈 DB 검증, 스캔 단계는 `--skip-*-update` | 머지 (PR #17), 검증 버그 수정 (PR #20) |
| CI Trivy 0.56.2 → 0.76.2 | 머지 (PR #21) |
| `--cache-from` 제거 | 머지 (PR #23) |
| 수정한 CI 검증 (main 실행 #35, `9ef2f499be`) | backend·collector·ai-monitor·refiner: 빌드·Trivy·push 통과. frontend·kafka-connect·ops-tools: 게이트에서 실패(의도한 동작). kafka-connect는 main 실행 #42(`f7d621ef74`)의 단계 화면에서 `Trivy 스캔` 단계 실패와 `push` 건너뜀을 직접 확인했다. frontend·ops-tools는 같은 실행의 비슷한 실패 시간과 러너에서 같은 옵션으로 돌린 결과(exit 1)로 판단했고, 단계 화면은 확인하지 않았다 |
| 이미 Harbor에 올라간 취약 이미지 | 첫 push의 7개(`:b0f073a…`·`:main`)와, 0.56.2가 통과시킨 ops-tools(`:1700c1da…`). 취약한 상태 그대로 (Harbor 스캔이 기준) |

CI 수정에서 남는 한계: 선행 잡과 다른 실행의 스캔이 겹치면 DB를 지우고 다시 받는 순간과 부딪칠 수 있다.
DB 검증이 실패하면 잡이 멈추므로 위험은 "막힘"이지 "조용한 통과"가 아니다.
main에 연달아 머지하면 Gitea가 앞선 실행을 취소한다 (실행 #20이 그랬다). 결과를 보려면 실행이 끝나기를 기다린다.

## 보안 담당 몫 (`namguk`, 결정 사항)
1. **베이스 이미지 갱신.** frontend(`nginx:1.27-alpine`, Alpine 3.21 — 2026-11-01 지원 종료), kafka-connect(`apache/kafka:3.8.0`),
   ops-tools(Go `stdlib`, mongo-tools). 어떤 태그로 올릴지는 각 이미지 담당이 호환성을 보고 정한다.
   frontend는 `nginx`·`node` 베이스를 Harbor 프록시를 거치지 않고 Docker Hub에서 직접 받고 있으니 같이 고친다.
2. **Harbor에 이미 올라간 취약 이미지 처리.** 위 표의 이미지들을 그대로 둘지, 태그를 지우거나 격리할지 정한다.
3. **Harbor "취약한 이미지 pull 차단"** 은 기준을 Critical로 해도 현재 frontend·kafka-connect·ops-tools가 막히므로 1번 이후에 켠다.
4. Harbor `harbor.yml.example`은 `trivy.ignore_unfixed: true`인데 실제 어댑터는 `IGNORE_UNFIXED=False`이다. 예시가 반영되지 않았거나 이후에 바뀐 것이니 의도를 정한다.
   (High 251건 "수정본 없음"이 Harbor 화면에 보이는 것도 이 때문이다.)

이전 초안의 "`--exit-on-eol` 추가" 제안은 이 문제와 무관해 뺐다.

frontend·kafka-connect·ops-tools는 베이스 이미지를 올리기 전까지 CI에서 계속 빌드가 막힌다 (의도한 동작).

## 재발 시 점검
CI의 `trivy-db` 잡이 canary 검증으로 빈 DB를 자동으로 잡아 주므로, 이 잡이 실패하면 아래를 확인한다.
`ssh devops` 후:
```bash
docker run --rm -v trivy-cache:/c:ro alpine ls -l /c/trivy/db      # trivy.db 가 수백 MB~GB 인지 (16 KiB 면 깨진 것)
```
깨졌다면 `docker volume rm trivy-cache`(진행 중인 CI 잡이 없을 때) 후 CI를 다시 돌린다.
