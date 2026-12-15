#!/usr/bin/env bash
# release.yml 의 deploy job — 배포 서버에 SSH 로 붙어 "<이미지> <버전>" 만 보낸다.
# 서버의 authorized_keys 강제 명령이 이 두 단어를 gamenuri-auto-deploy 에 넘긴다 (다른 명령은 실행되지 않는다).
# 환경 변수: DEPLOY_HOST · DEPLOY_USER · DEPLOY_SSH_KEY · DEPLOY_KNOWN_HOSTS · IMAGE · VERSION
set -euo pipefail
: "${DEPLOY_HOST:?}" "${DEPLOY_USER:?DEPLOY_USER 변수가 필요하다}" "${IMAGE:?}" "${VERSION:?}"
: "${DEPLOY_SSH_KEY:?DEPLOY_SSH_KEY 시크릿이 필요하다}" "${DEPLOY_KNOWN_HOSTS:?DEPLOY_KNOWN_HOSTS 시크릿이 필요하다}"
d=$(mktemp -d); trap 'rm -rf "$d"' EXIT      # 키는 이 job 이 끝나면 지운다
install -m 600 /dev/null "$d/key"; printf '%s\n' "$DEPLOY_SSH_KEY" > "$d/key"
printf '%s\n' "$DEPLOY_KNOWN_HOSTS" > "$d/known_hosts"
echo "배포: $IMAGE $VERSION → $DEPLOY_USER@$DEPLOY_HOST"
ssh -i "$d/key" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=10 \
    -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$d/known_hosts" \
    "$DEPLOY_USER@$DEPLOY_HOST" "$IMAGE $VERSION"
