# 8. Backend · Frontend (담당: 김준영)

## 0. 이 워크북으로 만드는 것

```
사용자 ─▶ HAProxy ─▶ frontend nginx ─┬─ 정적 화면(React 빌드 결과)
                                     └─ /api/… ─ URL 로 서비스 고르기 ─▶ user · game · price · review · event-svc
```

| 항목 | Backend | Frontend |
|---|---|---|
| 이미지 | `gamenuri/backend` **1개** (FastAPI) | `gamenuri/frontend` (React 18 + Vite 5 → nginx) |
| Dockerfile | `deploy/docker/python-service.Dockerfile` (backend · collector · refiner · ai-monitor 공통) | `deploy/docker/frontend.Dockerfile` (빌드 → nginx 2단계) |
| 서비스 | `user-svc` · `game-svc` · `price-svc` · `review-svc` · `event-svc` + 배치 `backend-alerts` | `frontend` (Single 은 frontend · frontend2) |
| 포트 | 컨테이너 안 8000, **밖으로 열지 않음** | Single `192.168.0.244:8081 · 8082`, Swarm `:8080` |
| 개수 | Single 서비스마다 1 / Swarm 2 (app1 · app2) | Single 2 / Swarm 2 |
| 메모리 | 512M | 128M |

**왜 5개로 나눴나 (MSA)**: VM 때는 백엔드 하나가 API 47개를 모두 맡아 가격 API 에 부하가 몰리면 로그인 · 리뷰까지 같이 느려졌다.
이미지를 5개 만들면 빌드 · 검사 · 배포가 5배가 되므로 **이미지는 하나, 켜는 기능만 다르게** 했다.
→ 12/15 부하 시험에서 100명일 때 **price-svc 만** 막히고 나머지 API 는 400명에서도 실패 0 (12장).

## 1. 한 이미지를 5개로 나누는 법

`backend/app/main.py` 의 `ROUTERS_BY_DOMAIN` 이 환경 변수 `SERVICE_DOMAINS` 를 보고 켤 라우터만 붙인다.

| 서비스 | `SERVICE_DOMAINS` | 맡는 API |
|---|---|---|
| user-svc | user | 로그인 · 내 정보 · 프로필 · 찜 · 알림 |
| game-svc | game | 게임 목록 · 상세 · 사양 판정 · **챗봇** |
| price-svc | price | 가격 · 이력 · 최저가 · 구매 타이밍 · 할인 예측 |
| review-svc | review | 리뷰 · AI 리뷰 요약 |
| event-svc | event | 클릭스트림(→ Kafka) · 실시간 검색어 · 통계 |

<- 이 표와 nginx 의 `map` 이 어긋나면 404 가 난다. `backend/tests/test_service_domains.py` 가 둘이 같은지 CI 에서 검사한다.

## 2. 이미지 규칙 (`python-service.Dockerfile`)

| 규칙 | 이유 |
|---|---|
| `python:3.12-alpine` 2단계 빌드 | 컴파일러는 설치 단계에만, 실행 이미지에는 결과만. Debian slim 은 고칠 수 없는 취약점이 100건 넘게 남았다 |
| 레이어 순서 requirements → `shared/` → 소스 | 소스 한 줄 고칠 때 패키지 설치를 캐시로 건너뛴다 |
| pip 삭제 · `USER app` | 실행 중에 쓸 일 없는 도구는 남기지 않는다. root 로 돌지 않는다 |
| `ARG APK_REFRESH` | CI 가 날짜를 넘겨 하루 한 번은 OS 패키지를 새로 받는다 (오래된 apk 캐시로 Harbor 가 pull 을 막은 일 12/16) |
| 진입점 `secrets-env` | `/run/secrets/` 의 대문자 이름 파일을 같은 이름 환경 변수로 올린다 → **코드를 안 바꾸고** 옮겼고, 비밀이 이미지 · `docker inspect` 에 안 남는다 |

## 3. nginx = 웹 서버 + API 게이트웨이 (`deploy/config/nginx/default.conf`)

| 설정 | 하는 일 |
|---|---|
| `resolver 127.0.0.11` | Docker 내장 DNS 로 서비스 이름을 **요청할 때마다** 찾는다 → 백엔드가 늦게 떠도 nginx 가 죽지 않는다 |
| `map $uri $api_svc` | `/api/games/{id}/prices` → price-svc, `/api/auth` → user-svc … URL 로 서비스 고르기 |
| `proxy_pass http://$api_svc:8000` | 고른 서비스로 보낸다. Swarm 에서는 서비스 VIP 가 복제본 2개에 나눠 준다 |
| `X-Api-Service` 응답 헤더 | 어느 서비스가 답했는지 보인다 (시연 · 장애 확인) |
| CSP · 보안 헤더 | XSS · 클릭재킹 방어 (ZAP 결과로 보강) |
| JSON 로그 | Loki 에서 필드로 검색 |
| `/nginx-health` | HAProxy · CI 자동 배포 감지가 쓰는 건강 검사 |

```
kevin@node0:~$ curl -sI https://gamenuri.store/api/games/1877/prices | grep -i x-api-service
> X-Api-Service: price-svc
kevin@node0:~$ curl -sI https://gamenuri.store/api/games/popular | grep -i x-api-service
> X-Api-Service: game-svc
```
<- 수업의 nginx `upstream` 라운드로빈과 같은 역할을, 우리는 "경로로 서비스 고르기" + "서비스 안의 복제본 나누기(Swarm VIP)" 두 단계로 한다.

## 4. 건강 검사

| 상태 | 응답 | 이유 |
|---|---|---|
| 모두 정상 | 200 `ok` | |
| 읽기 DB · Valkey · ES 중 하나 죽음 | 200 `degraded` | 대체 경로가 있다 (쓰기 DB 로 읽기 · DB 검색). 컨테이너를 재시작하지 않는다 |
| 쓰기 DB 죽음 | **503** | 로그인 · 찜이 안 된다. Swarm 은 이 컨테이너를 정상으로 보지 않는다 |

```
kevin@node0:~$ curl -s http://192.168.0.244:8081/api/health; echo
> {"status":"ok", … "db_write":"ok","db_read":"ok","valkey":"ok","es":"ok"}
```

## 5. 새 API 를 추가할 때 (순서)

1) `docs/contracts/api.md` 에 먼저 적는다 (팀 약속)
2) 라우터를 만들고 `ROUTERS_BY_DOMAIN` 의 알맞은 서비스에 넣는다
3) 경로가 새 접두어면 nginx `map` 에도 넣는다 → `test_service_domains.py` 가 맞는지 검사
4) PR → CI → 머지 → `backend/X.Y.Z` 태그 (3장)

## 6. Frontend 작업 (12/07 ~ 12/17)

- 디자인 개편 (#8 · #51 · #129), 구매 타이밍 중앙값 (#2 · #3), 실시간 검색어 순위 변화 (#6 · #7 → 1시간 집계 + 10분 전 비교 #197 ~ #199)
- 빌드 결과만 nginx 이미지에 넣는다 (node · 소스는 안 들어간다). 기반 `nginx 1.30-alpine` + `apk upgrade` 로 Trivy CRITICAL 0 (4장)
- 시연 5번에서 검색창 문구를 바꿔 CI/CD → 롤링 업데이트 → 롤백을 보여 준다 (13장)

## 7. 체크리스트

- [x] 5개 서비스 모두 healthy, `X-Api-Service` 로 경로별 서비스 확인
- [x] API 47개 응답 (`/api/health` · `/games/popular` · `/games/{id}/prices` · 검색)
- [x] 쓰기 DB 외 장애는 `degraded` 로 서비스 유지
- [x] backend · frontend 릴리스 태그로 자동 배포 · 롤백

## 8. 막힐 때

| 증상 | 원인 | 조치 |
|---|---|---|
| 처음 띄운 뒤 `*-svc` unhealthy | DB 계정이 아직 없음 | `post-deploy.sh` 뒤 정상 |
| `backend:1.0.2` pull 거부 | 오래된 apk 캐시로 취약점 19건 → Harbor 차단 | `APK_REFRESH` 추가 후 `backend/1.0.3` |
| 새 API 가 404 | nginx `map` 에 경로 없음 | `map` 추가 · 시험 통과 확인 |
| 100명 부하에서 가격 API 504 | price-svc 프로세스 1개 · DB 연결 풀 대기 (추정) | 12장 |

> 더 자세한 원본: [`../김준영/WORKBOOK-backend.md`](../workbook/김준영/WORKBOOK-backend.md) · [`../../contracts/api.md`](../contracts/api.md)
