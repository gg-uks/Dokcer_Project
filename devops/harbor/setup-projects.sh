#!/usr/bin/env bash
# Harbor 프로젝트 · 프록시 캐시 · robot 계정 · 정책 (설치 후 1번, devops VM 에서)
#   사용: HARBOR_ADMIN_PASSWORD=... ./setup-projects.sh
set -euo pipefail
H=https://registry.gamenuri.store/api/v2.0
A=(-fsS -u "admin:${HARBOR_ADMIN_PASSWORD:?}" -H 'Content-Type: application/json')

# 1) 외부 레지스트리 연결 (프록시 캐시용)
curl "${A[@]}" -XPOST $H/registries -d '{"name":"dockerhub","type":"docker-hub","url":"https://hub.docker.com"}' || true
curl "${A[@]}" -XPOST $H/registries -d '{"name":"gcr","type":"google-gcr","url":"https://gcr.io"}' || true
id() { curl "${A[@]}" "$H/registries?name=$1" | python3 -c 'import json,sys;print(json.load(sys.stdin)[0]["id"])'; }

# 2) 프로젝트
#   gamenuri  : 우리 이미지 (비공개 · push 하면 자동 스캔 · CRITICAL 있으면 pull 차단)
#   dockerhub : Docker Hub 프록시 캐시 (노드는 Docker Hub 에 직접 안 나감 · rate limit 회피)
#   gcr       : gcr.io 프록시 캐시 (cAdvisor)
curl "${A[@]}" -XPOST $H/projects -d '{"project_name":"gamenuri","metadata":{"public":"false","auto_scan":"true",
  "prevent_vul":"true","severity":"critical"}}' || true
curl "${A[@]}" -XPOST $H/projects -d "{\"project_name\":\"dockerhub\",\"registry_id\":$(id dockerhub),\"metadata\":{\"public\":\"false\"}}" || true
curl "${A[@]}" -XPOST $H/projects -d "{\"project_name\":\"gcr\",\"registry_id\":$(id gcr),\"metadata\":{\"public\":\"false\"}}" || true

# 3) robot 계정 — CI 는 gamenuri 에 push 만, swarm 은 전 프로젝트 pull 만 (최소 권한)
curl "${A[@]}" -XPOST $H/robots -d '{"name":"ci","duration":-1,"level":"system","permissions":[
  {"kind":"project","namespace":"gamenuri","access":[{"resource":"repository","action":"push"},{"resource":"repository","action":"pull"}]}]}'
curl "${A[@]}" -XPOST $H/robots -d '{"name":"swarm","duration":-1,"level":"system","permissions":[
  {"kind":"project","namespace":"gamenuri","access":[{"resource":"repository","action":"pull"}]},
  {"kind":"project","namespace":"dockerhub","access":[{"resource":"repository","action":"pull"}]},
  {"kind":"project","namespace":"gcr","access":[{"resource":"repository","action":"pull"}]}]}'
echo "▲ 위에 나온 robot 비밀번호(secret)는 다시 볼 수 없다 → ci 는 Gitea Actions secret, swarm 은 setup-swarm.sh 의 docker login 에 사용"

# 4) 보존 정책: 저장소마다 최근 20개 + main 태그 유지 (UI: 프로젝트 > Policy > Tag Retention 에서 확인)
echo "✔ 보존 정책은 UI 에서: gamenuri > Policy > Tag Retention > 'retain the most recently pushed 20 artifacts'"
