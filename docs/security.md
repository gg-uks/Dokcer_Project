# 겜누리 도커 보안 — 기준 · 점검 결과 · 계획

- 담당: 김남국 (도커 전체 보안). 인계: 한예찬 → 김남국 (2026-12-10, 이미지 · Harbor · ai-monitor 항목)
- 점검 기준일: 2026-12-13, `main` (#54 이후)
- 다시 재는 법: `python scripts/security/stack_audit.py --render swarm --detail` (Single 은 `--render compose`)
- 이 문서의 숫자는 **레포 설정을 읽어서 낸 것**이다. VM 에서 실제로 막히는지(부정 시험)는 4장에 따로 적는다.
  실제로 해 보기 전에는 "통과" 라고 쓰지 않는다.

## 1. 무엇을 기준으로 "안전하다" 고 하나

보안에 "완벽" 은 없다. 평가하는 사람이 보는 것은 **공인 기준에 비춰 무엇을 지켰고, 무엇을 왜 안 지켰고(예외),
그걸 어떻게 확인했고(증거), 다시 나빠지지 않게 무엇이 막는지(자동 검사)** 이다. 그래서 아래 3가지를 기준으로 삼는다.

| 기준 | 무엇 | 이 문서에서 |
|---|---|---|
| CIS Docker Benchmark | 호스트 · 데몬 · 이미지 · 컨테이너 실행 설정 점검 목록 (`docker-bench-security` 로 자동 점검) | 2 · 3 · 4 · 6장 통제 항목의 근거 |
| NIST SP 800-190 (Application Container Security Guide) | 이미지 · 레지스트리 · 오케스트레이터 · 컨테이너 · 호스트 5영역의 위험과 대책 | 영역 나누기 (아래 표의 "영역") |
| OWASP Docker Security Cheat Sheet / Docker Top 10 | 개발자가 지킬 실무 규칙 (root 금지, 권한 빼기, 읽기 전용, 비밀값, 자원 제한 …) | 컨테이너 통제 C-01 ~ C-11 |

판정 방식: 통제마다 **목표 · 현재 수치 · 증거 위치 · 예외 사유** 를 남긴다. 발표 · 평가에는 "점검 전 → 후 점수표" 와
"막히는 것을 직접 보여 주는 시험(부정 시험)" 을 쓴다.

## 2. 위협 모델 (무엇을, 누구로부터, 어떤 길로)

| 지킬 것 | 잃으면 |
|---|---|
| 사용자 계정 · 로그인 토큰 (MariaDB `users`, 구글 OAuth) | 개인정보 유출 |
| 비밀값 (DB 비밀번호, API 키 · Gemini · Slack 토큰, 인증서 키) | 외부 서비스 도용 · 비용 |
| 가격 · 게임 데이터, Kafka 흐름 | 서비스 신뢰 · 데이터 오염 |
| 노드(VM) 자체, Docker 데몬 | 전체 장악 |
| 이미지 · 레지스트리(Harbor) · CI(Gitea) | 악성 이미지가 정상 배포 경로로 들어옴 |

| 공격자 / 경로 | 예 |
|---|---|
| 강의실 LAN 의 다른 장비 | 열린 포트(관리 화면 · exporter · Swarm 포트)로 직접 접속 |
| 웹 사용자 | 앱 취약점으로 컨테이너 안 실행 → root · 권한 · docker.sock 으로 노드 탈출 |
| 공급망 | 기반 이미지의 알려진 취약점(CVE), 바꿔치기된 태그 |
| 내부 실수 | 비밀값 커밋, 과한 권한, 열어 두고 잊은 포트 |
| AI 기능 | 로그 · 질문을 통한 프롬프트 주입, 한도 소진 (ai-monitor) |

## 3. 지금 상태 (레포 점검, Swarm 배포 결과 기준 서비스 52개)

`stack_audit.py --render swarm` 결과 요약. Single(`--render compose`)도 거의 같다.

| 통제 | 지킴 | 평가 |
|---|---|---|
| C-01 root 아님 (우리 이미지 + user 지정) | 18/24 | python 서비스 · kafka-connect 는 비root. **frontend · ops-tools(backup · connect-apply · es-users-sync · connect-exporter) · pushgateway(`user: 0:0`)** 가 root |
| C-02 cap_drop ALL | 15/52 | render 가 *-svc · refiner · ai-monitor · 수집기에만 붙임. DB · Kafka · 모니터링 · frontend 없음 |
| C-03 no-new-privileges | Swarm 은 서비스 단위 설정 불가 | **노드 `daemon.json` 의 `"no-new-privileges": true` 로만 가능** (Single 은 15/52) |
| C-04 read_only 파일시스템 | **0/52** | 상태 없는 서비스부터 적용 대상 |
| C-05 docker.sock 연결 없음 | 50/52 | alloy · portainer-agent (Swarm 의 swarm-cronjob 은 render 에서 이미 빠짐) |
| C-06 privileged 아님 | 52/52 | ✅ |
| C-07 메모리 제한 | 26/52 | 수집기 · exporter · 모니터링 다수 없음 |
| C-08 healthcheck | 10/52 | Kafka · Mongo · Valkey · 모니터링 없음 |
| C-09 환경 변수에 비밀 없음 | 52/52 | ✅ 비밀값은 Docker secret (`*_FILE`) |
| C-10 이미지 digest 고정 | **0/52** | 태그만 고정. 같은 태그 바꿔치기를 못 막음 |
| C-11 호스트 포트 | 5개 공개 | frontend · grafana · kibana · portainer · ai-monitor (방화벽 필요 — N-01) |
| 네트워크 | back · kafka · db · mon = internal + 암호화 ✅, front · egress = 바깥 연결용 | |

이미 잘 되어 있는 것: Docker secret, CI 비밀 스캔(PR + 전체 기록 `secret-history`), Trivy CRITICAL 차단,
DB 망 분리 · 암호화, privileged 없음, 관리 화면 쓰기 요청 내부망 제한(ai-monitor, #54).

## 4. 통제 항목 전체 (영역 · 목표 · 단계 · 담당)

담당 칸: 설정을 바꿀 파일의 주인. 보안 담당은 변경 PR 을 올리고 주인이 리뷰한다 (6장 제안).

### 호스트 · 데몬 (NIST: Host OS)
| ID | 통제 | 목표 | 단계 | 담당 |
|---|---|---|---|---|
| H-01 | 모든 노드 `daemon.json`: `no-new-privileges: true`, `live-restore`, 로그 크기 제한(`max-size`·`max-file`), `userland-proxy: false` | 10/10 노드 | 2 | 김준영 · 보안 |
| H-02 | SSH 키 로그인만 · root 로그인 금지 · 관리자 대역만 22 | 10/10 | 1 | 김준영 |
| H-03 | 보안 업데이트 자동 (`unattended-upgrades`) | 10/10 | 2 | 김준영 |
| H-04 | `docker-bench-security` 노드별 실행, 결과 보관 · 경고 0 또는 예외 기록 | 매 배포 전 | 3 | 보안 |
| H-05 | sudo 비밀번호 없는 계정 정리 (11/29 결정의 남은 서버) | 0개 | 1 | 김준영 |

### 네트워크 · 방화벽 (NIST: Orchestrator · Host)
| ID | 통제 | 목표 | 단계 | 담당 |
|---|---|---|---|---|
| N-01 | 공개 포트 방화벽: 입구 443(80→443)만 전체, 관리 화면(3000 · 5601 · 9443 · 8001)은 관리자 대역만 | 실제 IP(192.168.0.240~249)로 적용 · 부정 시험 | 1 | **김남국** (워크북) |
| N-02 | 노드 INPUT: Swarm 2377(매니저) · 7946 · 4789 · ESP 는 노드끼리만, exporter 9100 은 mon1 에서만 | 부정 시험 | 1 | 김남국 · 김준영 |
| N-03 | IPv6 끄거나 같은 규칙 | 확인 | 1 | 김남국 |
| N-04 | 서비스망 분리 유지(internal · encrypted), 여러 망에 붙은 서비스 줄이기 | 망 표 갱신 | 3 | 보안 |
| N-05 | Kafka 인증(SASL_SSL · ACL), ES HTTP TLS | 결정 후 | 4 | 김남국 (Kafka · ES) |
| N-06 | 바깥 연결(egress)을 허용 목록으로 (API · 레지스트리 · SMTP) | 프록시 또는 방화벽 | 4 | 김준영 |

### 이미지 · 레지스트리 · CI (NIST: Image · Registry)
| ID | 통제 | 목표 | 단계 | 담당 |
|---|---|---|---|---|
| I-01 | ✅ 2026-12-14 완료 — Trivy CRITICAL 0: frontend(nginx 1.30-alpine3.24 + apk upgrade) · kafka-connect(apache/kafka 3.9.2 + apk upgrade + Netty 4.1.137) · ops-tools(mongo-tools 100.20.1, 쓰는 2개만) | CI 통과 | **1** | 이미지 주인 (frontend=김준영) · 보안 |
| I-02 | 모든 `FROM` 을 Harbor 프록시 경유 (frontend · ops-tools 는 Docker Hub 직접) | 100% | 1 | 보안 |
| I-03 | `ignore_unfixed` 결정 (harbor.yml.example=true, 어댑터 False, CI --ignore-unfixed) — 한 가지로 | 결정 기록 | 2 | 보안 |
| I-04 | Harbor 의 취약 이미지 정리 (첫 push `b0f073a…` ×7, ops-tools `1700c1da…`) | 정리 | 2 | 보안 · 한예찬 |
| I-05 | Harbor 취약 이미지 pull 차단(Critical) — I-01 이후 | 켬 | 3 | 보안 |
| I-06 | 서명(Cosign) + 배포 시 서명 확인 | 켬 | 3 | 보안 |
| I-07 | 기반 이미지 digest 고정 (C-10), 갱신은 자동 PR | 우리 이미지 100% | 3 | 보안 |
| I-08 | CI 에 설정 검사 추가: `trivy config` (Dockerfile · stack) + `stack_audit.py` 점수가 내려가면 실패 | CI 단계 | 2 | 보안 |
| I-09 | SBOM 생성 · 보관 | 이미지마다 | 4 | 보안 |
| I-10 | 비밀 스캔 허용 목록(`.gitea/ci/secret-allowlist.txt`)에 진짜 비밀이 없는지 검토 | 1회 | 1 | 보안 |

### 컨테이너 실행 (NIST: Container) — C-01 ~ C-11 (3장 수치)
| ID | 목표 | 단계 | 방법 |
|---|---|---|---|
| C-01 | 우리 이미지 100% 비root | 2 | frontend → `nginx-unprivileged`(8080), ops-tools 에 `USER`, pushgateway `0:0` 대신 볼륨 소유자 맞추기 |
| C-02 | 52/52 (예외 기록) | 2 | 전부 `cap_drop: [ALL]`, 필요한 것만 `cap_add` (DB · nginx 는 시험 후) |
| C-03 | 노드 10/10 | 2 | H-01 로 |
| C-04 | 상태 없는 서비스 100% | 2 | frontend · *-svc · refiner · 수집기 · exporter: `read_only` + `tmpfs: /tmp` |
| C-05 | 예외만 | 2 | alloy 는 읽기 전용 소켓 프록시 경유, portainer-agent 는 예외(관리 도구) 또는 발표 뒤 내림 |
| C-07 | 52/52 | 2 | 수집기 · exporter · 모니터링에 메모리 제한 |
| C-08 | 상시 서비스 100% | 3 | Kafka · Mongo · Valkey · 모니터링 |
| C-10 | I-07 | 3 | |
| C-11 | 공개 5개 유지 + N-01 | 1 | |

### 비밀값 · 접근 (NIST: Orchestrator)
| ID | 통제 | 목표 | 단계 | 담당 |
|---|---|---|---|---|
| S-01 | 비밀 교체 절차 문서 · 한 번 실제 교체 (DB · Slack · API 키) | 런북 | 3 | 보안 |
| S-02 | 서비스마다 필요한 secret 만 (최소 권한) | 표 | 3 | 보안 |
| S-03 | DB 계정 권한 최소화 (앱 · exporter · 백업 계정 분리, 이미 `es_reader` 있음) | 표 | 3 | 이고은 · 김준영 |
| S-04 | Portainer 관리자 · Grafana · Kibana 계정 정리, 기본 비밀번호 없음 | 확인 | 1 | 보안 |

### 앱 · 관리 도구 (인계 B)
| ID | 통제 | 상태 | 단계 |
|---|---|---|---|
| A-01 | ai-monitor HTTP 쓰기 요청 인증 (인계 6-1) | 내부망만 받음 (#54). 토큰은 필요 시 | 완료/검토 |
| A-02 | Slack `[무시]` · `[다시 점검]` · `/gamenuri-status` 사용자 검사 (6-2) | 없음 | 1 |
| A-03 | 질문(멘션) 사람별 한도 · 채널 제한 (6-3) | 전원이 50회 공유 | 1 |
| A-04 | 로그 · 경보 문구를 통한 프롬프트 주입 방어 (6-4) | 필터 없음 | 2 |
| A-05 | 답변에서 파일 경로(`.env` 위치 등) 제거 (6-5) | 노출됨 | 1 |
| A-06 | `SLACK_ACTION_USERS` 운영 값 확인 (비면 아무도 조치 못 함) | 확인 필요 | 1 |

### 감시 · 대응 · 백업
| ID | 통제 | 단계 | 담당 |
|---|---|---|---|
| M-01 | 보안 경보: SSH 로그인 실패 급증 · sudo · Docker 이벤트(새 privileged · 소켓 연결) — Loki 룰 | 3 | 김남국 |
| M-02 | 침해 대응 런북 (격리 · 비밀 교체 · 이미지 재빌드 순서) | 3 | 보안 |
| M-03 | 백업 암호화 · 원격 보관 · 복구 시험 (`docs/container-network-security.md` 의 Backup 항목) | 3 | 김준영 |

## 5. 단계 계획과 완료 조건

| 단계 | 무엇 | 완료 조건 (증거) |
|---|---|---|
| 1 (이번 주) | I-01 · I-02 · I-10, N-01 ~ N-03, H-02 · H-05, S-04, A-02 · A-03 · A-05 · A-06 | CI 녹색, 방화벽 부정 시험 기록(다른 PC 에서 3000 · 9100 · 2377 접속이 막힘), ai-monitor 테스트 |
| 2 | 컨테이너 하드닝(C-01 · 02 · 04 · 05 · 07), H-01 · H-03, I-03 · I-04 · I-08, A-04 | `stack_audit.py` 점수표 전후 비교, CI 설정 검사 녹색, 기능 시험(verify_flow · 부하) 통과 |
| 3 | I-05 · I-06 · I-07, H-04, C-08, S-01 ~ S-03, M-01 ~ M-03, N-04 | docker-bench 결과 · 서명 확인 배포 · 비밀 교체 기록 |
| 4 | N-05 · N-06 · I-09 | 결정 기록 후 |

각 단계가 끝나면 이 문서 3장 표를 `stack_audit.py` 결과로 갱신하고 `docs/decisions.md` 에 한 줄 남긴다.

## 6. 일하는 방식 (제안 — 팀 합의 필요)

- CLAUDE.md 4-1 "자기 파트 폴더만 수정" 과 보안 일이 충돌한다 (보안 설정은 `deploy/`, Dockerfile, `frontend/nginx`,
  `infra/` 전부에 걸침). 제안: **보안 담당은 보안 설정에 한해 모든 파트에 PR 을 올리고, 그 파트 주인이 리뷰 · 머지한다.**
  합의되면 CLAUDE.md 4장 · `docs/decisions.md` 에 적는다.
- 예외는 숨기지 않고 표로 남긴다 (7장).
- 하드닝은 서비스 몇 개씩 나눠 PR 하고, 매번 `verify_flow.py` · dev 시험으로 기능이 그대로인지 확인한다.

## 7. 예외 (지금 알고 있는 것)

| 대상 | 무엇을 안 지키나 | 이유 | 다시 볼 때 |
|---|---|---|---|
| portainer-agent | docker.sock | 관리 도구 기능 자체 | 발표 뒤 내리거나 읽기 전용 |
| alloy | docker.sock | 컨테이너 로그 · 라벨 수집 | 소켓 프록시 도입(C-05) |
| cadvisor | 호스트 디렉터리 다수 읽기 | 컨테이너 지표 | 유지 (privileged 는 아님) |
| MariaDB · Mongo · Valkey 공식 이미지 | root 로 시작 후 사용자 전환 | 공식 이미지 방식 | cap_drop 시험 후 |
| pushgateway | `user: 0:0` | 볼륨 쓰기 (모니터링 #47) | 볼륨 소유자 맞추고 제거 (C-01) |
| kafka-connect: jackson-core · databind 2.16.2 | HIGH 7 · MEDIUM 8 | Kafka 3.9.2 본체가 쓰는 버전. Connect 가 JSON 처리에 직접 쓰고 jackson-module-scala 와 버전이 묶여 있어 jar 만 바꾸면 깨질 위험 | Kafka 4.x 로 올릴 때 |
| kafka-connect: jetty 9.4.57 | HIGH 2 · MEDIUM 2 · LOW 2 | Connect REST API 서버. 고친 버전 대부분이 Jetty 10/12 (큰 버전) | Kafka 4.x (Jetty 12). 그동안 8083 은 내부망만 (N-02) |
| kafka-connect: plexus-utils 3.5.1 | HIGH 1 | 플러그인 버전 확인(maven-artifact)이 씀. 고친 버전 3.6.1/4.x | Kafka 4.x |
| kafka-connect: opentelemetry-api 1.62.0 (ES 싱크 플러그인) | MEDIUM 1 | 플러그인 내부 의존성 | ES 싱크 플러그인 새 버전 나올 때 |
| cAdvisor: github.com/docker/docker v28.3.3 | HIGH 2 · MEDIUM 2~3 | v28 이 이 모듈의 마지막(v29 부터 github.com/moby/moby). 남은 항목은 Docker 데몬(서버) 코드 취약점이고 cAdvisor 는 클라이언트 API 로 소켓을 읽기만 함. mon-net 전용 · 외부 포트 없음 | cAdvisor 가 moby/moby 로 옮긴 릴리스를 낼 때 |

## 8. 실제 구성과 설정이 어긋난 곳 (VM 구축 워크북 12/10~11 대조)

워크북 기준 실제: 모든 VM 이 **192.168.0.240~249 브리지 한 대역**, 게이트웨이 VM(gw-a · gw-b) · host-only 대역 · VIP · keepalived **없음**,
입구는 app1(Swarm) 또는 node0(Single)이 **192.168.0.244** 를 번갈아 씀. OS Ubuntu 26.04.

| 설정 | 지금 레포 | 실제 | 영향 |
|---|---|---|---|
| `docs/container-network-security.md` IPAM · 방화벽 표 | 192.168.56.x /25 + gw-a · gw-b | 192.168.0.x 단일 대역 | 방화벽(N-01 · N-02) 을 이 문서 기준으로 하면 틀림 → 다시 써야 함 |
| `deploy/targets/render.py` NODES · 모니터링 대상 | 192.168.56.x, gw-a · gw-b | 0.240~249 | node-exporter · blackbox 대상이 안 맞음 (모니터링 수정 때 같이) |
| blackbox VIP `.243` | Swarm 입구로 가정 | **mgr3** | 그대로 배포하면 '입구 VIP 응답 없음' 가짜 경보 |
| `DEVOPS_PROBES` | 192.168.56.10 | 192.168.0.240 | CI/CD 확인 실패 |
| `host-publish-firewall.sh` | EDGE_IP · ADMIN_CIDR 인자 | 입구가 app1 자신(HAProxy 같은 노드) | 규칙 다시 설계 (N-01) |

## 9. 인계 항목과의 대응

| 인계 | 이 문서 |
|---|---|
| A-1 Trivy CRITICAL 3개 | I-01 · I-02 |
| A-2 ignore_unfixed | I-03 |
| A-3 Harbor 취약 이미지 정리 | I-04 |
| A-4 pull 차단 | I-05 |
| A-5 서명 | I-06 |
| B 6-1 ~ 6-5 | A-01 ~ A-05 |
| C (#45 · #46 허용 목록, Trivy DB) | I-10, I-08 |
