# DB 덤프 넣는 곳

압축(`gamenuri-migration.zip` 등)을 **이 폴더에 풀어** 두면 (예: `backup-final/2026-12-07/mariadb.sql.gz` · `mongo.archive.gz`), 개발 DB 가 **처음 뜰 때** 자동으로 들어간다.
이 폴더의 덤프 파일은 Git 에 올라가지 않는다 (`.gitignore`).

| 종류 | 알아보는 파일 | 넣는 곳 |
|---|---|---|
| MariaDB | `*.sql` · `*.sql.gz` (폴더 깊이 상관없음 · 여러 개면 경로상 가장 최근 1개) | `gamenuri` DB (덤프에 `USE`/`CREATE DATABASE` 가 있으면 그대로) |
| MongoDB | `*.archive` · `*.archive.gz` (mongodump --archive · 가장 최근 1개) 또는 `gamenuri_raw/` 폴더 | `gamenuri_raw` (`--profile pipeline` 일 때) |

- 이미 DB 가 떠 있는데 다시 넣고 싶으면: `./dev/scripts/restore-dump.sh` (기존 데이터 지움 · 확인 질문 있음)
- 덤프 없이 띄우면 빈 스키마(`docs/contracts/erd.sql`)로 시작한다.
