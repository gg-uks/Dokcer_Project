# 겜누리(game-nuri) 구축 · 관제 통합 워크북

4팀(겜누리)이 12/07 ~ 12/18 동안 컨테이너로 옮기고 운영한 과정을 **한 권으로** 묶었다.
팀원 네 명의 작업이 모두 들어 있으며, 순서대로 따라 하면 같은 구성이 나오도록 실제로 한 순서를 따랐다.

- 출처: Gitea `gamenuri/docker-project` 의 `main` (머지된 PR 193개, 12/05 ~ 12/18)
  - 팀원 워크북: `docs/workbook/한예찬/`, `docs/workbook/김준영/`
  - 운영 문서: `docs/security.md`, `docs/runbooks/`, `docs/load-test-*.md`, `docs/decisions.md`, `ai-monitor/README.md`, `infra/backup/README.md`
- 기준일: 2026-12-18 (발표일)
- 이 워크북에는 **비밀번호 · 토큰 · 키를 적지 않는다.** 비밀값이 들어가는 자리는 `<…>` 로 비워 두었다.
- Dockerfile · compose · stack 파일의 전체 내용은 옮기지 않았다. 파일 위치와 "왜 그렇게 정했는지" 만 적었다 (원본은 레포에 있다).

## 목차

| 순서 | 파트 | 담당 | 서버 | 주요 내용 |
|---|---|---|---|---|
| 0 | [프로젝트 개요](00-프로젝트-개요.md) | 전원 | – | 서비스 · 서버 구성 · 데이터 흐름 · 핵심 시나리오 · 진행 순서 · 표기 방법 |
| 1 | [VM 구축](01-VM-구축.md) | 김준영 | VM 11대 | 템플릿 복제, 고정 IP, hosts · 인증서 · 계정, Docker 버전 통일 |
| 2 | [Gitea · Harbor](02-Gitea-Harbor.md) | 한예찬 | devops | 내부 CA, Gitea(코드) · Harbor(이미지), 로봇 계정, main 보호 |
| 3 | [CI/CD](03-CI-CD.md) | 한예찬 | devops | act_runner, PR 검사 6개, 빌드 한 번 · 승격 릴리스, 자동 배포, ZAP, Slack |
| 4 | [도커 보안](04-도커-보안.md) | 김남국 | 전체 | 보안 기준(CIS · NIST · OWASP), 이미지 경량화 · Trivy 0, 컨테이너 권한, 망 분리 |
| 5 | [Single 배포 (node0)](05-Single-배포.md) | 한예찬 · 김준영 | node0 | Compose 한 대 배포, HAProxy · HTTPS · 구글 로그인 |
| 6 | [Swarm 구축](06-Swarm-구축.md) | 한예찬 | mgr1~3 · app1~2 · data1~3 · mon1 | 9대 Swarm, 노드 고정, 복원, app1 입구 |
| 7 | [데이터 계층](07-데이터-계층.md) | 김준영 · 나태경(Kafka) | data1~3 · app1~2 | MariaDB · MongoDB · Kafka · Connect · Elasticsearch · Valkey |
| 8 | [Backend · Frontend](08-Backend-Frontend.md) | 김준영 | app1 · app2 | 한 이미지 5개 서비스(MSA), nginx API 게이트웨이 |
| 9 | [챗봇](09-챗봇.md) | 나태경 · 김준영 | app1 · app2 | 질문 해석 → DB 자료 → AI 답 → Valkey 저장 |
| 10 | [모니터링 · AI 관제](10-모니터링-AI관제.md) | 김남국 | mon1 | Prometheus · Loki · Alertmanager → ai-monitor → Slack 조치 · NOC |
| 11 | [백업 · 복구](11-백업-복구.md) | 한예찬 | node0 · data3 · devops | 매일 백업, 서로 당겨 가는 사본, 복구 시험 |
| 12 | [부하 테스트](12-부하-테스트.md) | 나태경 · 김준영 | PC → node0 | Locust 단계 시험, 한계(limit) 시험, 병목 |
| 13 | [시연 순서](13-시연-순서.md) | 한예찬 | 전체 | 환경 전환, 장애 → Slack 조치, CI/CD → 롤백, 매니저 장애 |

## 읽는 순서

처음 보는 사람은 **0 → 1 → 2 → 3 → 5 → 6** 순서로 읽으면 "빈 VM 에서 서비스가 뜨기까지" 가 이어진다.
7 ~ 9 는 서비스 내부, 4 · 10 · 11 · 12 는 운영(보안 · 관제 · 백업 · 성능), 13 은 발표 시연이다.

## 팀과 담당

| 사람 | 역할 | 이 워크북에서 |
|---|---|---|
| 김준영 | 팀장 · 개발 (프론트 · 백엔드 · DB · Slack) | 1, 5(HAProxy · HTTPS · 구글 로그인), 7, 8, 9(TTL), 12(계획) |
| 한예찬 | DevOps (Gitea · Harbor · CI/CD · 배포 · 백업) | 2, 3, 5, 6, 11, 13 |
| 김남국 | 보안 (도커 보안 · 네트워크 · 모니터링 · AI 관제) | 4, 10 |
| 나태경 | QA (테스트 · 챗봇 · Kafka) | 7(Kafka), 9, 12 |

PR 수 (12/05 ~ 12/18 머지 기준): 한예찬 106 · 김남국 45 · 김준영 21 · 나태경 4 · 작성자 표시가 `Claude` 인 것 17.

## 폴더 구조

```
docs/
├── integrated_workbook/   ← 이 폴더 (팀 전체를 한 권으로)
│   ├── README.md
│   ├── 00-프로젝트-개요.md
│   └── 01-VM-구축.md … 13-시연-순서.md
└── workbook/              ← 개인 워크북 (자세한 원본)
    ├── 김준영/
    ├── 한예찬/
    ├── 김남국/
    └── 나태경/
```

파트마다 끝에 "더 자세한 원본" 링크를 달았다. 이 워크북과 원본이 다르면 **원본(레포의 현재 파일)이 맞다.**
