# Valkey(세션 · 캐시) 워크북 (2026-12-16, 12-18 갱신)

Valkey 는 "없으면 서비스가 안 되거나, 없으면 AI 비용·응답 시간이 크게 늘어나는 것"에만 쓴다.
빼도 서비스 동작에 큰 차이가 없는 용도는 쓰지 않는다. 이 문서는 무엇에 쓰는지, TTL 을 왜 그 값으로 했는지,
어떻게 확인하는지를 적는다.

## 0. 한눈에 보기

| 용도 | 키 | TTL | 왜 Valkey 인가 |
|---|---|---|---|
| 로그인 세션 | `session:{id}` | **24시간** | 백엔드 컨테이너가 여러 개다(서비스 5개, Swarm 은 서비스마다 2개). 모두 같은 세션을 봐야 한다. 따로 기억하면 요청마다 로그인이 풀린다 |
| 사양 판정 (⑥) | `spec_check:{game_id}:{hash}` | **7일** | AI 를 부르는 비용·시간을 아낀다. 같은 입력이면 처음 한 번만 부른다 |
| 챗봇 답 | `chat:{game_id}:{hash}` | **6시간** | 같은 질문에 AI 를 다시 부르지 않는다 |
| 챗봇 질문 해석 | `chat_intent:{hash}` | **7일** | 같은 질문의 해석(AI 호출)을 다시 하지 않는다 |
| 챗봇 호출 제한 | `chat_rate:{분}` | 120초 | AI 호출이 분당 한도를 넘지 않게 센다 (game-svc 컨테이너 여러 개가 같은 숫자를 같이 세야 한다) |
| 실시간 검색어 | `cache:search:trending` | **60초** | 접속자마다 ES 집계를 다시 돌리지 않는다 |
| 가격 캐시 | `cache:prices:{game_id}` | 10분 | 가격 조회를 줄인다. **효과는 부하 테스트로 확인할 예정** (7절) |

- 키 이름과 TTL 은 `backend/app/core/keys.py` 한 곳에서만 정한다.
- TTL 은 Backend 코드가 키마다 `ex=` 로 정해서 저장한다. Valkey 서버는 시간이 되면 지우기만 한다.
  그래서 TTL 을 바꿀 때 **Valkey 컨테이너는 수정하지 않는다.** Backend 이미지만 새로 배포한다.

## 1. TTL 을 정한 두 가지 원칙

1. **시간이 지나면 내용이 낡는 키 → 원본이 바뀌는 주기에 맞춘다.**
   - 챗봇 답: 키에 가격 수집 시각이 들어 있고, 가격은 6시간마다 수집된다. 그보다 오래 둬도 다시 쓰이지 않는다 → 6시간.
   - 실시간 검색어: 집계 구간이 10분이라 1분 정도의 지연은 눈에 띄지 않는다 → 60초.
2. **입력이 바뀌면 키 자체가 달라지는 키(hash 에 입력이 들어 있다) → 낡을 수 없다.**
   - 사양 판정: hash 에 내 사양 · 게임 사양 · 모델 · 프롬프트 버전이 들어 있다. 입력이 바뀌면 새로 판정한다.
   - 이런 키의 TTL 은 "낡음 방지"가 아니라 **청소용**이다. 같은 입력이어도 AI 답은 달라질 수 있으므로,
     이상한 답이 저장되더라도 **일주일 안에 스스로 사라지게** 7일로 했다.
   - 값이 수 KB 라 길게 둬도 메모리 부담이 없다.

## 2. 세션이 24시간인 이유

- 로그인 유지는 하루면 충분하다. 7일이면 방치된 세션과 탈취된 쿠키가 7일 동안 유효하다.
- 지금 프런트는 `/api/auth/refresh` 를 부르지 않는다. 그래서 세션은 **로그인한 때부터 24시간 뒤에 만료**된다
  (서버에는 `refresh_session` 이 있지만 쓰지 않는다).
- 로그인이 필요한 API(me · profile · spec-check · 최근 검색어 등)는 모두 이 세션으로 로그인 여부를 확인한다.
- 발표 중에 만료되면 다시 로그인하면 된다.

## 3. 빼도 되는 것은 뺀다 (알림 중복 방지)

알림 메일의 중복 방지는 두 겹이다.

| | 역할 | 기간 |
|---|---|---|
| DB `alert_logs` | 마지막으로 보낸 가격보다 **더 싸질 때만** 보낸다 | 영구 |
| Valkey `alert_sent:{alert_id}:{가격}` | 배치가 겹쳐 돌 때(동시 실행) 같은 메일이 두 번 나가는 것을 막는 자물쇠 | 24시간 |

- 같은 가격으로 또 보내지 않는 것은 **DB 가 영구적으로** 한다. Valkey 키가 24시간 뒤에 사라져도 중복 발송이 생기지 않는다.
- 배치는 한 인스턴스(`backend-alerts`, 매시 50분)만 돌아 겹쳐 돌 일이 거의 없다. 그래서 Valkey 자물쇠는 **제거 예정**이다.
- 아직 코드에 남아 있다(`alert_mail.py` 의 `_claim` · `_release`). 발표 이후에 제거한다.

## 4. 서버 설정 (`deploy/docker-stack.yml`)

```
valkey-server --appendonly yes --maxmemory 256mb --maxmemory-policy allkeys-lru --requirepass <비밀번호 파일>
```

| 설정 | 의미 |
|---|---|
| `--appendonly yes` | 쓰는 내용을 디스크(AOF)에 남겨 재시작해도 세션이 유지된다 |
| `--maxmemory 256mb` | 메모리 상한. 컨테이너 제한은 384M |
| `--maxmemory-policy allkeys-lru` | 가득 차면 가장 오래 안 쓴 키부터 지운다. 캐시는 사라져도 다시 만들면 되고, 세션만 아주 가끔 영향을 받는다 |
| `--requirepass` | 비밀번호는 Docker secret 파일에서 읽는다 (코드·설정에 쓰지 않는다) |

- 배포 위치: Swarm 은 data1(`valkey == true` 라벨), 한 대만 돈다.
- 모니터링: `valkey-exporter` 가 생존 · 메모리 · 적중률을 Prometheus 로 보낸다.

## 5. 자동 삭제가 되는지 직접 확인

TTL 이 실제로 걸려 있는지 본다. 비밀번호는 컨테이너 안의 secret 파일에서 읽으니 화면에 쓰지 않는다.
(컨테이너 이름은 환경마다 다르니 `docker ps | grep valkey` 로 먼저 찾는다. 아래는 `valkey` 라고 가정한다.)

```bash
# 키 몇 개 보기 (값은 보지 않는다)
docker exec valkey sh -c 'valkey-cli -a "$(cat /run/secrets/valkey_password)" --no-auth-warning --scan --count 100 | head -20'

# 특정 키의 남은 시간(초). -1 이면 TTL 이 없는 키, -2 이면 이미 없다
docker exec valkey sh -c 'valkey-cli -a "$(cat /run/secrets/valkey_password)" --no-auth-warning ttl "chat_rate:12345"'

# 메모리·삭제 통계 (expired_keys 가 늘어나면 자동 삭제가 일어나고 있다는 뜻)
docker exec valkey sh -c 'valkey-cli -a "$(cat /run/secrets/valkey_password)" --no-auth-warning info stats | grep -E "expired_keys|evicted_keys|keyspace_(hits|misses)"'
```

- `expired_keys`: TTL 이 되어 자동으로 지워진 키 개수.
- `evicted_keys`: **메모리가 가득 차서** 밀려난 키 개수. 이게 계속 늘면 256mb 가 부족하다는 신호다.
- 적중률 = `keyspace_hits / (hits + misses)`. 캐시가 효과가 있는지 보는 숫자다.

## 6. 발표에서 말할 것

- 용도는 **세션 · AI 결과 재사용 · 호출 제한 · 짧은 캐시** 이 다섯 가지뿐이다. 이유 없이 쓰는 곳은 없앴다.
- TTL 마다 이유가 있다 (1절의 두 원칙).
- 자동 삭제는 TTL(키별) 로 하고, 메모리가 가득 차면 LRU 로 밀어낸다.
- AI 는 사용자 요청마다 부르지 않는다. 처음 한 번 부르고 Valkey 에 저장해 재사용한다(⑥). 실패하면 AI 없이 보여 준다.

## 7. 아직 확정하지 않은 것 (거짓 없이 말한다)

| 항목 | 상태 |
|---|---|
| 가격 캐시 10분 | 효과를 **측정하지 않았다.** Locust 로 캐시를 켠 경우와 끈 경우를 비교한 뒤, 차이가 작으면 뺀다. 무거운 계산은 가격 조회가 아니라 구매 타이밍(`timing`)일 수 있다 |
| 실시간 검색어 캐시 60초 | 위와 같다. 켜고 끈 응답 시간을 비교한다 |
| 알림 자물쇠 `alert_sent` | 제거 예정 (3절) |
| 세션 갱신 | 프런트가 refresh 를 부르지 않는다. 필요하면 서버에서 접속할 때 만료를 연장하는 방식으로 바꿀 수 있다 |
| 서버 1대 | Valkey 는 한 대(data1)라 죽으면 로그인이 풀리고 캐시가 비어 AI 를 다시 부른다. `appendonly` 로 재시작은 견딘다 |

## 8. 바꿀 때의 순서 (TTL 을 고쳤을 때 기준)

1. `backend/app/core/keys.py` 의 상수를 고친다 (이유를 주석에 같이 쓴다).
2. 로컬에서 `ruff` 와 `pytest` 를 돌린다.
3. PR → CI 초록 → 승인 → Squash merge.
4. 팀에 알리고 `backend/X.Y.Z` 태그를 올린다 → 자동 배포.
5. `/api/health`, 재로그인, 챗봇, 사양 판정을 확인한다.
- Swarm 은 같은 `BACKEND_TAG` 로 배포한다. 이미 저장된 키는 **옛 TTL 그대로** 남아 있다가 만료된다
  (예: 세션은 새로 로그인할 때부터 24시간).

## 9. 막혔던 일 (이번에 겪은 것)

- TTL 상수를 고치다 `keys.py` 맨 아래의 `chat_intent_key` 함수를 같이 지워서 CI 테스트가 시작도 못 하고 실패했다.
  로컬 `pytest` 를 안 돌리고 PR 을 올린 것이 원인이다. **PR 전에 로컬 테스트를 먼저 돌린다.**
- `backend/1.0.2` 배포가 Harbor 에서 pull 단계 412 로 막혔다. Harbor 스캔에서 OS 패키지(`libcurl`, `krb5-libs`)
  취약점이 나왔고, 취약한 이미지는 내려받지 못하게 하는 정책 때문이다.
  → **해결 (12/16, 한예찬)**: 빌드 캐시에 며칠 전 `apk upgrade` 결과가 남아 옛 패키지가 들어간 것이 원인이었다.
  Dockerfile 의 `apk upgrade` 앞에 `ARG APK_REFRESH` 를 두고 CI 가 날짜를 넘겨, 날마다 첫 빌드는 캐시 없이 다시 upgrade 한다.
  이후 backend 1.0.3 · 1.0.5 는 정상 배포됐다 (`WORKBOOK-backend-컨테이너화.md` 8장).
