# OWASP ZAP 웹 검사 (CI)

이 문서는 CI 가 떠 있는 겜누리 화면을 OWASP ZAP 으로 검사하는 방법과 결과를 읽고 조이는 법입니다.
담당: CI(한예찬). 보안 기준 · 통제 표는 `docs/security.md`(김남국).

## 무엇을 하나

| | 내용 |
|---|---|
| 도구 | OWASP ZAP 2.17.1 (`zaproxy/zap-stable`, Harbor 프록시 캐시로 받음. 버전은 `.gitea/ci/images.sh`) |
| 방식 | **baseline (수동 검사)**: 거미(spider)로 화면을 돌며 응답 헤더 · 쿠키 · 내용만 보고 문제를 찾는다. 공격 요청은 보내지 않는다 |
| 대상 | 켜져 있는 환경을 자동으로 고른다: node0 이면 변수 `ZAP_TARGET`(`http://192.168.0.244:8081`), Swarm 이면 `SWARM_ZAP_TARGET`(`http://192.168.0.244:8080`). 둘 다 꺼져 있으면 건너뛴다 (`.gitea/ci/detect-env.sh`, `docs/runbooks/auto-deploy.md`) |
| 언제 | ① 릴리스 자동 배포 직후 (`release.yml` 의 `zap` job) ② 매일 04:30 KST (`zap.yml`) ③ 규칙 파일(`.gitea/zap/**`)이 main 에 머지될 때. **PR 에서는 돌지 않는다** (아직 배포 전인 PR 코드는 검사할 수 없다) |
| 결과 | Actions 로그에 위험도별 개수와 항목 목록. 전체 보고서는 실행 화면 → Artifacts → `zap-report` (`report.html`) |
| 실패 조건 | `.gitea/zap/rules.tsv` 에서 `FAIL` 로 둔 규칙에 걸릴 때만. 나머지는 보고만 한다 |

- **active scan(공격 시험)은 CI 에서 돌리지 않는다.** 로그인 · 찜 · 알림 같은 API 에 실제 요청을 대량으로 보내 시연 중인 환경의 DB 에
  가짜 데이터가 들어가고 서비스가 느려질 수 있다. 필요하면 데이터를 지워도 되는 환경에서 사람이 따로 돌린다.
- React 화면은 링크를 JS 로 만들기 때문에 AJAX 거미(`-j`, 3분)를 같이 쓴다. API 는 화면이 부르는 만큼만 검사된다.

## 처음 켜기

1. Gitea → 저장소 설정 → Actions → **Variables** → `ZAP_TARGET` = `http://192.168.0.244:8081` (node0 frontend). Swarm 을 띄우면 `SWARM_ZAP_TARGET` 도 넣는다
2. 다음 릴리스 자동 배포 뒤, 또는 다음 날 새벽에 첫 실행이 생긴다. 기다리지 않으려면 `.gitea/zap/rules.tsv` 의 설명 줄 하나를 고치는 PR 을 머지한다.
3. 첫 결과를 아래 "기록" 표에 남긴다.

- 이미지가 약 1.1GB 다. 러너(devops VM) 디스크에 한 번 받아 두고 계속 쓴다 (정리 타이머는 태그 있는 이미지를 지우지 않는다).
- HAProxy · HTTPS 입구가 생기면 각 환경의 입구 주소(`https://…`)로 바꾼다. 그래야 HSTS · 보안 쿠키 규칙도 의미가 있다.
  이 주소로 켜진 환경을 감지하므로 **두 환경의 입구가 서로 다른 주소**여야 한다 (같으면 `둘 다 응답한다` 로 실패).

## 결과 읽는 법

로그 예:
```
위험도별 항목 수: High 0 · Medium 1 · Low 2 · Informational 3
  [Medium (High)] 10038 Content Security Policy (CSP) Header Not Set — 5곳
  [Low (Medium)] 10021 X-Content-Type-Options Header Missing — 7곳
```
- 대괄호 안은 `위험도 (확신도)`, 그다음 숫자가 **규칙 번호**다. 규칙 설명: `https://www.zaproxy.org/docs/alerts/<번호>/`
- 보고서(`report.html`)에서 항목마다 걸린 URL 과 고치는 법(Solution)을 볼 수 있다.

## 조이는 순서 (검사 → 수정 → 재검사)

1. 첫 결과에서 고칠 항목을 고른다. 응답 헤더 문제는 대부분 nginx 설정(`deploy/config/nginx/default.conf`)에서 고친다.
2. 고치는 PR 을 머지하고 frontend 를 릴리스한다 → 자동 배포 → `zap` job 이 다시 검사한다.
3. 사라진 항목은 `.gitea/zap/rules.tsv` 에 `FAIL` 로 올린다 (줄은 **탭**으로 구분):
   ```
   10021	FAIL	(X-Content-Type-Options Header Missing)
   ```
   이후 누가 그 설정을 실수로 지우면 CI 가 빨간색이 된다.
4. 고치지 않기로 한 항목은 `IGNORE` 와 이유를 남기고, `docs/security.md` 7장(예외)에도 적는다 (김남국과 상의).

## 기록

| 날짜 | 대상 · 버전 | High | Medium | Low | Info | 비고 |
|---|---|---|---|---|---|---|
| 12/15 | node0 :8081 · 1.0.0 | 0 | 2 | 5 | 3 | 첫 실행 (#219). 10038 CSP · 10020 클릭재킹 · 10021 nosniff · 10063 Permissions-Policy · 90004 COEP/COOP/CORP — 전부 응답 헤더 없음 → nginx `deploy/config/nginx/default.conf` 에 보안 헤더 추가 |
| 12/15 | node0 :8081 · 1.0.0 + nginx 보안 헤더 | 0 | 0 | 1 | 3 | 재검사 (#121 머지). Medium 2 → 0 · Low 5 → 1. 남은 Low 는 90004 COEP 하나 — IGDB 표지 이미지 때문에 일부러 안 넣음 (WARN 유지). 10020 · 10021 · 10038 · 10063 을 FAIL 로 올림. Info 10109 · 10049 는 SPA · 캐시 안내라 조치 없음 |

## 문제가 생기면

| 증상 | 원인 · 조치 |
|---|---|
| `zap` 이 건너뛰어짐 | 켜진 환경이 없다 (`켜져 있는 환경 찾기` 단계 로그) 또는 변수가 비어 있다 |
| `ZAP 실행 오류 (종료 코드 3)` | 대상 주소에 닿지 않는다 (환경이 꺼짐 · 주소 틀림) 또는 이미지를 못 받았다 |
| 보고서 올리기 단계 실패 | Gitea 1.22 의 artifact 문제. 검사 결과는 앞 단계 로그에 있으므로 무시해도 된다 |
| 거미가 찾은 URL 이 너무 적다 | 화면이 비어 있거나(데이터 없음) 로그인 뒤 화면이다. 로그인 화면 검사는 baseline 범위 밖 |
