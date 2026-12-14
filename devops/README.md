# devops — 사내 관리 (형상관리 · 이미지 저장소 · CI/CD)

devops VM(LAN `192.168.0.240` · 호스트 전용 `192.168.56.240`, **swarm 밖**)에서 docker compose 로 운영한다. 클러스터가 망가져도 코드·이미지·배포 도구는 살아 있게 하려고 swarm 에 넣지 않는다.

| 구성 | 주소 | 역할 |
|---|---|---|
| **Gitea** | `https://git.gamenuri.internal:3000` · SSH `:2222` | 사내 Git (PR · 리뷰 · 보호 브랜치 · Actions) |
| **act_runner** | – | `.gitea/workflows/deploy.yml` 실행 (빌드 · 스캔 · push · 배포) |
| **Harbor** | `https://harbor.gamenuri.internal:8443` | 이미지 저장소 · Trivy 자동 스캔 · Docker Hub/gcr 프록시 캐시 · robot 계정 |

## 흐름
```
개발자 ─push/PR─▶ Gitea ─Actions─▶ runner ─ ① ruff·pytest ─ ② docker build ─ ③ Trivy(CRITICAL→중단)
                                                ─ ④ Harbor push :<git-sha> ─ ⑤ ssh app1 deploy.sh <sha> ─ ⑥ 수렴 확인
swarm 노드 ─pull─▶ Harbor (gamenuri/* · dockerhub/* · gcr/*)   ← 노드는 Docker Hub 에 직접 나가지 않는다
```

## 설치 순서 (devops VM)
1. `deploy/network/node.sh devops` (Docker · 방화벽 · 시간)
2. 인증서: `harbor.gamenuri.internal`, `git.gamenuri.internal` (+ IP 2개)를 SAN 에 넣어 내부 CA 로 서명. Gitea 용은 `/etc/devops/certs/git/`, Harbor 용은 `/opt/harbor/cert/`, CA 는 `/etc/devops/certs/ca.crt`. 팀원 PC · Docker 노드의 신뢰 등록은 `../docs/workbook/한예찬/push-pull-지침.md`
3. Harbor: 공식 offline installer → `harbor/harbor.yml.example` 값 반영 → `sudo ./install.sh --with-trivy` → `harbor/setup-projects.sh`
4. Gitea: `cp .env.example .env` (DB 비밀번호) → `docker compose up -d gitea-db gitea` → 관리자 계정 · 팀원 4명 계정
5. GitHub 저장소를 Gitea 로 가져오기(마이그레이션, 이슈·PR 포함) → `main` 보호 (PR + 1명 리뷰, CLAUDE.md 7장)
6. Runner: Gitea 관리 > Actions > Runners 토큰 → `.env` 의 `RUNNER_TOKEN` → `docker compose up -d runner`
7. 저장소 Secrets: `HARBOR_USER`(`robot$gamenuri+ci`) · `HARBOR_PASSWORD` · `DEPLOY_SSH_KEY`. 배포 노드의 pull 은 `robot$gamenuri+deploy`

> 기존 `.github/workflows/ci.yml` 은 Gitea 도 읽는다(호환). 배포는 `.gitea/workflows/deploy.yml` 이 맡는다.
